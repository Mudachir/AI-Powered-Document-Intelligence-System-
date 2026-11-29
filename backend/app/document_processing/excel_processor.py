"""Read Excel worksheets into separate Pandas DataFrames."""

import io
from pathlib import Path
from time import perf_counter
from uuid import uuid4

import pandas as pd

from app.config import DEFAULT_CONFIG, ProcessingConfig

from .models import DocumentMetadata, ProcessingError, ProcessingStatus
from .tabular_models import TabularResult


def process_excel(
    filename: str,
    content: bytes,
    config: ProcessingConfig = DEFAULT_CONFIG,
    document_id: str | None = None,
) -> TabularResult:
    """Extract Excel worksheets as Pandas DataFrames."""
    start_time = perf_counter()
    result = TabularResult(
        document_id=document_id or str(uuid4()),
        filename=filename,
        file_type=config.supported_formats.get(
            Path(filename).suffix.lower(), "unknown"
        ),
        status=ProcessingStatus.FAILED,
        metadata=DocumentMetadata(file_size_bytes=len(content)),
    )

    try:
        if not content:
            raise ValueError("Empty Excel file.")
        if result.file_type not in {"xlsx", "xls"}:
            raise ValueError("Unsupported Excel format.")

        engine = "openpyxl" if result.file_type == "xlsx" else "xlrd"
        with pd.ExcelFile(io.BytesIO(content), engine=engine) as workbook:
            result.metadata.sheet_count = len(workbook.sheet_names)
            for sheet_name in workbook.sheet_names:
                try:
                    result.dataframes[sheet_name] = pd.read_excel(
                        workbook,
                        sheet_name=sheet_name,
                        header=None,
                        dtype=object,
                        keep_default_na=False,
                    )
                except Exception as error:
                    result.errors.append(
                        ProcessingError(
                            error_code="EXCEL_SHEET_ERROR",
                            stage="excel_processing",
                            message=str(error),
                            sheet_name=sheet_name,
                            recoverable=True,
                        )
                    )

        if any(
            not dataframe.empty
            for dataframe in result.dataframes.values()
        ):
            result.status = (
                ProcessingStatus.PARTIAL_SUCCESS
                if result.errors
                else ProcessingStatus.SUCCESS
            )
        else:
            raise ValueError("No tabular data extracted.")
    except Exception as error:
        result.errors.append(
            ProcessingError(
                error_code="EXCEL_PROCESSING_ERROR",
                stage="excel_processing",
                message=str(error),
            )
        )

    result.processing_time_seconds = perf_counter() - start_time
    return result
