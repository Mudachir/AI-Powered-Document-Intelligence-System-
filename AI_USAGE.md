
# AI-Assisted Development

## Development Approach

All architectural decisions, technology selections, implementation strategies and project requirements were defined and approved by me.

ChatGPT was used to discuss technical approaches, explore alternatives and prepare coding prompts. ChatGPT and OpenAI Codex were used to generate code, assist with debugging and implement automated tests.

AI-generated code and implementation results were reviewed by me before proceeding to subsequent development stages.

## Task 1 — Document Processing

Discussed document processing approaches and library selection with ChatGPT. AI-generated code was used to implement PDF processing, OCR, image processing and spreadsheet parsing in Google Colab, followed by backend integration.

**Summarized prompt:** Implement a document processing pipeline supporting digital PDFs, scanned PDFs, images, Excel and CSV files. Develop and test the individual components in Google Colab before migrating them to the existing Python backend. Preserve PDF and OCR-extracted content in JSON-compatible models and Excel and CSV content in Pandas DataFrames. Implement file detection, image preprocessing, OCR, document routing, batch processing and error handling. Follow the agreed architecture, write automated tests, measure actual processing performance and document technical limitations. Keep the implementation simple, preserve existing functionality and avoid unnecessary dependencies.

## Task 2 — AI Information Extraction

Defined the extraction strategy and discussed implementation approaches with ChatGPT. AI-generated code was used for Gemini integration, structured invoice extraction, document chunking and response parsing.

**Summarized prompt:** Implement a Gemini-based invoice extraction pipeline using existing Task 1 document processing results. Generate code for standardized invoice models, structured prompts, response parsing, large-document chunking, multiple-invoice reconciliation and unified batch extraction. Develop and test individual components in Google Colab before migrating them to the backend using Codex. Keep the implementation simple, modular and readable. Reuse existing components, protect API credentials, handle errors and write automated tests. Report actual verification results without modifying unrelated files.

## Task 3 — Data Validation

Defined the financial validation requirements and discussed validation approaches with ChatGPT. AI-generated code was used to implement validation rules, duplicate detection and cross-document verification.

**Summarized prompt:** Implement financial validation using the existing Task 2 extraction models and unified JSON output. Develop Python-based rules for missing fields, incorrect numeric values, financial calculations, duplicate invoices and cross-document discrepancies. Flag records requiring manual review without modifying original extracted values. Use Decimal arithmetic and configurable monetary tolerance. Implement and test individual components in Google Colab, migrate verified code to the backend using Codex, integrate the validation pipeline, and perform automated and end-to-end testing. Reuse existing components and avoid unnecessary dependencies or Gemini API calls during validation.

## Task 4 — Backend API

Defined the backend architecture and API requirements. Discussed implementation approaches with ChatGPT and used Codex to generate and integrate backend code.

**Summarized prompt:** Implement a FastAPI backend integrating the existing document processing, AI extraction and financial validation modules. Develop REST APIs for multiple-file uploads, background processing, document status, result retrieval, keyword search, filtering, pagination, manual corrections and failed-document reprocessing. Preserve original extraction results, correction history and processing attempts. Implement revision-based concurrency control, batch-wide revalidation, error handling and Swagger documentation. Write automated tests and perform controlled end-to-end verification without introducing unnecessary dependencies or features.

Architecture, requirements and implementation decisions were discussed with ChatGPT and finalized by the developer. Codex generated the implementation and automated tests based on approved prompts, followed by human review and verification.

## Task 5 — Database and Search

Selected PostgreSQL and pgvector and defined database requirements. Discussed implementation approaches with ChatGPT and used Codex for database integration, migrations, persistent storage and search functionality.

**Summarized prompt:** Implement persistent database storage and search functionality within the existing FastAPI backend.
- Configure PostgreSQL and pgvector using Docker, SQLAlchemy and Alembic migrations.
- Implement database models, relationships and persistent storage for documents, invoices, line items, validation results, processing history and corrections.
- Replace temporary storage while preserving existing API contracts and frontend compatibility.
- Implement cross-batch duplicate detection using existing normalization rules.
- Support individual invoice approval through the existing correction endpoint.
- Implement database-side keyword filtering and pagination.
- Integrate Gemini embeddings and pgvector for semantic search, including automatic indexing and stale-vector exclusion.
- Ensure transaction consistency, persistent file storage and backend restart recovery.
- Add database integration tests, execute regression tests and document the implementation.
## Task 6 — Frontend

Defined the frontend requirements, user workflows and interface design. Discussed implementation approaches with ChatGPT and used Codex to generate frontend components and integrate backend APIs.

**Summarized prompt:** Implement a React-based frontend using TypeScript, Vite and Tailwind CSS, following the approved UI design. Support multiple-document uploads, processing monitoring, extracted invoice review, financial validation issues, manual corrections, reprocessing and document search. Integrate the existing FastAPI endpoints without modifying the backend. Include filtering, server-side pagination, responsive layouts, error handling and automated tests. Implement incrementally following human-approved milestones and verify functionality through mock testing, live API integration and manual UI review.

## Task 7 — Testing and Evaluation

Defined the evaluation requirements and discussed testing approaches with ChatGPT. AI-generated code was used for automated tests, synthetic dataset preparation and the evaluation runner.

**Summarized prompt:** Review the existing automated tests and implement a reproducible evaluation process using the completed document intelligence system.

Review existing test coverage and identify genuine testing gaps.

Prepare a labeled synthetic dataset containing 20 readable documents and five deliberately invalid files.

Create ground-truth labels from document contents rather than AI predictions.

Implement an evaluation runner using the existing document processing, Gemini extraction and financial validation pipelines.

Measure field extraction accuracy, invoice detection, line-item accuracy, processing time, document success and failure rates.

Evaluate financial validation, duplicate detection and cross-format discrepancies.

Execute live Gemini evaluation and save actual results in JSON and CSV formats.

Prepare an evaluation report documenting methodology, measured results, discrepancies and limitations.

Execute final backend, frontend and evaluation tests, including dependency and migration verification.

Do not fabricate results or modify existing application functionality unnecessarily. Clearly distinguish provisional labels, synthetic dataset limitations and actual measured performance.

## Human Review and Verification

All final technical decisions were made by me. AI-generated implementations were reviewed, tested and refined throughout development. Reported test results and evaluation metrics were based on actual execution.

The prompts included in this document are representative summaries of the coding instructions used during development.
