# Task 7 coverage review

This is a source review of the existing automated tests, not a measured line-coverage report or a live evaluation. The project descriptions identify extraction accuracy, processing time, document success rate and failure rate as Task 7 outcomes; the complete assignment rubric was not available in the repository.

| Area | Existing coverage | Evidence |
| --- | --- | --- |
| Processing and OCR | Native and scanned PDFs, images, spreadsheets, CSV, mixed batches and failures; OCR tests require local Tesseract. | `backend/tests/test_task1_integration.py`, `test_pdf_processor.py`, `test_image_processor.py`, `test_excel_processor.py`, `test_csv_processor.py` |
| Extraction | Schema, parsing, token/chunk handling, mocked provider responses and sanitized errors. | `backend/tests/test_ai_extraction_models.py`, `test_response_parser.py`, `test_chunked_extraction.py`, `test_gemini_client.py` |
| Financial validation | Required and uncertain fields, arithmetic, duplicates, and cross-document matching, including PDF/Excel cases. | `backend/tests/test_financial_validation.py`, `test_validation_pipeline.py`, `test_task3_integration.py`, `test_cross_document_validation.py` |
| API and concurrency | Upload validation, limits, isolation, queue behavior, correction conflicts, rollback, reprocessing and error envelopes. | `backend/tests/test_upload_api.py`, `test_document_corrections.py`, `test_document_queries.py`, `test_task4_final.py` |
| Persistence and search | Real PostgreSQL fixtures for attempts, recovery, approval, duplicates, keyword pagination, semantic ranking and indexing with mocked embeddings. | `backend/tests/test_database_foundation.py`, `test_postgresql_repository.py`, `test_search_embeddings.py` |
| Frontend | Mocked upload, polling, multiple batches, review, approval, reprocessing, search, pagination, navigation and error handling. | `frontend/src/test/upload.test.tsx`, `processing.test.tsx`, `review.test.tsx`, `search.test.tsx`, `stabilization.test.tsx` |

## Genuine gaps for later Task 7 work

- No evaluation runner compares live extractions with a reviewed labeled corpus or calculates field-level accuracy and invoice-level outcomes. This step prepares data only.
- No reproducible labeled run currently reports processing-time distributions or document success and failure rates across a representative corpus. Existing timing and lifecycle tests do not establish these metrics.
- The new corpus is synthetic and visually uniform. It lacks independently reviewed real-world invoices, varied layouts and languages, handwriting, and a broad range of degraded scans.
- Semantic tests use controlled vectors and mocked embeddings; there is no labeled live-Gemini relevance evaluation. Automated tests do not establish external-service availability, quota behavior or extraction quality.
- Existing UI tests use jsdom and mocks. Live browser, accessibility-technology and end-to-end verification remain necessary; tests alone do not establish responsiveness under production workloads.
- The invalid set is deliberately small and does not represent exhaustive malformed-file or security testing.

The current source review does not justify duplicating existing unit tests merely to increase a test count. Future additions should target the gaps above with independently reviewed labels and reproducible measurements.
