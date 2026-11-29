"""Prepare existing document-processing outputs for Gemini requests."""

from app.document_processing.models import DocumentResult, ProcessingStatus
from app.document_processing.tabular_models import TabularResult


def prepare_document_content(result: DocumentResult) -> str:
    """Join usable PDF or image page text in its original order."""
    if result.status == ProcessingStatus.FAILED:
        raise ValueError("Document processing failed.")

    sections = []
    for page in result.pages:
        if page.status != ProcessingStatus.FAILED and page.text.strip():
            sections.append(f"--- Page {page.page_number} ---\n{page.text}")

    if not sections:
        raise ValueError("No usable document text.")
    return "\n\n".join(sections)


def prepare_tabular_content(result: TabularResult) -> str:
    """Serialize nonempty sheets as CSV without modifying DataFrames."""
    if result.status == ProcessingStatus.FAILED:
        raise ValueError("Tabular processing failed.")

    sections = []
    for sheet_name, dataframe in result.dataframes.items():
        if dataframe.empty:
            continue
        content = dataframe.to_csv(
            index=False, header=False, na_rep="", lineterminator="\n"
        )
        sections.append(f"--- Sheet: {sheet_name} ---\n{content}")

    if not sections:
        raise ValueError("No usable tabular content.")
    return "\n\n".join(sections)


def prepare_extraction_content(result: DocumentResult | TabularResult) -> str:
    """Prepare the supported Task 1 result representation."""
    if isinstance(result, DocumentResult):
        return prepare_document_content(result)
    if isinstance(result, TabularResult):
        return prepare_tabular_content(result)
    raise TypeError("Unsupported document result type.")
