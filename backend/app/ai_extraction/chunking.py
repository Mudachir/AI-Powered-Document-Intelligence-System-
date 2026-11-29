"""Incrementally divide processed pages and tables into bounded chunks."""

from dataclasses import dataclass
from collections.abc import Iterator

import pandas as pd

from app.document_processing.models import DocumentResult, ProcessingStatus
from app.document_processing.tabular_models import TabularResult

from .models import SourceReference


MAX_CHUNK_PAGES = 5
MAX_CHUNK_ROWS = 100
MAX_CHUNK_CHARACTERS = 12_000
MAX_PROMPT_TOKENS = 8_000
MAX_DOCUMENT_CHUNKS = 250


@dataclass
class DocumentChunk:
    """A bounded portion of existing document content."""

    content: str
    source: SourceReference
    error: str | None = None


def iter_page_chunks(
    document: DocumentResult,
    max_pages: int = MAX_CHUNK_PAGES,
    max_chars: int = MAX_CHUNK_CHARACTERS,
) -> Iterator[DocumentChunk]:
    """Generate bounded chunks from existing page text."""
    if max_pages < 1 or max_chars < 128:
        raise ValueError("Invalid chunk limits.")

    parts: list[str] = []
    pages: list[int] = []
    for page in document.pages:
        if page.status == ProcessingStatus.FAILED:
            if parts:
                yield DocumentChunk(
                    "\n\n".join(parts), SourceReference(page_numbers=pages)
                )
                parts, pages = [], []
            yield DocumentChunk(
                "",
                SourceReference(page_numbers=[page.page_number]),
                error="Source page processing failed.",
            )
            continue

        if not page.text.strip():
            continue

        prefix = f"--- Page {page.page_number} ---\n"
        limit = max_chars - len(prefix)
        remaining = page.text
        while remaining:
            cut = min(limit, len(remaining))
            if cut < len(remaining):
                boundary = remaining.rfind("\n", 0, cut)
                if boundary > cut // 2:
                    cut = boundary + 1

            section = prefix + remaining[:cut]
            remaining = remaining[cut:]
            combined = "\n\n".join(parts + [section])
            if parts and (len(pages) >= max_pages or len(combined) > max_chars):
                yield DocumentChunk(
                    "\n\n".join(parts), SourceReference(page_numbers=pages)
                )
                parts, pages = [], []

            parts.append(section)
            if page.page_number not in pages:
                pages.append(page.page_number)

    if parts:
        yield DocumentChunk("\n\n".join(parts), SourceReference(page_numbers=pages))


def iter_tabular_chunks(
    document: TabularResult,
    max_rows: int = MAX_CHUNK_ROWS,
    max_chars: int = MAX_CHUNK_CHARACTERS,
    header_sheets: set[str] | None = None,
) -> Iterator[DocumentChunk]:
    """Generate bounded CSV-formatted chunks from existing DataFrames."""
    if max_rows < 1 or max_chars < 128:
        raise ValueError("Invalid chunk limits.")

    header_sheets = header_sheets or set()
    for sheet_name, dataframe in document.dataframes.items():

        def serialize(frame: pd.DataFrame) -> str:
            return frame.to_csv(
                index=False, header=False, na_rep="", lineterminator="\n"
            )

        def split_rows(start: int, end: int) -> Iterator[DocumentChunk]:
            source = SourceReference(
                sheet_name=sheet_name, row_start=start + 1, row_end=end
            )
            prefix = f"--- Sheet: {sheet_name}, Rows {start + 1}-{end} ---\n"
            if sheet_name in header_sheets and start > 0:
                prefix += (
                    "Repeated column header (context only):\n"
                    + serialize(dataframe.iloc[:1])
                )
            content = prefix + serialize(dataframe.iloc[start:end])

            if len(content) <= max_chars:
                yield DocumentChunk(content, source)
            elif end - start > 1:
                middle = (start + end) // 2
                yield from split_rows(start, middle)
                yield from split_rows(middle, end)
            else:
                yield DocumentChunk(
                    "", source, error="Single row exceeds the character limit."
                )

        for start in range(0, len(dataframe), max_rows):
            end = min(start + max_rows, len(dataframe))
            yield from split_rows(start, end)
