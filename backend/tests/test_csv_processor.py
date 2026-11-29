"""Test CSV DataFrame parsing with synthetic records."""

import pandas as pd
import pytest

from app.document_processing.csv_processor import (
    process_csv,
    read_csv_dataframe,
)
from app.document_processing.models import ProcessingStatus
from app.document_processing.router import detect_file_type


def test_csv_processing() -> None:
    content = b"Product,Quantity,Price\nLaptop,2,500\n"
    result = process_csv("invoice.csv", content)
    assert result.status == ProcessingStatus.SUCCESS
    dataframe = result.dataframes["invoice"]
    assert isinstance(dataframe, pd.DataFrame)
    assert dataframe.shape == (2, 3)
    assert dataframe.iloc[0].tolist() == ["Product", "Quantity", "Price"]
    assert dataframe.iloc[1].tolist() == ["Laptop", "2", "500"]


@pytest.mark.parametrize(
    "encoding", ["utf-8-sig", "utf-16", "cp1252"]
)
@pytest.mark.parametrize("delimiter", [",", ";", "\t", "|"])
def test_csv_encodings_and_delimiters(
    encoding: str, delimiter: str
) -> None:
    text = f"Product{delimiter}Price\nCafé{delimiter}125\n"
    dataframe = read_csv_dataframe(text.encode(encoding))
    assert dataframe.iloc[1].tolist() == ["Café", "125"]


def test_csv_irregular_rows_and_quoted_fields() -> None:
    content = (
        "INVOICE\n"
        "Invoice Number,000123\n"
        "\n"
        "Product,Quantity,Price\n"
        "\"Mouse, wireless\",2,50\n"
    ).encode("utf-8")
    dataframe = read_csv_dataframe(content)
    assert dataframe.shape == (5, 3)
    assert dataframe.iloc[0, 0] == "INVOICE"
    assert dataframe.iloc[1, 1] == "000123"
    assert dataframe.iloc[2].isna().all()
    assert dataframe.iloc[4, 0] == "Mouse, wireless"


def test_empty_and_malformed_csv_documents() -> None:
    empty = process_csv("empty.csv", b"")
    assert empty.status == ProcessingStatus.FAILED
    assert empty.errors[0].error_code == "CSV_PROCESSING_ERROR"
    malformed = process_csv(
        "malformed.csv", b'Product,Price\n"unclosed,100'
    )
    assert malformed.status == ProcessingStatus.FAILED
    assert malformed.errors[0].error_code == "CSV_PROCESSING_ERROR"


def test_csv_metadata_preservation() -> None:
    content = b"ID,Total\n000123,1250.50\n"
    result = process_csv(
        "records.csv", content, document_id="csv-document-001"
    )
    assert result.document_id == "csv-document-001"
    assert result.filename == "records.csv"
    assert result.file_type == "csv"
    assert result.metadata.file_size_bytes == len(content)
    assert result.metadata.sheet_count == 1
    assert result.total_rows == 2
    assert result.processing_time_seconds > 0
    assert result.dataframes["records"].iloc[1, 0] == "000123"


def test_csv_format_mismatch() -> None:
    result = process_csv("records.txt", b"ID,Total\n000123,1250.50\n")
    assert result.status == ProcessingStatus.FAILED
    assert result.errors[0].message == "Unsupported CSV format."
    assert not result.dataframes


def test_single_column_csv_detector_processor_compatibility() -> None:
    content = b"ID\n0001\n0002\n"
    detection = detect_file_type("single.csv", content)
    processed = process_csv("single.csv", content)
    assert detection["status"] == "detected"
    assert processed.status == ProcessingStatus.SUCCESS
    assert processed.dataframes["single"].shape == (3, 1)
