"""Test normalized output contracts with synthetic document data."""

import json
from uuid import UUID

import pytest
from pydantic import ValidationError

from app.document_processing.models import (
    BatchResult,
    DocumentMetadata,
    DocumentResult,
    ExtractionMethod,
    OutputModel,
    PageResult,
    ProcessingError,
    ProcessingMetrics,
    ProcessingStatus,
    RowResult,
    SheetResult,
)


@pytest.fixture
def pdf_document() -> DocumentResult:
    return DocumentResult(
        filename="invoice.pdf",
        file_type="pdf",
        status=ProcessingStatus.SUCCESS,
        metadata=DocumentMetadata(file_size_bytes=152400, page_count=2),
        pages=[
            PageResult(
                page_number=1,
                status=ProcessingStatus.SUCCESS,
                extraction_method=ExtractionMethod.NATIVE,
                text="Invoice INV-001",
            ),
            PageResult(
                page_number=2,
                status=ProcessingStatus.SUCCESS,
                extraction_method=ExtractionMethod.OCR,
                text="Total: 1250.00",
                ocr_confidence=91.5,
            ),
        ],
        metrics=ProcessingMetrics(
            processing_time_seconds=1.87,
            successful_units=2,
        ),
    )


@pytest.fixture
def excel_document() -> DocumentResult:
    return DocumentResult(
        filename="accounts.xlsx",
        file_type="xlsx",
        status=ProcessingStatus.SUCCESS,
        metadata=DocumentMetadata(file_size_bytes=25000, sheet_count=1),
        sheets=[
            SheetResult(
                sheet_name="Invoice",
                sheet_index=1,
                status=ProcessingStatus.SUCCESS,
                columns=["A", "B", "C"],
                rows=[
                    RowResult(row_number=1, values=["Product", "Quantity", "Price"]),
                    RowResult(row_number=2, values=["Laptop", 2, 500]),
                    RowResult(row_number=3, values=["Mouse", 5, 20]),
                    RowResult(row_number=4, values=[None, None, 1100]),
                ],
            )
        ],
        metrics=ProcessingMetrics(
            processing_time_seconds=0.15,
            successful_units=1,
        ),
    )


@pytest.fixture
def failed_document() -> DocumentResult:
    return DocumentResult(
        filename="corrupted.pdf",
        file_type="pdf",
        status=ProcessingStatus.FAILED,
        metadata=DocumentMetadata(file_size_bytes=500),
        errors=[
            ProcessingError(
                error_code="CORRUPTED_FILE",
                stage="pdf_processing",
                message="Unable to open the PDF document.",
            )
        ],
    )


@pytest.fixture
def mixed_batch(
    pdf_document: DocumentResult,
    excel_document: DocumentResult,
    failed_document: DocumentResult,
) -> BatchResult:
    return BatchResult(
        documents=[pdf_document, excel_document, failed_document],
        processing_time_seconds=2.02,
    )


# The following 20 tests mirror the verified notebook scenarios.


def test_document_metadata() -> None:
    metadata = DocumentMetadata(file_size_bytes=1000, page_count=5)
    assert metadata.file_size_bytes == 1000
    assert metadata.page_count == 5


def test_native_pdf_page() -> None:
    page = PageResult(
        page_number=1,
        status=ProcessingStatus.SUCCESS,
        extraction_method=ExtractionMethod.NATIVE,
        text="Invoice INV-001",
    )
    assert page.text == "Invoice INV-001"
    assert page.ocr_confidence is None


def test_ocr_page() -> None:
    page = PageResult(
        page_number=1,
        status=ProcessingStatus.SUCCESS,
        extraction_method=ExtractionMethod.OCR,
        text="Invoice INV-002",
        ocr_confidence=90.5,
    )
    assert page.ocr_confidence == 90.5


def test_spreadsheet_value_preservation() -> None:
    row = RowResult(row_number=1, values=["00125", 100, 12.5, None, True])
    assert row.values[0] == "00125"
    assert type(row.values[0]) is str
    assert type(row.values[1]) is int
    assert type(row.values[2]) is float
    assert row.values[3] is None
    assert type(row.values[4]) is bool


def test_sheet_dimensions(excel_document: DocumentResult) -> None:
    sheet = excel_document.sheets[0]
    assert sheet.sheet_name == "Invoice"
    assert sheet.row_count == 4
    assert sheet.column_count == 3


def test_source_information(excel_document: DocumentResult) -> None:
    sheet = excel_document.sheets[0]
    assert sheet.rows[3].row_number == 4
    assert sheet.columns[2] == "C"
    assert sheet.rows[3].values[2] == 1100


def test_failed_document(failed_document: DocumentResult) -> None:
    assert failed_document.status == ProcessingStatus.FAILED
    assert len(failed_document.errors) == 1
    assert failed_document.errors[0].error_code == "CORRUPTED_FILE"


def test_json_serialization(pdf_document: DocumentResult) -> None:
    result = json.loads(pdf_document.model_dump_json())
    assert result["filename"] == "invoice.pdf"
    assert result["status"] == "success"
    assert len(result["pages"]) == 2


def test_unique_document_ids() -> None:
    first = DocumentResult(
        filename="first.pdf",
        status=ProcessingStatus.SUCCESS,
        metadata=DocumentMetadata(file_size_bytes=100),
    )
    second = DocumentResult(
        filename="second.pdf",
        status=ProcessingStatus.SUCCESS,
        metadata=DocumentMetadata(file_size_bytes=100),
    )
    assert first.document_id != second.document_id
    assert UUID(first.document_id).version == 4
    assert UUID(second.document_id).version == 4


def test_batch_statistics(mixed_batch: BatchResult) -> None:
    assert mixed_batch.total_documents == 3
    assert mixed_batch.successful_documents == 2
    assert mixed_batch.failed_documents == 1
    assert mixed_batch.success_rate == 66.67
    assert mixed_batch.failure_rate == 33.33


def test_empty_batch() -> None:
    batch = BatchResult()
    assert batch.total_documents == 0
    assert batch.success_rate == 0.0
    assert batch.failure_rate == 0.0


def test_invalid_metadata() -> None:
    with pytest.raises(ValidationError):
        DocumentMetadata(file_size_bytes=-100)


def test_invalid_page_number() -> None:
    with pytest.raises(ValidationError):
        PageResult(page_number=0, status=ProcessingStatus.SUCCESS)


def test_invalid_ocr_confidence() -> None:
    with pytest.raises(ValidationError):
        PageResult(
            page_number=1,
            status=ProcessingStatus.SUCCESS,
            extraction_method=ExtractionMethod.OCR,
            ocr_confidence=110,
        )


def test_invalid_status() -> None:
    with pytest.raises(ValidationError):
        PageResult.model_validate({"page_number": 1, "status": "unknown"})


def test_invalid_sheet_row() -> None:
    with pytest.raises(ValidationError):
        SheetResult(
            sheet_name="Test",
            sheet_index=1,
            status=ProcessingStatus.SUCCESS,
            columns=["A", "B"],
            rows=[RowResult(row_number=1, values=[1, 2, 3])],
        )


def test_independent_default_lists(pdf_document: DocumentResult) -> None:
    first = BatchResult()
    second = BatchResult()
    first.documents.append(pdf_document)
    assert len(first.documents) == 1
    assert len(second.documents) == 0


def test_invalid_numeric_value() -> None:
    with pytest.raises(ValidationError):
        RowResult(row_number=1, values=[float("nan")])


def test_partial_success() -> None:
    partial_document = DocumentResult(
        filename="partial.pdf",
        file_type="pdf",
        status=ProcessingStatus.PARTIAL_SUCCESS,
        metadata=DocumentMetadata(file_size_bytes=1000, page_count=2),
        pages=[
            PageResult(
                page_number=1,
                status=ProcessingStatus.SUCCESS,
                extraction_method=ExtractionMethod.NATIVE,
                text="Successfully extracted text",
            ),
            PageResult(
                page_number=2,
                status=ProcessingStatus.FAILED,
                errors=[
                    ProcessingError(
                        error_code="OCR_FAILED",
                        stage="ocr",
                        message="Unable to extract page text.",
                        page_number=2,
                    )
                ],
            ),
        ],
        metrics=ProcessingMetrics(successful_units=1, failed_units=1),
    )
    batch = BatchResult(documents=[partial_document])
    assert batch.partially_successful_documents == 1
    assert batch.partial_success_rate == 100.0
    assert batch.successful_documents == 0
    assert batch.failed_documents == 0


def test_native_confidence_rejection() -> None:
    with pytest.raises(ValidationError):
        PageResult(
            page_number=1,
            status=ProcessingStatus.SUCCESS,
            extraction_method=ExtractionMethod.NATIVE,
            ocr_confidence=90,
        )


# Additional integrity and serialization boundaries.


def test_duplicate_source_row_numbers() -> None:
    with pytest.raises(ValidationError, match="Duplicate source row numbers"):
        SheetResult(
            sheet_name="Test",
            sheet_index=1,
            status=ProcessingStatus.SUCCESS,
            columns=["A"],
            rows=[
                RowResult(row_number=1, values=[1]),
                RowResult(row_number=1, values=[2]),
            ],
        )


def test_duplicate_source_columns() -> None:
    with pytest.raises(ValidationError, match="Duplicate source columns"):
        SheetResult(
            sheet_name="Test",
            sheet_index=1,
            status=ProcessingStatus.SUCCESS,
            columns=["A", "A"],
            rows=[RowResult(row_number=1, values=[1, 2])],
        )


@pytest.mark.parametrize(
    ("model_type", "data"),
    [
        (SheetResult, {
            "sheet_name": "Test",
            "sheet_index": 0,
            "status": "success",
        }),
        (RowResult, {"row_number": 0}),
        (ProcessingError, {
            "error_code": "ERR",
            "stage": "test",
            "message": "Failed",
            "row_number": 0,
        }),
    ],
)
def test_invalid_source_indices(
    model_type: type[OutputModel], data: dict[str, object]
) -> None:
    with pytest.raises(ValidationError):
        model_type.model_validate(data)


@pytest.mark.parametrize(
    ("model_type", "data"),
    [
        (ProcessingMetrics, {"processing_time_seconds": -0.1}),
        (PageResult, {
            "page_number": 1,
            "status": "success",
            "processing_time_seconds": -0.1,
        }),
        (SheetResult, {
            "sheet_name": "Test",
            "sheet_index": 1,
            "status": "success",
            "processing_time_seconds": -0.1,
        }),
        (BatchResult, {"processing_time_seconds": -0.1}),
    ],
)
def test_negative_processing_durations(
    model_type: type[OutputModel], data: dict[str, object]
) -> None:
    with pytest.raises(ValidationError):
        model_type.model_validate(data)


@pytest.mark.parametrize(
    "field_name", ["successful_units", "partial_units", "failed_units"]
)
def test_negative_processing_unit_counts(field_name: str) -> None:
    with pytest.raises(ValidationError):
        ProcessingMetrics.model_validate({field_name: -1})


@pytest.mark.parametrize("value", [float("inf"), float("-inf")])
def test_infinite_spreadsheet_values(value: float) -> None:
    with pytest.raises(ValidationError):
        RowResult(row_number=1, values=[value])


@pytest.mark.parametrize(
    ("model_type", "data"),
    [
        (DocumentMetadata, {"file_size_bytes": 1, "unexpected": True}),
        (ProcessingMetrics, {"unexpected": True}),
        (RowResult, {"row_number": 1, "unexpected": True}),
        (BatchResult, {"unexpected": True}),
    ],
)
def test_unexpected_model_fields(
    model_type: type[OutputModel], data: dict[str, object]
) -> None:
    with pytest.raises(ValidationError):
        model_type.model_validate(data)


def test_independent_document_collections() -> None:
    first = DocumentResult(
        filename="first.pdf",
        status=ProcessingStatus.SUCCESS,
        metadata=DocumentMetadata(file_size_bytes=1),
    )
    second = DocumentResult(
        filename="second.pdf",
        status=ProcessingStatus.SUCCESS,
        metadata=DocumentMetadata(file_size_bytes=1),
    )
    first.pages.append(PageResult(page_number=1, status=ProcessingStatus.SUCCESS))
    first.warnings.append("warning")
    first.sheets.append(
        SheetResult(
            sheet_name="Sheet1",
            sheet_index=1,
            status=ProcessingStatus.SUCCESS,
        )
    )
    first.errors.append(
        ProcessingError(error_code="ERR", stage="test", message="Failed")
    )
    first.metrics.successful_units = 1
    assert second.pages == []
    assert second.sheets == []
    assert second.warnings == []
    assert second.errors == []
    assert second.metrics.successful_units == 0


def test_batch_statistics_with_all_statuses(
    pdf_document: DocumentResult,
    failed_document: DocumentResult,
) -> None:
    partial = DocumentResult(
        filename="partial.pdf",
        status=ProcessingStatus.PARTIAL_SUCCESS,
        metadata=DocumentMetadata(file_size_bytes=1),
    )
    batch = BatchResult(documents=[pdf_document, partial, failed_document])
    assert batch.total_documents == 3
    assert batch.successful_documents == 1
    assert batch.partially_successful_documents == 1
    assert batch.failed_documents == 1
    assert batch.success_rate == 33.33
    assert batch.partial_success_rate == 33.33
    assert batch.failure_rate == 33.33


def test_nested_document_json(
    pdf_document: DocumentResult, excel_document: DocumentResult
) -> None:
    pdf_data = json.loads(pdf_document.model_dump_json())
    excel_data = json.loads(excel_document.model_dump_json())
    assert pdf_data["pages"][0]["extraction_method"] == "native"
    assert pdf_data["pages"][1]["extraction_method"] == "ocr"
    assert pdf_data["pages"][0]["ocr_confidence"] is None
    assert pdf_data["metrics"]["total_units"] == 2
    assert excel_data["sheets"][0]["row_count"] == 4
    assert excel_data["sheets"][0]["column_count"] == 3
    assert excel_data["sheets"][0]["rows"][3]["values"] == [None, None, 1100]


def test_nested_error_json(failed_document: DocumentResult) -> None:
    data = json.loads(failed_document.model_dump_json())
    assert data["errors"][0]["error_code"] == "CORRUPTED_FILE"
    assert data["errors"][0]["page_number"] is None
    assert data["metadata"]["page_count"] is None


def test_public_json_contains_computed_fields_and_rejects_reload(
    pdf_document: DocumentResult, mixed_batch: BatchResult
) -> None:
    document_json = pdf_document.model_dump_json()
    batch_json = mixed_batch.model_dump_json()
    assert json.loads(document_json)["metrics"]["total_units"] == 2
    batch_data = json.loads(batch_json)
    assert batch_data["total_documents"] == 3
    assert batch_data["documents"][0]["pages"][0]["page_number"] == 1
    assert batch_data["documents"][1]["sheets"][0]["rows"][3]["values"][0] is None
    assert batch_data["documents"][2]["errors"][0]["error_code"] == "CORRUPTED_FILE"
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        DocumentResult.model_validate_json(document_json)
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        BatchResult.model_validate_json(batch_json)


def test_json_export_for_round_trip(
    pdf_document: DocumentResult, mixed_batch: BatchResult
) -> None:
    document_json = pdf_document.model_dump_json(exclude_computed_fields=True)
    batch_json = mixed_batch.model_dump_json(exclude_computed_fields=True)
    assert DocumentResult.model_validate_json(document_json) == pdf_document
    assert BatchResult.model_validate_json(batch_json) == mixed_batch
    assert "total_units" not in document_json
    assert "total_documents" not in batch_json


def test_preserves_caller_supplied_identifiers() -> None:
    document = DocumentResult(
        document_id="existing-document-id",
        filename="existing.pdf",
        status=ProcessingStatus.SUCCESS,
        metadata=DocumentMetadata(file_size_bytes=1),
    )
    batch = BatchResult(batch_id="existing-batch-id", documents=[document])
    assert document.document_id == "existing-document-id"
    assert batch.batch_id == "existing-batch-id"
    assert BatchResult.model_validate_json(
        batch.model_dump_json(exclude_computed_fields=True)
    ).documents[0].document_id == "existing-document-id"


def test_unique_batch_ids() -> None:
    first = BatchResult()
    second = BatchResult()
    assert first.batch_id != second.batch_id
    assert UUID(first.batch_id).version == 4
    assert UUID(second.batch_id).version == 4


def test_preliminary_detection_is_not_a_processing_status() -> None:
    with pytest.raises(ValueError):
        ProcessingStatus("detected")


@pytest.mark.parametrize(
    ("model_type", "data"),
    [
        (ProcessingMetrics, {"processing_time_seconds": float("inf")}),
        (BatchResult, {"processing_time_seconds": float("inf")}),
        (PageResult, {
            "page_number": 1,
            "status": "success",
            "processing_time_seconds": float("-inf"),
        }),
    ],
)
def test_nonfinite_processing_numbers(
    model_type: type[OutputModel], data: dict[str, object]
) -> None:
    with pytest.raises(ValidationError):
        model_type.model_validate(data)
