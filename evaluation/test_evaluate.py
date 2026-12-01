"""Focused evaluation metric tests; no external calls."""

from types import SimpleNamespace
import hashlib

import pytest

import evaluate as runner
from evaluate import RateLimitedModels, align, compare_groups, equivalent, score_invoices, summarize


def invoice(number="A", **changes):
    result = {"invoice_number": number, "invoice_date": "2026-01-01", "supplier_name": "Supplier",
              "customer_name": None, "subtotal": "100.00", "tax": "10", "total": "110.00",
              "currency": "USD", "line_items": [{"description": "Item", "quantity": "2",
              "unit_price": "50.00", "amount": "100.00"}]}
    result.update(changes)
    return result


def test_decimal_equivalence_missing_and_text():
    assert equivalent("total", "100.00", "100.0")
    assert not equivalent("total", "100.00", "100.01")
    assert not equivalent("total", "NaN", "NaN")
    assert equivalent("customer_name", None, " ")
    assert not equivalent("customer_name", None, "Customer")
    assert equivalent("supplier_name", " Acme   INC ", "acme inc")


def test_multi_invoice_matching_accounts_for_missing_and_extra():
    expected = [invoice("A"), invoice("B"), invoice("C")]
    actual = [invoice("B"), invoice("A"), invoice("unexpected"), invoice("extra")]
    score = score_invoices(expected, actual)
    assert score["invoice_matched"] == 2
    assert score["missing_invoice_indexes"] == [2]
    assert score["extra_invoice_indexes"] == [2, 3]
    assert score["fields"]["invoice_number"]["total"] == 3
    assert score["fields"]["invoice_number"]["correct"] == 2
    assert score["line_expected"] == 3 and score["line_predicted"] == 4


def test_singleton_fallback_scores_wrong_invoice_and_line_values():
    score = score_invoices([invoice("A")], [invoice("wrong", line_items=[
        {"description": "Other", "quantity": "2.0", "unit_price": "50", "amount": "100"}])])
    assert score["invoice_matched"] == 1
    assert score["fields"]["invoice_number"]["correct"] == 0
    assert score["line_exact"] == 0 and score["line_field_correct"] == 3


def test_alignment_does_not_reuse_duplicate_predictions():
    pairs, missing, extra = align([invoice("A"), invoice("A")], [invoice("A")], "invoice_number")
    assert pairs == [(0, 0)] and missing == [1] and extra == []


def test_unrelated_singleton_is_not_mistaken_for_a_match():
    expected = invoice("A")
    unrelated = invoice("Z", supplier_name="Different", invoice_date="2020-01-01", total="999")
    score = score_invoices([expected], [unrelated])
    assert score["invoice_matched"] == 0
    assert score["missing_invoice_indexes"] == [0] and score["extra_invoice_indexes"] == [0]


def test_summary_keeps_failed_and_unattempted_separate():
    empty = score_invoices([invoice()], [])
    rows = [dict(expected_invalid=False, provisional=True, outcome="extraction_incomplete", score=empty, elapsed_seconds=1),
            dict(expected_invalid=False, provisional=False, outcome="extraction_not_attempted", score=None, elapsed_seconds=0),
            dict(expected_invalid=True, provisional=False, outcome="rejected_by_preflight", score=None, elapsed_seconds=0)]
    for i, row in enumerate(rows):
        row["id"] = str(i)
    summary = summarize(rows, [], None)
    assert summary["attempted_valid_documents"] == 1 and summary["unattempted_valid_documents"] == 1
    assert summary["document_failure_rate"] == 1 and summary["invoice_detection"]["recall"] == 0
    assert summary["provisional_samples"] == [{"id": "0", "outcome": "extraction_incomplete"}]


def test_accuracy_penalizes_missing_and_extra_lines_in_different_documents():
    missed = score_invoices([invoice()], [invoice(line_items=[])])
    extra = score_invoices([invoice()], [invoice(line_items=[invoice()["line_items"][0],
        {"description": "Extra", "quantity": "1", "unit_price": "1", "amount": "1"}])])
    rows = [dict(id="a", expected_invalid=False, provisional=False, outcome="success", score=missed, elapsed_seconds=1),
            dict(id="b", expected_invalid=False, provisional=False, outcome="success", score=extra, elapsed_seconds=1)]
    summary = summarize(rows, [], None)
    assert summary["line_items"]["exact_matches"] == 1
    assert summary["line_items"]["exact_accuracy"] == pytest.approx(1 / 3)


def test_request_cap_counts_token_checks_and_generation():
    models = RateLimitedModels(SimpleNamespace(count_tokens=lambda **_: 1, generate_content=lambda **_: 2), 0, 2)
    assert models.count_tokens() == 1
    assert models.generate_content() == 2
    with pytest.raises(RuntimeError):
        models.count_tokens()
    assert models.stop_reason == "request_budget_exhausted"
    assert sum(models.counts.values()) == 2


def test_unavailable_provider_and_invalid_files_are_reported(tmp_path, monkeypatch):
    from app.document_processing.models import ProcessingStatus
    valid = tmp_path / "sample.pdf"
    valid.write_bytes(b"%PDF-synthetic")
    invalid = tmp_path / "empty.pdf"
    invalid.write_bytes(b"")
    def sample(path, expected_invalid):
        return {"id": path.stem, "file": path.name, "format": "pdf", "manual_verification_required": False,
                "expected_upload": {"http_status": 400 if expected_invalid else 202},
                "expected_extraction": {"invoices": [] if expected_invalid else [invoice()]}}
    manifest = {"samples": [sample(valid, False), sample(invalid, True)], "comparison_groups": []}
    for item in manifest["samples"]:
        item["sha256"] = hashlib.sha256((tmp_path / item["file"]).read_bytes()).hexdigest()
        if item["id"] == "empty":
            item["file"] = "documents/invalid/empty.pdf"
            destination = tmp_path / item["file"]
            destination.parent.mkdir(parents=True)
            destination.write_bytes(b"")
    monkeypatch.setattr(runner, "process_document", lambda *args, **kwargs: SimpleNamespace(status=ProcessingStatus.SUCCESS, errors=[]))
    samples, _, paced = runner.evaluate(manifest, tmp_path, None, 0, 5)
    assert paced is None
    assert samples[0]["outcome"] == "extraction_not_attempted" and samples[0]["score"] is None
    assert samples[1]["expected_invalid"] and samples[1]["upload_preflight"] == 400


def test_group_findings_are_checked_for_each_document():
    from app.ai_extraction.models import InvoiceExtractionResult
    from app.document_processing.models import ProcessingStatus
    extractions = {name: InvoiceExtractionResult(document_id=name, filename=name, file_type="pdf",
        status=ProcessingStatus.SUCCESS, invoices=[invoice()]) for name in ("one", "two")}
    group = {"id": "duplicates", "files": ["one", "two"], "expected_issue_codes": ["DUPLICATE_INVOICE"]}
    result = compare_groups([group], extractions)[0]
    assert result["status"] == "evaluated" and result["missing"] == []
    assert len(result["documents"]) == 2 and all(not item["missing"] for item in result["documents"])
    assert compare_groups([group], {"one": extractions["one"]})[0]["status"] == "not_evaluated"
