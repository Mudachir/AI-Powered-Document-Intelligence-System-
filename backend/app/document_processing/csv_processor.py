"""Read CSV records into Pandas DataFrames without semantic conversion."""

import csv
import io
from pathlib import Path
from time import perf_counter
from uuid import uuid4

import pandas as pd

from app.config import DEFAULT_CONFIG, ProcessingConfig

from .models import DocumentMetadata, ProcessingError, ProcessingStatus
from .tabular_models import TabularResult


def read_csv_dataframe(
    content: bytes,
    config: ProcessingConfig = DEFAULT_CONFIG,
) -> pd.DataFrame:
    """Decode and parse CSV records while retaining irregular rows."""
    text = None
    for encoding in config.csv_encodings:
        try:
            decoded = content.decode(encoding)
            if "\x00" not in decoded:
                text = decoded
                break
        except UnicodeError:
            continue

    if text is None or not text.strip():
        raise ValueError("Invalid or empty CSV content.")

    try:
        delimiter = csv.Sniffer().sniff(
            text[: config.csv_sample_size],
            delimiters=config.csv_delimiters,
        ).delimiter
    except csv.Error:
        delimiter = (
            "," if "," in config.csv_delimiters
            else config.csv_delimiters[0]
        )

    records = list(
        csv.reader(
            io.StringIO(text, newline=""),
            delimiter=delimiter,
            strict=True,
        )
    )
    return pd.DataFrame(records, dtype=object)


def process_csv(
    filename: str,
    content: bytes,
    config: ProcessingConfig = DEFAULT_CONFIG,
    document_id: str | None = None,
) -> TabularResult:
    """Extract CSV records as a Pandas DataFrame."""
    start_time = perf_counter()
    result = TabularResult(
        document_id=document_id or str(uuid4()),
        filename=filename,
        file_type="csv",
        status=ProcessingStatus.FAILED,
        metadata=DocumentMetadata(file_size_bytes=len(content)),
    )

    try:
        if Path(filename).suffix.lower() != ".csv":
            raise ValueError("Unsupported CSV format.")

        dataframe = read_csv_dataframe(content, config)
        if dataframe.empty:
            raise ValueError("No CSV data extracted.")
        result.dataframes[Path(filename).stem] = dataframe
        result.metadata.sheet_count = 1
        result.status = ProcessingStatus.SUCCESS
    except Exception as error:
        result.errors.append(
            ProcessingError(
                error_code="CSV_PROCESSING_ERROR",
                stage="csv_processing",
                message=str(error),
            )
        )

    result.processing_time_seconds = perf_counter() - start_time
    return result
