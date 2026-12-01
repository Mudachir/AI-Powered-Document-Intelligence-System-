"""Keep automated tests isolated from live embedding requests."""

import pytest


@pytest.fixture(autouse=True)
def disable_live_semantic_indexing(monkeypatch):
    monkeypatch.setenv("SEMANTIC_INDEXING_ENABLED", "false")
