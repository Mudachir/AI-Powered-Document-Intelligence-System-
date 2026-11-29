from decimal import Decimal
import unittest
from app.ai_extraction.models import InvoiceData, InvoiceExtractionResult, SourceReference
from app.document_processing.models import ProcessingStatus
from app.validation.duplicate_detection import normalize_invoice_identity, get_invoice_identity, detect_duplicate_invoices
from app.validation.models import InvoiceValidationResult, ValidationIssueCode

class TestDuplicateDetection(unittest.TestCase):

    def make_invoice(
        self,
        number="INV-001",
        supplier="Company A"
    ):

        return InvoiceData(
            invoice_number=number,
            supplier_name=supplier,
            subtotal=Decimal("100.00"),
            tax=Decimal("25.00"),
            total=Decimal("125.00"),
            currency="DKK"
        )

    def make_document(
        self,
        document_id,
        invoices,
        filename="invoice.pdf",
        file_type="pdf",
        status=ProcessingStatus.SUCCESS
    ):

        return InvoiceExtractionResult(
            document_id=document_id,
            filename=filename,
            file_type=file_type,
            status=status,
            invoices=invoices
        )

    def test_identity_normalization(self):

        self.assertEqual(
            normalize_invoice_identity("  Company   A  "),
            "company a"
        )

    def test_missing_identity(self):

        for value in [None, "", "   "]:

            self.assertIsNone(
                normalize_invoice_identity(value)
            )

    def test_identity_generation(self):

        invoice = self.make_invoice()

        self.assertEqual(
            get_invoice_identity(invoice),
            ("company a", "inv-001")
        )

    def test_no_duplicates(self):

        document = self.make_document(
            "doc-001",
            [
                self.make_invoice("INV-001"),
                self.make_invoice("INV-002")
            ]
        )

        self.assertEqual(
            detect_duplicate_invoices([document]),
            {}
        )

    def test_duplicate_within_document(self):

        document = self.make_document(
            "doc-001",
            [
                self.make_invoice(),
                self.make_invoice()
            ]
        )

        issues = detect_duplicate_invoices([document])

        self.assertEqual(len(issues), 2)
        self.assertIn(("doc-001", 0), issues)
        self.assertIn(("doc-001", 1), issues)

    def test_duplicate_across_documents(self):

        first = self.make_document(
            "doc-001",
            [self.make_invoice()]
        )

        second = self.make_document(
            "doc-002",
            [self.make_invoice()]
        )

        issues = detect_duplicate_invoices(
            [first, second]
        )

        self.assertEqual(len(issues), 2)

    def test_duplicate_across_file_formats(self):

        pdf = self.make_document(
            "doc-001",
            [self.make_invoice()],
            filename="invoice.pdf"
        )

        excel = self.make_document(
            "doc-002",
            [self.make_invoice()],
            filename="records.xlsx",
            file_type="xlsx"
        )

        issues = detect_duplicate_invoices(
            [pdf, excel]
        )

        self.assertEqual(len(issues), 2)

    def test_case_insensitive_matching(self):

        document = self.make_document(
            "doc-001",
            [
                self.make_invoice("INV-001", "Company A"),
                self.make_invoice("inv-001", "COMPANY A")
            ]
        )

        self.assertEqual(
            len(detect_duplicate_invoices([document])),
            2
        )

    def test_different_suppliers(self):

        document = self.make_document(
            "doc-001",
            [
                self.make_invoice("INV-001", "Company A"),
                self.make_invoice("INV-001", "Company B")
            ]
        )

        self.assertEqual(
            detect_duplicate_invoices([document]),
            {}
        )

    def test_missing_invoice_numbers(self):

        document = self.make_document(
            "doc-001",
            [
                self.make_invoice(None),
                self.make_invoice(None)
            ]
        )

        self.assertEqual(
            detect_duplicate_invoices([document]),
            {}
        )

    def test_missing_supplier_names(self):

        document = self.make_document(
            "doc-001",
            [
                self.make_invoice(supplier=None),
                self.make_invoice(supplier=None)
            ]
        )

        self.assertEqual(
            detect_duplicate_invoices([document]),
            {}
        )

    def test_leading_zeros_preserved(self):

        document = self.make_document(
            "doc-001",
            [
                self.make_invoice("001"),
                self.make_invoice("1")
            ]
        )

        self.assertEqual(
            detect_duplicate_invoices([document]),
            {}
        )

    def test_duplicate_issue_code(self):

        document = self.make_document(
            "doc-001",
            [
                self.make_invoice(),
                self.make_invoice()
            ]
        )

        issues = detect_duplicate_invoices([document])

        self.assertEqual(
            issues[("doc-001", 0)][0].code,
            ValidationIssueCode.DUPLICATE_INVOICE
        )

    def test_related_document_reference(self):

        first = self.make_document(
            "doc-001",
            [self.make_invoice()],
            filename="first.pdf"
        )

        second = self.make_document(
            "doc-002",
            [self.make_invoice()],
            filename="second.xlsx",
            file_type="xlsx"
        )

        issues = detect_duplicate_invoices(
            [first, second]
        )

        message = issues[("doc-001", 0)][0].message

        self.assertIn("second.xlsx", message)
        self.assertIn("doc-002", message)

    def test_source_preservation(self):

        invoice = self.make_invoice()

        invoice.sources = [
            SourceReference(page_numbers=[1])
        ]

        document = self.make_document(
            "doc-001",
            [invoice, self.make_invoice()]
        )

        issues = detect_duplicate_invoices([document])

        self.assertEqual(
            issues[("doc-001", 0)][0].sources[0].page_numbers,
            [1]
        )

    def test_empty_batch(self):

        self.assertEqual(
            detect_duplicate_invoices([]),
            {}
        )

    def test_partial_extraction_included(self):

        first = self.make_document(
            "doc-001",
            [self.make_invoice()]
        )

        second = self.make_document(
            "doc-002",
            [self.make_invoice()],
            status=ProcessingStatus.PARTIAL_SUCCESS
        )

        self.assertEqual(
            len(detect_duplicate_invoices([first, second])),
            2
        )

    def test_original_data_preserved(self):

        document = self.make_document(
            "doc-001",
            [
                self.make_invoice(),
                self.make_invoice()
            ]
        )

        original = document.model_dump()

        detect_duplicate_invoices([document])

        self.assertEqual(
            document.model_dump(),
            original
        )

    def test_manual_review_flag(self):

        invoice = self.make_invoice()

        document = self.make_document(
            "doc-001",
            [invoice, self.make_invoice()]
        )

        issues = detect_duplicate_invoices([document])

        result = InvoiceValidationResult(
            invoice_index=0,
            invoice=invoice,
            issues=issues[("doc-001", 0)]
        )

        self.assertTrue(result.requires_manual_review)

    def test_multiple_duplicate_records(self):

        document = self.make_document(
            "doc-001",
            [
                self.make_invoice(),
                self.make_invoice(),
                self.make_invoice()
            ]
        )

        issues = detect_duplicate_invoices([document])

        self.assertEqual(len(issues), 3)

        for invoice_issues in issues.values():

            self.assertEqual(len(invoice_issues), 1)


