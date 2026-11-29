from decimal import Decimal
import unittest
from pydantic import ValidationError
from app.ai_extraction.models import InvoiceData
from app.document_processing.models import ProcessingStatus
from app.validation.models import BatchValidationResult, DocumentValidationResult, InvoiceValidationResult, ValidationConfig, ValidationIssue, ValidationIssueCode, ValidationStatus

class TestValidationModels(unittest.TestCase):

    def make_invoice(self):

        return InvoiceData(
            invoice_number="INV-001",
            supplier_name="Example Supplier",
            subtotal=Decimal("1000.00"),
            tax=Decimal("250.00"),
            total=Decimal("1250.00"),
            currency="DKK"
        )

    def make_issue(self):

        return ValidationIssue(
            code=ValidationIssueCode.TOTAL_MISMATCH,
            field="total",
            message="Total calculation mismatch.",
            expected_value="1250.00",
            actual_value="1300.00",
            difference=Decimal("50.00")
        )

    def make_document(self, invoices=None,
                      status=ProcessingStatus.SUCCESS):

        return DocumentValidationResult(
            document_id="doc-001",
            filename="invoice.pdf",
            file_type="pdf",
            extraction_status=status,
            invoices=invoices or []
        )

    def test_validation_issue(self):

        issue = self.make_issue()

        self.assertEqual(
            issue.code,
            ValidationIssueCode.TOTAL_MISMATCH
        )

        self.assertEqual(
            issue.difference,
            Decimal("50.00")
        )

    def test_invoice_without_issues(self):

        result = InvoiceValidationResult(
            invoice_index=0,
            invoice=self.make_invoice()
        )

        self.assertEqual(
            result.status,
            ValidationStatus.VALID
        )

        self.assertFalse(result.requires_manual_review)
        self.assertEqual(result.issue_count, 0)

    def test_invoice_with_issues(self):

        result = InvoiceValidationResult(
            invoice_index=0,
            invoice=self.make_invoice(),
            issues=[self.make_issue()]
        )

        self.assertEqual(
            result.status,
            ValidationStatus.REQUIRES_REVIEW
        )

        self.assertTrue(result.requires_manual_review)
        self.assertEqual(result.issue_count, 1)

    def test_missing_invoice_number_supported(self):

        result = InvoiceValidationResult(
            invoice_index=0,
            invoice=InvoiceData(invoice_number=None)
        )

        self.assertIsNone(result.invoice.invoice_number)

    def test_original_invoice_preserved(self):

        invoice = self.make_invoice()
        original = invoice.model_dump()

        InvoiceValidationResult(
            invoice_index=0,
            invoice=invoice,
            issues=[self.make_issue()]
        )

        self.assertEqual(
            invoice.model_dump(),
            original
        )

    def test_valid_document(self):

        invoice = InvoiceValidationResult(
            invoice_index=0,
            invoice=self.make_invoice()
        )

        document = self.make_document([invoice])

        self.assertEqual(
            document.status,
            ValidationStatus.VALID
        )

        self.assertFalse(document.requires_manual_review)

    def test_document_requiring_review(self):

        invoice = InvoiceValidationResult(
            invoice_index=0,
            invoice=self.make_invoice(),
            issues=[self.make_issue()]
        )

        document = self.make_document([invoice])

        self.assertTrue(document.requires_manual_review)
        self.assertEqual(document.issue_count, 1)

    def test_failed_extraction(self):

        document = self.make_document(
            status=ProcessingStatus.FAILED
        )

        self.assertEqual(
            document.status,
            ValidationStatus.NOT_VALIDATED
        )

        self.assertTrue(document.requires_manual_review)

    def test_empty_extraction(self):

        document = self.make_document()

        self.assertEqual(
            document.status,
            ValidationStatus.NOT_VALIDATED
        )

        self.assertTrue(document.requires_manual_review)

    def test_partial_extraction(self):

        invoice = InvoiceValidationResult(
            invoice_index=0,
            invoice=self.make_invoice()
        )

        document = self.make_document(
            [invoice],
            status=ProcessingStatus.PARTIAL_SUCCESS
        )

        self.assertTrue(document.requires_manual_review)

    def test_batch_summary(self):

        valid_invoice = InvoiceValidationResult(
            invoice_index=0,
            invoice=self.make_invoice()
        )

        invalid_invoice = InvoiceValidationResult(
            invoice_index=1,
            invoice=self.make_invoice(),
            issues=[self.make_issue()]
        )

        document = self.make_document([
            valid_invoice,
            invalid_invoice
        ])

        batch = BatchValidationResult(
            documents=[document]
        )

        self.assertEqual(batch.total_documents, 1)
        self.assertEqual(batch.total_invoices, 2)
        self.assertEqual(batch.valid_invoices, 1)
        self.assertEqual(batch.invoices_requiring_review, 1)
        self.assertEqual(batch.documents_requiring_review, 1)
        self.assertEqual(batch.total_issues, 1)

    def test_default_tolerance(self):

        config = ValidationConfig()

        self.assertEqual(
            config.monetary_tolerance,
            Decimal("0.01")
        )

    def test_custom_tolerance(self):

        config = ValidationConfig(
            monetary_tolerance=Decimal("0.05")
        )

        self.assertEqual(
            config.monetary_tolerance,
            Decimal("0.05")
        )

    def test_negative_tolerance_rejected(self):

        with self.assertRaises(ValidationError):

            ValidationConfig(
                monetary_tolerance=Decimal("-0.01")
            )

    def test_json_serialization(self):

        result = InvoiceValidationResult(
            invoice_index=0,
            invoice=self.make_invoice(),
            issues=[self.make_issue()]
        )

        output = result.model_dump(mode="json")

        self.assertEqual(
            output["status"],
            "requires_review"
        )

        self.assertTrue(
            output["requires_manual_review"]
        )

        self.assertEqual(
            output["issues"][0]["difference"],
            "50.00"
        )


