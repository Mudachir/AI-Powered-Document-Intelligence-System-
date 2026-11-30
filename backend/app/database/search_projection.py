"""Build the casefolded terms used by PostgreSQL substring search."""

from typing import Any

from app.database.processed_codec import decode_processed
from app.document_processing.models import DocumentResult


def search_terms(filename: str, extraction: dict[str, Any] | None,
                 processed: dict[str, Any] | None) -> list[str]:
    """Match the temporary repository's independent searchable values."""
    terms = [filename]
    if processed:
        result = decode_processed(processed)
        if isinstance(result, DocumentResult):
            terms.extend(page.text for page in result.pages if page.text)
        else:
            terms.extend(str(value) for frame in result.dataframes.values()
                         for row in frame.itertuples(index=False, name=None)
                         for value in row if value is not None)
    if extraction:
        for invoice in extraction.get("invoices", []):
            terms.extend(value for key in ("invoice_number", "supplier_name", "customer_name")
                         if (value := invoice.get(key)))
            terms.extend(line["description"] for line in invoice.get("line_items", [])
                         if line.get("description"))
    return [term.casefold() for term in terms]
