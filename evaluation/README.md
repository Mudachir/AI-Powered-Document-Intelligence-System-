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

The documents use a small number of clean synthetic templates. They are useful for a reproducible initial evaluation but are not representative of real-world accuracy, document diversity or production performance. Do not infer model accuracy from the checks in this directory. No evaluation runner or live Gemini results are included in this step.
