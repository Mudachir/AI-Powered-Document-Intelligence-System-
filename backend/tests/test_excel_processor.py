"""Test Excel DataFrame extraction with generated workbooks."""

from io import BytesIO
from unittest.mock import patch

import openpyxl
import pandas as pd
import xlwt

from app.document_processing.excel_processor import process_excel
from app.document_processing.models import ProcessingStatus


def create_test_xlsx() -> bytes:
    """Create a two-sheet XLSX with a textual identifier."""
    with BytesIO() as buffer:
        with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
            pd.DataFrame(
                [["Invoice Number", "000123"], ["Total", 1250.50]]
            ).to_excel(
                writer,
                sheet_name="Invoice",
                index=False,
                header=False,
            )
            pd.DataFrame([["Currency", "DKK"]]).to_excel(
                writer,
                sheet_name="Summary",
                index=False,
                header=False,
            )
        return buffer.getvalue()


def create_test_xls() -> bytes:
    """Create a legacy XLS workbook for reader tests only."""
    workbook = xlwt.Workbook()
    sheet = workbook.add_sheet("Invoice")
    sheet.write(0, 0, "Invoice Number")
    sheet.write(0, 1, "000456")
    sheet.write(1, 0, "Total")
    sheet.write(1, 1, 1250.50)
    with BytesIO() as buffer:
        workbook.save(buffer)
        return buffer.getvalue()


def test_multi_sheet_xlsx_processing() -> None:
    result = process_excel("invoice.xlsx", create_test_xlsx())
    assert result.status == ProcessingStatus.SUCCESS
    assert set(result.dataframes) == {"Invoice", "Summary"}
    assert all(isinstance(df, pd.DataFrame) for df in result.dataframes.values())
    assert result.dataframes["Invoice"].iloc[0, 0] == "Invoice Number"
    assert result.dataframes["Invoice"].iloc[0, 1] == "000123"
    assert result.dataframes["Invoice"].iloc[1, 1] == 1250.50
    assert result.total_rows == 3


def test_legacy_xls_processing() -> None:
    result = process_excel("invoice.xls", create_test_xls())
    assert result.status == ProcessingStatus.SUCCESS
    assert result.dataframes["Invoice"].iloc[0, 1] == "000456"
    assert result.dataframes["Invoice"].iloc[1, 1] == 1250.50


def test_empty_and_corrupted_excel_documents() -> None:
    for filename in ("invalid.xlsx", "invalid.xls"):
        result = process_excel(filename, b"")
        assert result.status == ProcessingStatus.FAILED
        assert result.errors[0].error_code == "EXCEL_PROCESSING_ERROR"
        assert result.errors[0].message == "Empty Excel file."
    corrupted = process_excel("corrupted.xlsx", b"invalid workbook")
    assert corrupted.status == ProcessingStatus.FAILED
    assert corrupted.errors[0].error_code == "EXCEL_PROCESSING_ERROR"


def test_excel_metadata_preservation() -> None:
    content = create_test_xlsx()
    result = process_excel(
        "invoice.xlsx", content, document_id="test-document-001"
    )
    assert result.document_id == "test-document-001"
    assert result.filename == "invoice.xlsx"
    assert result.file_type == "xlsx"
    assert result.metadata.file_size_bytes == len(content)
    assert result.metadata.sheet_count == 2
    assert result.processing_time_seconds > 0


def test_excel_sheet_failure_isolation() -> None:
    original_read_excel = pd.read_excel

    def simulated_read(*args: object, **kwargs: object) -> pd.DataFrame:
        if kwargs.get("sheet_name") == "Summary":
            raise RuntimeError("Simulated sheet failure")
        return original_read_excel(*args, **kwargs)

    with patch("pandas.read_excel", side_effect=simulated_read):
        result = process_excel("invoice.xlsx", create_test_xlsx())
    assert result.status == ProcessingStatus.PARTIAL_SUCCESS
    assert "Invoice" in result.dataframes
    assert "Summary" not in result.dataframes
    assert result.metadata.sheet_count == 2
    assert result.errors[0].error_code == "EXCEL_SHEET_ERROR"
    assert result.errors[0].sheet_name == "Summary"


def test_excel_format_mismatch() -> None:
    result = process_excel("wrong.xls", create_test_xlsx())
    assert result.status == ProcessingStatus.FAILED
    assert result.errors[0].error_code == "EXCEL_PROCESSING_ERROR"
    assert not result.dataframes


def test_excel_unsupported_extension() -> None:
    result = process_excel("wrong.txt", create_test_xlsx())
    assert result.status == ProcessingStatus.FAILED
    assert result.file_type == "unknown"
    assert result.errors[0].message == "Unsupported Excel format."


def test_excel_empty_sheet_has_no_tabular_data() -> None:
    workbook = openpyxl.Workbook()
    with BytesIO() as buffer:
        workbook.save(buffer)
        content = buffer.getvalue()
    result = process_excel("empty_sheet.xlsx", content)
    assert result.status == ProcessingStatus.FAILED
    assert result.metadata.sheet_count == 1
    assert result.errors[0].message == "No tabular data extracted."
