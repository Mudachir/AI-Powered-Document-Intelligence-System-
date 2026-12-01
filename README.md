# AI-Powered Document Intelligence System

DocIntel processes documents, extracts and validates invoice data, and supports review through a React interface.

## Functionality

1. **Document processing:** Read PDFs, images, spreadsheets and CSV files, using OCR where needed.
2. **Information extraction:** Extract invoice fields and line items with Gemini.
3. **Validation:** Check financial values, duplicates and related documents.
4. **Backend API:** Upload, monitor, review, correct and reprocess documents.
5. **Database and search:** Persist records in PostgreSQL and support keyword and semantic search.
6. **Frontend:** Upload multiple documents, monitor processing, review validation, correct and approve invoices, reprocess eligible documents, and use keyword or semantic search.

Formal **Task 7 evaluation** against a labeled dataset is pending. See [Database architecture and ER diagram](docs/database-architecture.md) for persistence and recovery details.

## Prerequisites

- Windows with Git Bash, Python 3.11.9, and Node.js 24.19.0 with npm 11.17.0 (the verified frontend environment).
- Docker Desktop with Compose. The database uses PostgreSQL 16 with pgvector, listening on `127.0.0.1:55432` by default.
- Tesseract OCR installed and available on `PATH` for images and PDF pages that require OCR.
- A Gemini API key for live extraction and semantic embeddings. Gemini calls can incur provider charges; never place credentials in frontend variables or source control.

## Setup and start (Windows Git Bash)

Run these commands from the repository root. Preserve any existing local environment files; create the database file only if it does not exist:

```bash
py -3.11 --version  # Confirm this reports 3.11.9
py -3.11 -m venv .venv
source .venv/Scripts/activate
python -m pip install -r backend/requirements.txt -r backend/requirements-dev.txt
test -f .env.database.local || cp .env.example .env.database.local
```

Edit the ignored `.env.database.local` locally: set `POSTGRES_PASSWORD`, set `DATABASE_URL` with the same database credentials, and set `GEMINI_API_KEY` if using live Gemini. Percent-encode special characters in the URL credentials. Use shell-safe values when sourcing the file. If the volume already exists, its PostgreSQL password is the one used when the volume was created; changing the env file does not reset it.

```bash
# From the repository root
docker compose --env-file .env.database.local up -d
docker compose --env-file .env.database.local ps
set -a
source .env.database.local
set +a
cd backend
python -m alembic upgrade head
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

API documentation is at `http://127.0.0.1:8000/docs`. Back up the PostgreSQL volume and original files together. A relative `DOCUMENT_STORAGE_DIR` is resolved from the backend process's working directory; when omitted, it defaults to the repository's `uploads/documents` directory.

In a second Git Bash terminal:

```bash
cd frontend
npm ci
test -f .env.local || cp .env.example .env.local
```

For live integration, set these values in the ignored `frontend/.env.local`:

```env
VITE_ENABLE_MOCKS=false
VITE_API_BASE_URL=/api
VITE_API_PROXY_TARGET=http://127.0.0.1:8000
```

Then run `npm run dev` and open `http://localhost:5173` or the address printed by Vite. Set `VITE_ENABLE_MOCKS=true` for explicit development mocks. Mock mode does not fall back automatically after a live failure. The `/api` proxy is provided by the Vite development server; production hosting must route `/api` to FastAPI separately.

## REST API

| Method | Endpoint | Success | Purpose |
| --- | --- | --- | --- |
| POST | `/api/documents/upload` | 202 | Accept files for background processing. |
| GET | `/api/documents/search` | 200 | Search and filter registered documents. |
| GET | `/api/documents/{document_id}/status` | 200 | Get processing status. |
| GET | `/api/documents/{document_id}/results` | 200 | Get available extraction, validation and history. |
| PATCH | `/api/documents/{document_id}/corrections` | 200 | Correct or approve an invoice using the current revision. |
| POST | `/api/documents/{document_id}/reprocess` | 202 | Queue an eligible document for another attempt. |
| GET | `/api/health` | 200 | Check API responsiveness. |

Processing status and financial review status are separate. Cross-batch duplicates are flagged for review, not rejected.

## Search

`GET /api/documents/search` defaults to case-insensitive keyword substring matching. `mode=semantic` requires a nonblank `q` and ranks distinct documents by cosine distance using 768-dimensional `gemini-embedding-001` vectors. Only current, successfully indexed chunks are included. Both modes support file type, processing status, validation status and batch filters; `limit` and `offset` provide pagination (default limit 20, maximum 100 with the default configuration).

Embedding failures do not interrupt processing or keyword search. Semantic indexing sends source document and invoice text to Gemini.

Automatic indexing runs after processing and corrections and scans eligible prior documents at startup. Set `SEMANTIC_INDEXING_ENABLED=false` in the backend environment to disable that background work. To retry eligible stale or failed indexes explicitly, run from the repository root after activating the virtual environment and sourcing the local environment:

```bash
cd backend
python -m app.services.search_indexing
```

## Verification

```bash
# Backend, from repository root with the virtual environment active
cd backend
python -m pip check
python -m alembic check
python -m pytest tests -q

# Frontend, from repository root in another terminal
cd frontend
npm run lint
npm run typecheck
npm run test
npm run build
```

PostgreSQL integration tests require `TEST_DATABASE_URL` pointing to a separately created and migrated database whose name begins with `docintel_test_`. Without it, those tests are skipped. Never point test writes at the application database. Automated tests mock Gemini; passing tests do not establish live extraction accuracy or semantic relevance.

## Operational limits

The repository uses one application worker lease per database and an in-process background queue. Queued jobs are recovered at startup; jobs interrupted during processing are marked failed and are not automatically sent to Gemini again. Reprocessing is an explicit operation. Frontend batch tracking lasts only for the current browser session and is lost on reload; persisted documents remain accessible through search. Search uses database-side substring matching and exact pgvector cosine ranking; neither path currently has a specialized substring or approximate vector index. The application is for local development and does not provide authentication or authorization.
