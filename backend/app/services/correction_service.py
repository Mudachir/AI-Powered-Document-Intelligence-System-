"""Apply explicit corrections and revalidate one complete batch."""

from uuid import UUID
from decimal import Decimal

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder

from app.api.schemas import CorrectionRequest, CorrectionResponse
from app.storage.models import CorrectionRecord, JobStatus
from app.storage.temporary import TemporaryDocumentRepository
from app.validation.pipeline import validate_documents
from app.api.errors import OperationError


def correct_document(repo: TemporaryDocumentRepository, document_id: UUID,
                     request: CorrectionRequest) -> CorrectionResponse:
    """Apply a revision-checked correction and publish affected results atomically."""
    try:
        target = repo.get_document(document_id)
    except KeyError:
        raise HTTPException(404) from None
    if not repo.begin_batch_operation(target.batch_id):
        raise OperationError(409, "BATCH_BUSY", "Another batch operation is in progress.") from None
    try:
        batch = repo.get_batch_documents(target.batch_id)
        expected_revisions = {record.document_id: record.result_revision for record in batch}
        target = next(record for record in batch if record.document_id == document_id)
        if any(record.status in (JobStatus.QUEUED, JobStatus.PROCESSING) for record in batch):
            raise OperationError(409, "BATCH_BUSY", "Another batch operation is in progress.")
        if target.status not in (JobStatus.COMPLETED, JobStatus.PARTIAL_SUCCESS) or not target.current_extraction or not target.current_extraction.invoices:
            raise OperationError(409, "CORRECTION_UNAVAILABLE", "Document cannot be corrected in its current state.")
        if target.result_revision != request.revision:
            raise OperationError(409, "REVISION_CONFLICT", "The result revision has changed.")
        if request.invoice_index >= len(target.current_extraction.invoices):
            raise HTTPException(422)
        extraction = target.current_extraction.model_copy(deep=True)
        invoice = extraction.invoices[request.invoice_index]
        changes = {}
        for field in request.fields.model_fields_set:
            value = getattr(request.fields, field)
            previous = getattr(invoice, field)
            if previous != value:
                setattr(invoice, field, value)
                changes[field] = {"previous": previous, "new": value}
                if value is not None:
                    invoice.issues = [issue for issue in invoice.issues if issue.field_name != field]
        for update in request.line_item_updates:
            if update.line_item_index >= len(invoice.line_items):
                raise HTTPException(422)
            item = invoice.line_items[update.line_item_index]
            for field in update.fields.model_fields_set:
                value = getattr(update.fields, field)
                previous = getattr(item, field)
                if previous != value:
                    setattr(item, field, value)
                    changes[f"line_items.{update.line_item_index}.{field}"] = {"previous": previous, "new": value}
                    if value is not None:
                        item.issues = [issue for issue in item.issues if issue.field_name != field]
        if not changes and not request.approve:
            raise HTTPException(422)
        if request.approve and not hasattr(repo, "publish_correction"):
            raise OperationError(409, "APPROVAL_UNAVAILABLE", "Approval requires persistent storage.")
        target.current_extraction = extraction
        target.result_revision += 1
        if changes:
            target.correction_history.append(CorrectionRecord(
                revision=target.result_revision, invoice_index=request.invoice_index,
                line_item_indexes=[item.line_item_index for item in request.line_item_updates],
                reason=request.reason.strip(), changes=jsonable_encoder(changes, custom_encoder={Decimal: str}),
            ))
        results = validate_documents([record.current_extraction for record in batch if record.current_extraction is not None])
        by_id = {UUID(result.document_id): result for result in results.documents}
        affected = [target.document_id]
        for record in batch:
            validation = by_id.get(record.document_id)
            if validation is None:
                continue
            if record.document_id != target.document_id and record.validation_result != validation:
                record.result_revision += 1
                affected.append(record.document_id)
            record.validation_result = validation
            record.validation_status = validation.status
        if hasattr(repo, "publish_correction"):
            if request.approve:
                affected = repo.publish_correction(batch, expected_revisions,
                    approval=(document_id, request.invoice_index, request.reason.strip(), target.result_revision))
            else:
                affected = repo.publish_correction(batch, expected_revisions)
        else:
            repo.publish_documents(batch)
        return CorrectionResponse(
            document_id=target.document_id, revision=target.result_revision,
            status=target.status, validation_status=target.validation_status,
            correction_count=len(target.correction_history),
            validation_issue_count=target.validation_result.issue_count,
            affected_document_ids=affected,
        )
    finally:
        repo.end_batch_operation(target.batch_id)
