"""Focused checks for the search embedding adapter and source chunking."""

from types import SimpleNamespace
from unittest.mock import Mock

import pandas as pd
import pytest

from app.document_processing.models import DocumentMetadata, DocumentResult, PageResult, ProcessingStatus
from app.document_processing.tabular_models import TabularResult
from app.services.search_embeddings import (
    EMBEDDING_DIMENSIONS, EMBEDDING_MODEL, EmbeddingUnavailable,
    embed_text, iter_search_chunks,
)


def test_embedding_request_and_safe_failures():
    values = [0.1] * EMBEDDING_DIMENSIONS
    model = Mock(return_value=SimpleNamespace(embeddings=[SimpleNamespace(values=values)]))
    client = SimpleNamespace(models=SimpleNamespace(embed_content=model))
    assert embed_text("invoice", query=True, client=client) == values
    assert model.call_args.kwargs["model"] == EMBEDDING_MODEL
    assert model.call_args.kwargs["config"].task_type == "RETRIEVAL_QUERY"
    assert model.call_args.kwargs["config"].output_dimensionality == EMBEDDING_DIMENSIONS
    model.side_effect = RuntimeError("secret provider detail")
    with pytest.raises(EmbeddingUnavailable, match="Embedding service is unavailable") as error:
        embed_text("invoice", client=client)
    assert "secret" not in str(error.value)


@pytest.mark.parametrize("values", [[0.0] * EMBEDDING_DIMENSIONS, [0.1], [float("nan")] * EMBEDDING_DIMENSIONS])
def test_invalid_embedding_responses_are_rejected(values):
    model = Mock(return_value=SimpleNamespace(embeddings=[SimpleNamespace(values=values)]))
    with pytest.raises(EmbeddingUnavailable):
        embed_text("invoice", client=SimpleNamespace(models=SimpleNamespace(embed_content=model)))


def test_chunks_preserve_page_and_sheet_sources():
    doc = DocumentResult(filename="example.pdf", status=ProcessingStatus.SUCCESS,
        metadata=DocumentMetadata(file_size_bytes=1), pages=[
            PageResult(page_number=1, status=ProcessingStatus.SUCCESS, text="a" * 3000),
            PageResult(page_number=2, status=ProcessingStatus.SUCCESS, text="other page"),
        ])
    chunks = list(iter_search_chunks(doc))
    assert len(chunks) == 3
    assert [chunk.source.page_numbers for chunk in chunks] == [[1], [1], [2]]
    assert all(len(chunk.content) <= 2000 for chunk in chunks)
    table = TabularResult(document_id="doc", filename="example.xlsx", file_type="xlsx",
        status=ProcessingStatus.SUCCESS, metadata=DocumentMetadata(file_size_bytes=1),
        dataframes={"Accounts": pd.DataFrame([["001", "10"], ["002", "20"]])})
    sheet_chunk = next(iter_search_chunks(table))
    assert sheet_chunk.source.sheet_name == "Accounts"
    assert (sheet_chunk.source.row_start, sheet_chunk.source.row_end) == (1, 2)


def test_long_spreadsheet_row_is_split_without_losing_its_source():
    text = "x" * 5000
    table = TabularResult(document_id="doc", filename="large.xlsx", file_type="xlsx",
        status=ProcessingStatus.SUCCESS, metadata=DocumentMetadata(file_size_bytes=1),
        dataframes={"Large": pd.DataFrame([[text]])})
    chunks = list(iter_search_chunks(table))
    assert len(chunks) == 3
    assert "".join(chunk.content for chunk in chunks).strip() == text
    assert all(chunk.source.sheet_name == "Large" and chunk.source.row_start == 1
               and chunk.source.row_end == 1 for chunk in chunks)
