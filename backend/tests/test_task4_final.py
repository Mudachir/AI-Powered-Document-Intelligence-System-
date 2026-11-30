"""Final API contract and larger in-memory pagination checks."""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from app.config import APIConfig
from app.main import create_app
from app.storage.models import DocumentRecord, JobStatus


def test_search_210_documents_pagination_and_combined_filters(tmp_path):
    app = create_app(APIConfig(temporary_storage_directory=tmp_path))
    batch = uuid4()
    created = datetime(2026, 1, 1, tzinfo=UTC)
    with TestClient(app) as client:
        for index in range(210):
            app.state.repository.create_document(DocumentRecord(
                document_id=UUID(int=index + 1), batch_id=batch,
                original_filename=f"synthetic-{index:03d}.pdf", file_type="pdf",
                file_size_bytes=index, status=JobStatus.COMPLETED if index % 2 == 0 else JobStatus.FAILED,
                created_at=created + timedelta(seconds=index),
            ))
        seen = []
        for offset in (0, 100, 200):
            response = client.get("/api/documents/search", params={"limit": 100, "offset": offset})
            assert response.status_code == 200
            assert response.json()["total"] == 210
            seen.extend(item["document_id"] for item in response.json()["documents"])
        assert seen == [str(UUID(int=index + 1)) for index in reversed(range(210))]
        response = client.get("/api/documents/search", params={
            "batch_id": str(batch), "file_type": ".PDF", "status": "completed",
            "q": "SYNTHETIC", "limit": 100, "offset": 100,
        })
        assert response.status_code == 200 and response.json()["total"] == 105
        assert [item["document_id"] for item in response.json()["documents"]] == [
            str(UUID(int=index + 1)) for index in (8, 6, 4, 2, 0)
        ]


def test_documented_errors_match_actual_envelope_and_upload_schema(tmp_path):
    app = create_app(APIConfig(temporary_storage_directory=tmp_path))
    with TestClient(app) as client:
        schema = client.get("/openapi.json").json()
        paths = schema["paths"]
        expected = {
            ("/api/documents/upload", "post"): {"202", "400", "413", "415", "422", "500", "503"},
            ("/api/documents/search", "get"): {"200", "422", "500"},
            ("/api/documents/{document_id}/status", "get"): {"200", "404", "422", "500"},
            ("/api/documents/{document_id}/results", "get"): {"200", "404", "409", "422", "500"},
            ("/api/documents/{document_id}/corrections", "patch"): {"200", "404", "409", "422", "500"},
            ("/api/documents/{document_id}/reprocess", "post"): {"202", "404", "409", "422", "500", "503"},
            ("/api/health", "get"): {"200"},
        }
        for (path, method), codes in expected.items():
            responses = paths[path][method]["responses"]
            assert codes <= responses.keys()
            for code in codes - {"200", "202"}:
                assert responses[code]["content"]["application/json"]["schema"]["$ref"].endswith("/ErrorResponse")
        invalid = client.get("/api/documents/not-a-uuid/status")
        assert invalid.status_code == 422 and set(invalid.json()) == {"error"}
        ref = paths["/api/documents/upload"]["post"]["requestBody"]["content"]["multipart/form-data"]["schema"]["$ref"]
        upload = schema["components"]["schemas"][ref.rsplit("/", 1)[-1]]
        assert upload["properties"]["files"]["items"]["format"] == "binary"
        assert upload["properties"]["header_sheets_by_index"]["default"] == ""
        assert schema["components"]["schemas"]["CorrectionRequest"]["example"]["revision"] == 1
