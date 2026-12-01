# Database architecture

The normal FastAPI application uses PostgreSQL 16 and pgvector through the SQLAlchemy repository. Tests can explicitly select the temporary repository. Alembic owns schema changes; the Compose volume stores PostgreSQL data. UUID-named original files are stored separately on the local filesystem, so a database backup alone cannot restore reprocessing capability.

## Entity relationships

```mermaid
erDiagram
    batches ||--o{ documents : contains
    batches ||--o{ processing_jobs : contains
    processing_jobs ||--o{ job_documents : schedules
    documents ||--o{ job_documents : participates
    job_documents ||--o{ processing_attempts : owns
    documents ||--o{ processing_attempts : has
    processing_attempts ||--o{ document_pages : extracts
    processing_attempts ||--o{ spreadsheet_sheets : extracts
    spreadsheet_sheets ||--o{ spreadsheet_rows : contains
    processing_attempts ||--o{ extraction_snapshots : produces
    documents ||--o{ extraction_snapshots : has
    extraction_snapshots ||--o{ invoices : contains
    invoices ||--o{ invoice_line_items : contains
    documents ||--o{ validation_results : has
    documents ||--o{ correction_history : has
    invoices ||--o{ invoice_approvals : records
    processing_attempts ||--o{ search_chunks : indexes
```

`job_documents` links a job to its ordered documents. A composite foreign key associates each attempt with that job-document pair. Extraction snapshots refer to both the attempt and document; invoice and line-item rows belong to a specific snapshot. Approval events refer to invoice snapshots and include the reviewed revision in their details. `documents.state_payload` stores the current extraction, validation and attempt-history projection; immutable snapshots and history remain separately recorded. Spreadsheet row cells use typed JSON encodings to retain values that JSON alone cannot faithfully represent.

## Transactions, revisions and recovery

Batch result publication and affected cross-batch duplicate findings are committed together. Duplicate-sensitive publication uses a PostgreSQL transaction-level advisory lock and locks document rows in a consistent order. Batch correction and reprocessing admission use batch-scoped advisory locks; correction publication verifies the revisions read before revalidation. Approval events are retained and invalidated when the relevant invoice data or findings change. Matching duplicate identities are normalized using supplier name and invoice number and are flagged, not made unique.

Job admission is persisted before the upload API acknowledges it. A database worker lease prevents multiple application worker processes from owning the same database. On restart, queued jobs are recovered and interrupted processing attempts are marked failed; interrupted Gemini requests are not automatically repeated. The local upload directory survives normal shutdown. A crash during an upload before its file reference is persisted can leave an orphaned file requiring manual cleanup.

## Search

Keyword search stores independent Python-casefolded terms for the current extraction and latest available processed source content. PostgreSQL performs substring matching, filters, counts and pagination; a migration backfills existing documents. Historical extraction snapshots are not searched. Original source text may still contain a corrected value.

Semantic chunks belong to processing attempts and retain page or worksheet references. Embeddings use `gemini-embedding-001` with 768 dimensions. Search checks the current attempt, document revision and model before ranking the closest chunks with cosine distance. Indexing occurs outside the publication transaction and checks the revision again before replacing chunks, so stale writes are rejected. Failed or stale indexes are excluded until a later retry. Current implementation performs exact vector ranking and substring scans rather than approximate-vector or substring indexing.

## Security and deployment boundary

Database credentials and Gemini keys come from the process environment; the Gemini key can also be read from the repository-root local `.env`. Local environment files and upload directories are ignored by Git. The database binds to localhost by default, and files are addressed by document UUID instead of user filenames. FastAPI errors are sanitized, but this local application has no authentication or authorization. Use a deployment-specific security and backup design before exposing it beyond a trusted development environment.
