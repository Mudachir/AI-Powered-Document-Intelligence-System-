"""Run an isolated, source-labeled evaluation of the existing pipeline."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
import time
from collections import Counter
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.ai_extraction.gemini_client import GEMINI_MODEL, initialize_gemini_client
from app.ai_extraction.pipeline import extract_document
from app.config import DEFAULT_CONFIG, gemini_api_key
from app.document_processing.models import ProcessingStatus
from app.document_processing.router import process_document
from app.services.document_service import _signature_matches
from app.validation.pipeline import validate_documents

FIELDS = ("invoice_number", "invoice_date", "supplier_name", "customer_name", "subtotal", "tax", "total", "currency")
LINE_FIELDS = ("description", "quantity", "unit_price", "amount")
DECIMAL_FIELDS = {"subtotal", "tax", "total", "quantity", "unit_price", "amount"}


def normalized(value):
    """Normalize text while treating missing and blank values alike."""
    return " ".join(str(value).split()).casefold() if value is not None else ""


def equivalent(field, expected, actual):
    """Compare decimal quantities exactly and text without case/space noise."""
    if not normalized(expected) or not normalized(actual):
        return not normalized(expected) and not normalized(actual)
    if field in DECIMAL_FIELDS:
        try:
            left, right = Decimal(str(expected)), Decimal(str(actual))
            return left.is_finite() and right.is_finite() and left == right
        except (InvalidOperation, ValueError):
            return False
    return normalized(expected) == normalized(actual)


def align(expected, actual, key):
    """Match exact identities once, then align one pair with supporting evidence."""
    available = set(range(len(actual)))
    pairs = []
    for i, item in enumerate(expected):
        identity = normalized(item.get(key))
        match = next((j for j in sorted(available) if identity and normalized(actual[j].get(key)) == identity), None)
        if match is not None:
            available.remove(match)
            pairs.append((i, match))
    missing = [i for i in range(len(expected)) if i not in {i for i, _ in pairs}]
    if len(missing) == len(available) == 1:
        i, j = missing[0], next(iter(available))
        evidence = ("supplier_name", "invoice_date", "total") if key == "invoice_number" else ("quantity", "unit_price", "amount")
        if any(normalized(expected[i].get(field)) and equivalent(field, expected[i].get(field), actual[j].get(field)) for field in evidence):
            pairs.append((missing.pop(), available.pop()))
    return sorted(pairs), missing, sorted(available)


def score_invoices(expected, actual):
    """Score aligned invoices, line items and every labeled field."""
    pairs, missing, extra = align(expected, actual, "invoice_number")
    counts = {field: {"correct": 0, "total": 0, "present_correct": 0, "present_total": 0} for field in FIELDS}
    line_expected = sum(len(invoice.get("line_items", [])) for invoice in expected)
    line_actual = sum(len(invoice.get("line_items", [])) for invoice in actual)
    line_exact = line_field_correct = line_field_total = 0
    comparisons = []
    for i, j in pairs:
        left, right = expected[i], actual[j]
        fields = {}
        for field in FIELDS:
            correct = equivalent(field, left.get(field), right.get(field))
            fields[field] = correct
            counts[field]["total"] += 1
            counts[field]["correct"] += int(correct)
            if normalized(left.get(field)):
                counts[field]["present_total"] += 1
                counts[field]["present_correct"] += int(correct)
        expected_lines, actual_lines = left.get("line_items", []), right.get("line_items", [])
        line_pairs, missing_lines, extra_lines = align(expected_lines, actual_lines, "description")
        line_details = []
        for a, b in line_pairs:
            checks = {field: equivalent(field, expected_lines[a].get(field), actual_lines[b].get(field)) for field in LINE_FIELDS}
            line_exact += int(all(checks.values()))
            line_field_correct += sum(checks.values())
            line_field_total += len(LINE_FIELDS)
            line_details.append({"expected_index": a, "actual_index": b, "fields": checks})
        line_field_total += len(missing_lines) * len(LINE_FIELDS)
        comparisons.append({"expected_index": i, "actual_index": j, "fields": fields,
                            "line_items": line_details, "missing_line_indexes": missing_lines,
                            "extra_line_indexes": extra_lines})
    for i in missing:
        for field in FIELDS:
            counts[field]["total"] += 1
            counts[field]["present_total"] += int(bool(normalized(expected[i].get(field))))
        line_field_total += len(expected[i].get("line_items", [])) * len(LINE_FIELDS)
    return {"invoice_expected": len(expected), "invoice_predicted": len(actual), "invoice_matched": len(pairs),
            "missing_invoice_indexes": missing, "extra_invoice_indexes": extra, "fields": counts,
            "line_expected": line_expected, "line_predicted": line_actual, "line_exact": line_exact,
            "line_field_correct": line_field_correct, "line_field_total": line_field_total,
            "comparisons": comparisons}


def ratio(numerator, denominator):
    return numerator / denominator if denominator else None


class RateLimitedModels:
    """Pace every token-count and generation request and cap request volume."""
    def __init__(self, models, interval, max_requests):
        self.models, self.interval, self.max_requests = models, interval, max_requests
        self.last = None
        self.counts = Counter()
        self.consecutive_errors = 0
        self.stop_reason = None

    def call(self, name, *args, **kwargs):
        if self.stop_reason or sum(self.counts.values()) >= self.max_requests:
            self.stop_reason = self.stop_reason or "request_budget_exhausted"
            raise RuntimeError("Evaluation request budget exhausted.")
        if self.last is not None:
            time.sleep(max(0, self.interval - (time.monotonic() - self.last)))
        self.last = time.monotonic()
        self.counts[name] += 1
        try:
            result = getattr(self.models, name)(*args, **kwargs)
            self.consecutive_errors = 0
            return result
        except Exception as error:
            self.consecutive_errors += 1
            code = getattr(error, "code", None)
            if code in (429, 401, 403, 404) or self.consecutive_errors >= 3:
                self.stop_reason = f"provider_status_{code}" if code else "repeated_provider_errors"
            raise

    def count_tokens(self, *args, **kwargs):
        return self.call("count_tokens", *args, **kwargs)

    def generate_content(self, *args, **kwargs):
        return self.call("generate_content", *args, **kwargs)


def preflight(path, content):
    kind = DEFAULT_CONFIG.supported_formats.get(path.suffix.lower())
    if kind is None:
        return 415
    if not content:
        return 400
    return 202 if _signature_matches(kind, content[:8192]) else 415


def compare_groups(groups, extractions):
    """Check expected group findings for every participating document."""
    checked = []
    for group in groups:
        available = [extractions.get(name) for name in group["files"]]
        if any(item is None or item.status == ProcessingStatus.FAILED for item in available):
            checked.append({"id": group["id"], "status": "not_evaluated", "expected": group["expected_issue_codes"], "actual": None})
            continue
        result = validate_documents(available)
        documents = []
        for filename, document in zip(group["files"], result.documents):
            codes = sorted({issue.code.value for invoice in document.invoices for issue in invoice.issues}
                           | {issue.code.value for issue in document.issues})
            documents.append({"file": filename, "actual": codes,
                              "missing": sorted(set(group["expected_issue_codes"]) - set(codes))})
        actual = sorted({code for document in documents for code in document["actual"]})
        checked.append({"id": group["id"], "status": "evaluated", "expected": group["expected_issue_codes"],
                        "actual": actual, "missing": sorted({code for document in documents for code in document["missing"]}),
                        "documents": documents})
    return checked


def safe_model(model):
    """Retain structured results while sanitizing potentially sensitive errors."""
    data = model.model_dump(mode="json", exclude_computed_fields=True)
    for error in data.get("errors", []):
        error["message"] = "Processing error; see error code."
    return data


def evaluate(manifest, dataset, client, interval, budget):
    paced = RateLimitedModels(client.models, interval, budget) if client else None
    wrapped = SimpleNamespace(models=paced) if paced else None
    samples, extractions = [], {}
    for sample in manifest["samples"]:
        started = time.perf_counter()
        path = dataset / sample["file"]
        row = {"id": sample["id"], "file": sample["file"], "format": sample["format"],
               "provisional": sample["manual_verification_required"], "outcome": "not_attempted",
               "expected_upload_status": sample["expected_upload"]["http_status"],
               "upload_preflight": None, "document_processing": None, "extraction": None,
               "validation": None, "validation_check": None, "score": None, "error": None,
               "document_processing_seconds": None, "extraction_seconds": None, "validation_seconds": None}
        try:
            content = path.read_bytes()
            if hashlib.sha256(content).hexdigest() != sample["sha256"]:
                raise ValueError("Dataset checksum mismatch.")
            row["upload_preflight"] = preflight(path, content)
            if row["upload_preflight"] != 202:
                row["outcome"] = "rejected_by_preflight"
            else:
                stage_started = time.perf_counter()
                processed = process_document(path.name, content, document_id=sample["id"])
                row["document_processing_seconds"] = round(time.perf_counter() - stage_started, 4)
                row["document_processing"] = {"status": processed.status.value,
                    "errors": [item.error_code for item in processed.errors]}
                if processed.status == ProcessingStatus.FAILED:
                    row["outcome"] = "document_processing_failed"
                elif wrapped is None or paced.stop_reason:
                    row["outcome"] = "extraction_not_attempted"
                    row["error"] = paced.stop_reason if paced else "gemini_credentials_unavailable"
                else:
                    stage_started = time.perf_counter()
                    extraction = extract_document(processed, wrapped)
                    row["extraction_seconds"] = round(time.perf_counter() - stage_started, 4)
                    row["extraction"] = safe_model(extraction)
                    extractions[sample["file"]] = extraction
                    stage_started = time.perf_counter()
                    validation = validate_documents([extraction]).documents[0]
                    row["validation_seconds"] = round(time.perf_counter() - stage_started, 4)
                    row["validation"] = safe_model(validation)
                    row["validation"]["status"] = validation.status.value
                    actual_codes = sorted({issue.code.value for invoice in validation.invoices for issue in invoice.issues} | {issue.code.value for issue in validation.issues})
                    expected_codes = sample["expected_validation"]["issue_codes"]
                    row["validation_check"] = {"expected_status": sample["expected_validation"]["status"],
                        "actual_status": validation.status.value, "expected_codes": expected_codes,
                        "actual_codes": actual_codes, "missing_codes": sorted(set(expected_codes) - set(actual_codes)),
                        "unexpected_codes": sorted(set(actual_codes) - set(expected_codes))}
                    expected = sample["expected_extraction"]["invoices"]
                    predicted = [invoice.model_dump(mode="json", exclude_computed_fields=True) for invoice in extraction.invoices]
                    row["score"] = score_invoices(expected, predicted)
                    row["outcome"] = ("success" if extraction.status == ProcessingStatus.SUCCESS and extraction.invoices
                                      else "extraction_incomplete")
                    if any(error.error_code == "GEMINI_API_429" for error in extraction.errors):
                        paced.stop_reason = "provider_status_429"
        except Exception as error:
            row["outcome"] = "evaluation_error"
            row["error"] = type(error).__name__
        row["elapsed_seconds"] = round(time.perf_counter() - started, 4)
        row["expected_invalid"] = sample["file"].startswith("documents/invalid/")
        if not row["expected_invalid"] and row["outcome"] not in ("extraction_not_attempted", "not_attempted") and row["score"] is None:
            row["score"] = score_invoices(sample["expected_extraction"]["invoices"], [])
        samples.append(row)
        print(f"{sample['id']}: {row['outcome']} ({row['elapsed_seconds']:.2f}s)", flush=True)

    groups = compare_groups(manifest.get("comparison_groups", []), extractions)
    return samples, groups, paced


def summarize(samples, groups, paced):
    valid = [row for row in samples if not row["expected_invalid"]]
    attempted = [row for row in valid if row["score"] is not None]
    fields = {field: {key: sum(row["score"]["fields"][field][key] for row in attempted)
                      for key in ("correct", "total", "present_correct", "present_total")} for field in FIELDS}
    for values in fields.values():
        values["accuracy"] = ratio(values["correct"], values["total"])
        values["present_accuracy"] = ratio(values["present_correct"], values["present_total"])
    count = lambda key: sum(row["score"][key] for row in attempted)
    expected, predicted, matched = count("invoice_expected"), count("invoice_predicted"), count("invoice_matched")
    successes = sum(row["outcome"] == "success" for row in attempted)
    line_expected, line_predicted = count("line_expected"), count("line_predicted")
    invoice_denominator = sum(max(row["score"]["invoice_expected"], row["score"]["invoice_predicted"]) for row in attempted)
    line_denominator = sum(max(row["score"]["line_expected"], row["score"]["line_predicted"]) for row in attempted)
    field_correct = sum(value["correct"] for value in fields.values())
    field_total = sum(value["total"] for value in fields.values())
    present_correct = sum(value["present_correct"] for value in fields.values())
    present_total = sum(value["present_total"] for value in fields.values())
    validation_checks = [row["validation_check"] for row in attempted if row.get("validation_check") is not None]
    breakdown = {}
    for provisional, label in ((False, "not_flagged"), (True, "provisional")):
        subset = [row for row in attempted if row["provisional"] == provisional]
        numerator = sum(sum(row["score"]["fields"][field]["present_correct"] for field in FIELDS) for row in subset)
        denominator = sum(sum(row["score"]["fields"][field]["present_total"] for field in FIELDS) for row in subset)
        breakdown[label] = {"documents_attempted": len(subset), "present_fields_correct": numerator,
                            "present_fields_total": denominator, "present_field_accuracy": ratio(numerator, denominator)}
    stage_times = {}
    for name in ("document_processing_seconds", "extraction_seconds", "validation_seconds"):
        values = [row[name] for row in attempted if row.get(name) is not None]
        stage_times[name] = {"count": len(values), "total": sum(values) if values else None,
                             "mean": ratio(sum(values), len(values))}
    token_usage = {}
    for name in ("input_tokens", "output_tokens", "total_tokens"):
        values = [(row.get("extraction") or {}).get("metrics", {}).get(name) for row in attempted]
        reported = [value for value in values if value is not None]
        token_usage[name] = {"reported_documents": len(reported), "sum_reported": sum(reported) if reported else None}
    return {"dataset_valid_documents": len(valid), "attempted_valid_documents": len(attempted),
            "unattempted_valid_documents": len(valid) - len(attempted),
            "provisional_documents": sum(row["provisional"] for row in valid),
            "attempted_provisional_documents": sum(row["provisional"] for row in attempted),
            "provisional_samples": [{"id": row["id"], "outcome": row["outcome"]} for row in valid if row["provisional"]],
            "successful_documents": successes, "failed_or_incomplete_documents": len(attempted) - successes,
            "document_success_rate": ratio(successes, len(attempted)),
            "document_failure_rate": ratio(len(attempted) - successes, len(attempted)),
            "invoice_detection": {"expected": expected, "predicted": predicted, "matched": matched,
                                  "precision": ratio(matched, predicted), "recall": ratio(matched, expected),
                                  "accuracy": ratio(matched, invoice_denominator)},
            "field_accuracy": fields,
            "overall_field_accuracy": {"correct": field_correct, "total": field_total,
                "accuracy": ratio(field_correct, field_total), "present_correct": present_correct,
                "present_total": present_total, "present_accuracy": ratio(present_correct, present_total)},
            "label_review_breakdown": breakdown,
            "individual_validation": {"evaluated": len(validation_checks),
                "status_matches": sum(item["expected_status"] == item["actual_status"] for item in validation_checks),
                "exact_issue_set_matches": sum(not item["missing_codes"] and not item["unexpected_codes"] for item in validation_checks)},
            "line_items": {"expected": line_expected, "predicted": line_predicted, "exact_matches": count("line_exact"),
                           "exact_accuracy": ratio(count("line_exact"), line_denominator),
                           "field_accuracy": ratio(count("line_field_correct"), count("line_field_total"))},
            "processing_time_seconds": {"total": round(sum(row["elapsed_seconds"] for row in samples), 4),
                "mean_attempted_valid": ratio(sum(row["elapsed_seconds"] for row in attempted), len(attempted)),
                "stages": stage_times},
            "token_usage": token_usage,
            "expected_invalid": [row for row in samples if row["expected_invalid"]],
            "groups": groups, "provider_requests": dict(paced.counts) if paced else {},
            "stop_reason": paced.stop_reason if paced else "gemini_credentials_unavailable"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--min-request-interval", type=float, default=12.0, help="Minimum seconds between Gemini requests (default: 12).")
    parser.add_argument("--max-requests", type=int, default=80, help="Maximum token-count plus generation requests (default: 80).")
    parser.add_argument("--overwrite", action="store_true", help="Replace existing result files.")
    args = parser.parse_args()
    if args.min_request_interval < 0 or args.max_requests < 1:
        parser.error("Interval must be nonnegative and max requests must be positive.")
    dataset = Path(__file__).resolve().parent
    output = dataset / "results"
    if not args.overwrite and any((output / name).exists() for name in ("results.csv", "results.json", "summary.json")):
        parser.error("Results already exist; use --overwrite to replace them.")
    manifest = json.loads((dataset / "ground_truth.json").read_text(encoding="utf-8"))
    verification = json.loads((dataset / "dataset_validation.json").read_text(encoding="utf-8"))
    if verification.get("errors"):
        parser.error("Dataset verification reports errors; correct them before evaluating.")
    key = gemini_api_key()
    try:
        client = initialize_gemini_client(api_key=key) if key and key.strip() else None
    except Exception:
        client = None
    samples, groups, paced = evaluate(manifest, dataset, client, args.min_request_interval, args.max_requests)
    summary = summarize(samples, groups, paced)
    summary.update({"generated_at": datetime.now(UTC).isoformat(), "model": GEMINI_MODEL,
        "minimum_request_interval_seconds": args.min_request_interval, "request_budget": args.max_requests,
        "dataset_check_errors": verification.get("errors"), "dataset_check_warnings": verification.get("warnings"),
        "method": "Exact casefolded identities with evidence-backed singleton fallback; decimal equivalence; expected-field denominator; provisional labels included and disclosed. Failed attempts count as missed expected fields; unattempted cases are separate."})
    output.mkdir(parents=True, exist_ok=True)
    (output / "results.json").write_text(json.dumps({"samples": samples, "groups": groups}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (output / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    with (output / "results.csv").open("w", encoding="utf-8", newline="") as handle:
        names = ["id", "file", "format", "provisional", "expected_invalid", "expected_upload_status", "upload_preflight", "outcome", "elapsed_seconds", "document_processing_seconds", "extraction_seconds", "validation_seconds", "invoice_expected", "invoice_predicted", "invoice_matched", "line_expected", "line_predicted", "line_exact", "validation_expected", "validation_actual", "validation_missing", "validation_unexpected", "error"]
        writer = csv.DictWriter(handle, fieldnames=names, extrasaction="ignore")
        writer.writeheader()
        for row in samples:
            score, validation = row["score"] or {}, row["validation_check"] or {}
            writer.writerow({**row, **{key: score.get(key) for key in ("invoice_expected", "invoice_predicted", "invoice_matched", "line_expected", "line_predicted", "line_exact")},
                "validation_expected": ";".join(validation.get("expected_codes", [])),
                "validation_actual": ";".join(validation.get("actual_codes", [])),
                "validation_missing": ";".join(validation.get("missing_codes", [])),
                "validation_unexpected": ";".join(validation.get("unexpected_codes", []))})
    print(f"Results written to {output}; attempted {summary['attempted_valid_documents']}/{summary['dataset_valid_documents']} readable documents.")
    if summary["unattempted_valid_documents"]:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
