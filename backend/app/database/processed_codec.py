"""Convert Task 1 results to reversible JSON-compatible representations."""

from typing import Any

import pandas as pd

from app.database.tabular import decode_cell, encode_cell
from app.document_processing.models import DocumentMetadata, DocumentResult, ProcessingError, ProcessingStatus
from app.document_processing.tabular_models import TabularResult


def encode_processed(result: DocumentResult | TabularResult) -> dict[str, Any]:
    """Preserve page models or ordered worksheet values without numeric coercion."""
    if isinstance(result, DocumentResult):
        return {"kind": "document", "value": result.model_dump(mode="json", exclude_computed_fields=True)}
    return {
        "kind": "tabular",
        "document_id": result.document_id,
        "filename": result.filename,
        "file_type": result.file_type,
        "status": result.status.value,
        "metadata": result.metadata.model_dump(mode="json"),
        "processing_time_seconds": result.processing_time_seconds,
        "errors": [error.model_dump(mode="json") for error in result.errors],
        "warnings": list(result.warnings),
        "sheets": [
            {
                "name": name,
                "columns": [encode_cell(column) for column in frame.columns],
                "index": [encode_cell(index) for index in frame.index],
                "values": [[encode_cell(value) for value in row] for row in frame.itertuples(index=False, name=None)],
            }
            for name, frame in result.dataframes.items()
        ],
    }


def decode_processed(payload: dict[str, Any]) -> DocumentResult | TabularResult:
    """Restore the original processing result contract."""
    if payload["kind"] == "document":
        return DocumentResult.model_validate(payload["value"])
    if payload["kind"] != "tabular":
        raise ValueError("Unsupported stored processing result kind.")
    frames = {}
    for sheet in payload["sheets"]:
        frames[sheet["name"]] = pd.DataFrame(
            [[decode_cell(value) for value in row] for row in sheet["values"]],
            columns=[decode_cell(value) for value in sheet["columns"]],
            index=[decode_cell(value) for value in sheet["index"]],
            dtype=object,
        )
    return TabularResult(
        document_id=payload["document_id"], filename=payload["filename"],
        file_type=payload["file_type"], status=ProcessingStatus(payload["status"]),
        metadata=DocumentMetadata.model_validate(payload["metadata"]),
        dataframes=frames, processing_time_seconds=payload["processing_time_seconds"],
        errors=[ProcessingError.model_validate(error) for error in payload["errors"]],
        warnings=payload["warnings"],
    )
