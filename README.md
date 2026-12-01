# AI-Powered Document Intelligence System

DocIntel accepts PDFs, images, spreadsheets and CSV files, extracts invoices with Gemini, validates financial information, and supports review through a React interface. PostgreSQL stores document metadata, processing and correction history, validation results, approvals and search data. Original uploads are retained in a local directory.

Tasks 1–6 have working implementations. Formal labeled-dataset evaluation and deployment remain separate work. See [Database architecture and ER diagram](docs/database-architecture.md) for persistence, recovery and search details.

## Prerequisites

- Windows with Git Bash, Python 3.11.9, Node.js and npm.
- Docker Desktop with Compose. The database uses PostgreSQL 16 with pgvector, listening on `127.0.0.1:55432` by default.
- Tesseract OCR installed and available on `PATH` for scanned PDFs and images. Native PDFs and spreadsheets do not require OCR.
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

The API documentation is available at `http://127.0.0.1:8000/docs`, and the health endpoint at `http://127.0.0.1:8000/api/health`. PostgreSQL and original files must both remain available to retain and reprocess documents. `DOCUMENT_STORAGE_DIR` is interpreted relative to the backend process's working directory when set to a relative path; when omitted, the default is the repository's `uploads/documents` directory. Protect and back up that directory together with the PostgreSQL volume.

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

Then run `npm run dev` and open the address printed by Vite. Set `VITE_ENABLE_MOCKS=true` for explicit development mocks. Mock mode does not fall back automatically after a live failure. The `/api` proxy is provided by the Vite development server; production hosting must route `/api` to FastAPI separately.

## API and search

The API provides upload, document status, results, corrections and individual invoice approval, explicit reprocessing, search, and health endpoints. Corrections and approval use `PATCH /api/documents/{document_id}/corrections` with the current revision. Financial review status is separate from processing status. Cross-batch duplicate matches are flagged for review; they are not rejected.

`GET /api/documents/search` defaults to keyword mode and accepts `mode=semantic` with a nonblank `q`. Semantic search embeds the query using `gemini-embedding-001` at 768 dimensions, ranks compatible current chunks by cosine distance, and returns distinct documents. Results cover successfully indexed documents; unavailable, stale or failed indexes are excluded. Embedding failures do not make keyword search or document processing fail. Source document and invoice text is sent to Gemini for semantic indexing when enabled.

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

The repository uses one application worker lease per database and an in-process background queue. Queued jobs are recovered at startup; jobs interrupted during processing are marked failed and are not automatically sent to Gemini again. Reprocessing is an explicit operation. Search uses database-side substring matching and exact pgvector cosine ranking; neither path currently has a specialized substring or approximate vector index. The application is for local development and does not provide authentication or authorization.
