# Evaluation dataset

This dataset contains **20 readable documents and five deliberately invalid files**. All content is synthetic. Three files were recreated using existing backend test fixture generators; the remaining files were generated from known labeled values. The Colab notebook refers to uploaded documents, but no reusable uploaded document files were present in the repository.

| Readable format | Files |
| --- | ---: |
| Digital PDF | 5 |
| Image-only scanned PDF | 4 |
| Images: PNG, JPEG and TIFF | 4 |
| Excel: XLSX and XLS | 4 |
| CSV | 3 |

The digital PDF set includes a two-page document with two invoices. One invoice has a missing customer; another has a total discrepancy. A scanned invoice has a line-item discrepancy. `ground_truth.json` also defines a PDF duplicate pair and a PDF/XLSX comparison with a financial discrepancy; those group findings apply only when the specified documents are validated together.

## Labels and checks

- `ground_truth.json` records relative file paths, SHA-256 hashes, origin, expected upload and Task 1 outcomes, invoice fields and line items, validation expectations, source locations, and manual-review flags. Decimal and quantity values are strings; `null` means the source does not supply a value.
- `dataset_validation.json` records machine checks of hashes, upload signatures, Task 1 processing, document text or OCR, and Task 3 validation of the labeled invoices. It does not contain Gemini predictions or measure extraction accuracy.
- Rejected uploads do not create a document. The corrupt PDF and XLSX have valid upload signatures but are expected to fail document processing after acceptance.
- Ten samples are flagged for manual review: the OCR-dependent files and two ambiguous fixture labels. Machine OCR agreement is not independent human verification.

The documents use a small number of clean synthetic templates. They are useful for a reproducible initial evaluation but are not representative of real-world accuracy, document diversity or production performance. Do not infer model accuracy from the checks in this directory.

## Running the evaluation

Activate the repository virtual environment and configure the Gemini key using the existing backend environment or repository-root `.env`, then run from the repository root:

```bash
python evaluation/evaluate.py
```

The runner uses the Task 1–3 functions directly and does not use the application database or job queue. It writes `results/results.csv`, `results/results.json` and `results/summary.json`; pass `--overwrite` only to replace a prior run. By default it waits at least 12 seconds between token-count and generation requests and permits at most 80 requests. A quota, authentication or repeated provider failure stops further requests and leaves remaining documents explicitly marked unattempted. Options are listed by `python evaluation/evaluate.py --help`.

Invoice and line-item matching uses casefolded exact identity followed by a singleton fallback only when another field agrees. Decimal values are compared numerically, blank and missing text are treated alike, and missing invoices count against field and line-item accuracy. Detection precision and recall expose extra and missing invoices. Rates use attempted readable documents; unattempted documents and the ten provisionally labeled samples are reported separately. Validation comparisons check issue-code sets and document status, not individual issue fields or counts. Invalid files are reported separately, and upload outcomes are preflight checks rather than HTTP requests. Extraction and elapsed timings include request pacing. These measurements are synthetic smoke-test results, not a general accuracy benchmark.
