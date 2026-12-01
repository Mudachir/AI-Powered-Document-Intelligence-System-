"""Bounded, source-aware inputs and Gemini embeddings for document search."""

import math
from collections.abc import Iterator

from google.genai import types

from app.ai_extraction.chunking import DocumentChunk, iter_page_chunks, iter_tabular_chunks
from app.ai_extraction.gemini_client import initialize_gemini_client
from app.config import gemini_api_key
from app.document_processing.models import DocumentResult
from app.document_processing.tabular_models import TabularResult


EMBEDDING_MODEL = "gemini-embedding-001"
EMBEDDING_DIMENSIONS = 768
MAX_EMBEDDING_CHARS = 2000


class EmbeddingUnavailable(Exception):
    """A sanitized error for embedding configuration or provider failures."""


def iter_search_chunks(
    document: DocumentResult | TabularResult,
    header_sheets: set[str] | None = None,
) -> Iterator[DocumentChunk]:
    """Yield bounded text chunks, retaining page or worksheet locations."""
    if isinstance(document, DocumentResult):
        yield from iter_page_chunks(document, max_pages=1, max_chars=MAX_EMBEDDING_CHARS)
    else:
        for chunk in iter_tabular_chunks(document, max_chars=MAX_EMBEDDING_CHARS,
                                         header_sheets=header_sheets):
            if chunk.error == "Single row exceeds the character limit.":
                source = chunk.source
                if source.sheet_name is None or source.row_start is None or source.row_end is None:
                    raise ValueError("Spreadsheet chunk source is incomplete.")
                frame = document.dataframes[source.sheet_name].iloc[source.row_start - 1:source.row_end]
                content = frame.to_csv(index=False, header=False, na_rep="", lineterminator="\n")
                for start in range(0, len(content), MAX_EMBEDDING_CHARS):
                    yield DocumentChunk(content[start:start + MAX_EMBEDDING_CHARS], source)
            else:
                yield chunk


def embed_text(text: str, *, query: bool = False, client=None) -> list[float]:
    """Request one retrieval embedding without exposing provider exceptions."""
    if not text.strip() or len(text) > MAX_EMBEDDING_CHARS:
        raise ValueError("Embedding input must be nonblank and within the chunk limit.")
    try:
        client = client or initialize_gemini_client(api_key=gemini_api_key())
        response = client.models.embed_content(
            model=EMBEDDING_MODEL,
            contents=text,
            config=types.EmbedContentConfig(
                task_type="RETRIEVAL_QUERY" if query else "RETRIEVAL_DOCUMENT",
                output_dimensionality=EMBEDDING_DIMENSIONS,
            ),
        )
        embeddings = response.embeddings or []
        values = list(embeddings[0].values or []) if len(embeddings) == 1 else []
        if (len(values) != EMBEDDING_DIMENSIONS
                or not all(math.isfinite(value) for value in values)
                or not any(values)):
            raise ValueError("Invalid embedding response.")
        return values
    except Exception:
        raise EmbeddingUnavailable("Embedding service is unavailable.") from None
