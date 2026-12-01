# Evaluation report

## Dataset and method

The saved evaluation, completed on 1 December 2026, used 20 readable synthetic documents containing 21 expected invoices and five deliberately invalid files. The readable set comprises five digital PDFs, four scanned PDFs, four images, four Excel files and three CSV files. Three documents were recreated from existing test fixture generators; the rest were generated from labeled values.

Ten readable samples have provisional labels requiring human verification. Aggregate scores include these samples. The other ten samples were not flagged for review; that does not establish independent human verification.

The runner called the existing document processing, Gemini extraction and financial validation functions directly with `gemini-3.5-flash-lite`. It did not exercise the API, database, queue or frontend. Invoice matching uses normalized exact identities and an evidence-backed singleton fallback; decimal values are compared numerically. Missing expected invoices count against accuracy, while extra invoices affect detection precision. Validation comparisons cover document status and sets of issue codes, not issue counts or individual issue details.

## Results

| Measure | Saved result |
| --- | --- |
| Readable documents successfully processed | 20/20 (100%); 0 failed or incomplete; 0 unattempted |
| Invoice detection | 21 expected, 21 predicted, 21 matched; precision and recall both 100% |
| Invoice field accuracy | 166/168 (98.81%), including expected missing values; 150/152 (98.68%) for fields present in the labels |
| Line items | 18 expected, 18 predicted, 18 exact matches; recorded field accuracy 100% |
| Individual validation | 20/20 status matches and 20/20 exact issue-code-set matches |
| Document time | 493.49 seconds summed across readable samples; 24.67 seconds mean per document |

The readable-document success measure requires successful document processing and extraction with at least one invoice; it does not require every field to be correct. The two field discrepancies were supplier name in `fixture_native` and currency in `fixture_multisheet`; both labels are provisional. Present-field accuracy was 63/65 for the ten provisional samples and 87/87 for the ten samples not flagged for review.

### Results by format

Field scores include expected missing values. Invoice counts are matched/expected.

| Format | Successful documents | Invoices | Correct fields |
| --- | ---: | ---: | ---: |
| Digital PDF | 5/5 | 6/6 | 47/48 |
| Scanned PDF | 4/4 | 4/4 | 32/32 |
| Image | 4/4 | 4/4 | 32/32 |
| Excel | 4/4 | 4/4 | 31/32 |
| CSV | 3/3 | 3/3 | 24/24 |

The duplicate pair produced the expected `DUPLICATE_INVOICE` finding on both documents. Both documents in the PDF/Excel discrepancy group produced the expected duplicate and `CROSS_DOCUMENT_MISMATCH` findings; the PDF also had the expected `TOTAL_MISMATCH`.

### Invalid inputs

The five deliberately invalid files are excluded from the readable-document success rate. The runner's upload preflight rejected the empty PDF with 400 and the wrong-signature PNG and unsupported text file with 415. The corrupt PDF and XLSX passed preflight with 202, then failed document processing with `PDF_PROCESSING_ERROR` and `FILE_DETECTION_FAILED`, respectively. These are direct preflight outcomes, not HTTP measurements.

## Timing and limitations

The saved run recorded 21 token-count requests and 21 generation requests, with a minimum 12-second interval between provider calls. Mean document processing was 0.38 seconds, extraction 24.29 seconds and validation 0.00016 seconds. Extraction and elapsed times include request pacing; the sum is not an end-to-end API latency or throughput measurement. No new paid requests were made for this report.

The small synthetic dataset uses a limited range of clean templates and cannot establish real-world accuracy or scalability. Human review is still needed for all ten flagged labels, especially the two discrepancies. A representative independently labeled dataset and separate end-to-end API, frontend and performance testing are needed before drawing broader conclusions. See [dataset details](README.md), [ground truth](ground_truth.json), [raw results](results/results.json) and [saved summary](results/summary.json).
