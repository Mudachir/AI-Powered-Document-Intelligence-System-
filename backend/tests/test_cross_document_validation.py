from datetime import date
from decimal import Decimal
import unittest
from app.ai_extraction.models import InvoiceData, InvoiceLineItem, InvoiceExtractionResult, SourceReference
from app.document_processing.models import ProcessingStatus
from app.validation.cross_document_validation import validate_cross_documents
from app.validation.models import InvoiceValidationResult, ValidationConfig, ValidationIssueCode

class TestCrossDocumentValidation(unittest.TestCase):

    def make_invoice(self):

        return InvoiceData(
            invoice_number="INV-001",
            invoice_date=date(2026, 1, 15),
            supplier_name="Company A",
            customer_name="Customer A",
            subtotal=Decimal("350.00"),
            tax=Decimal("87.50"),
            total=Decimal("437.50"),
            currency="DKK",
            line_items=[
                InvoiceLineItem(
                    description="Product A",
                    quantity=Decimal("2"),
                    unit_price=Decimal("100.00"),
                    amount=Decimal("200.00")
                ),
                InvoiceLineItem(
                    description="Product B",
                    quantity=Decimal("3"),
                    unit_price=Decimal("50.00"),
                    amount=Decimal("150.00")
                )
            ]
        )

    def make_document(
        self,
        document_id,
        invoice,
        filename="invoice.pdf",
        file_type="pdf"
    ):

        return InvoiceExtractionResult(
            document_id=document_id,
            filename=filename,
            file_type=file_type,
            status=ProcessingStatus.SUCCESS,
            invoices=[invoice]
        )

    def make_batch(self, first=None, second=None):

        return [
            self.make_document(
                "doc-001",
                first if first is not None
                else self.make_invoice()
            ),
            self.make_document(
                "doc-002",
                second if second is not None
                else self.make_invoice(),
                filename="records.xlsx",
                file_type="xlsx"
            )
        ]

    def get_issues(self, first=None, second=None, config=None):

        batch = self.make_batch(first, second)

        results = validate_cross_documents(batch, config)

        return results.get(("doc-001", 0), [])

    def test_matching_invoices(self):

        self.assertEqual(
            validate_cross_documents(self.make_batch()),
            {}
        )

    def test_total_mismatch(self):

        invoice = self.make_invoice()
        invoice.total = Decimal("450.00")

        issues = self.get_issues(second=invoice)

        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].field, "total")
        self.assertEqual(
            issues[0].difference,
            Decimal("12.50")
        )

    def test_subtotal_mismatch(self):

        invoice = self.make_invoice()
        invoice.subtotal = Decimal("360.00")

        issues = self.get_issues(second=invoice)

        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].field, "subtotal")

    def test_tax_mismatch(self):

        invoice = self.make_invoice()
        invoice.tax = Decimal("90.00")

        issues = self.get_issues(second=invoice)

        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].field, "tax")

    def test_invoice_date_mismatch(self):

        invoice = self.make_invoice()
        invoice.invoice_date = date(2026, 1, 20)

        issues = self.get_issues(second=invoice)

        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].field, "invoice_date")

    def test_customer_name_mismatch(self):

        invoice = self.make_invoice()
        invoice.customer_name = "Customer B"

        issues = self.get_issues(second=invoice)

        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].field, "customer_name")

    def test_customer_name_normalization(self):

        invoice = self.make_invoice()
        invoice.customer_name = "  CUSTOMER   A  "

        self.assertEqual(
            self.get_issues(second=invoice),
            []
        )

    def test_currency_mismatch(self):

        invoice = self.make_invoice()
        invoice.currency = "EUR"
        invoice.total = Decimal("500.00")

        issues = self.get_issues(second=invoice)

        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].field, "currency")

    def test_missing_currency(self):

        invoice = self.make_invoice()
        invoice.currency = None
        invoice.total = Decimal("500.00")

        self.assertEqual(
            self.get_issues(second=invoice),
            []
        )

    def test_missing_field_not_mismatch(self):

        invoice = self.make_invoice()
        invoice.total = None

        self.assertEqual(
            self.get_issues(second=invoice),
            []
        )

    def test_monetary_tolerance(self):

        invoice = self.make_invoice()
        invoice.total = Decimal("437.51")

        self.assertEqual(
            self.get_issues(second=invoice),
            []
        )

    def test_custom_tolerance(self):

        invoice = self.make_invoice()
        invoice.total = Decimal("437.54")

        config = ValidationConfig(
            monetary_tolerance=Decimal("0.05")
        )

        self.assertEqual(
            self.get_issues(second=invoice, config=config),
            []
        )

    def test_line_item_order_independent(self):

        invoice = self.make_invoice()
        invoice.line_items.reverse()

        self.assertEqual(
            self.get_issues(second=invoice),
            []
        )

    def test_line_item_quantity_mismatch(self):

        invoice = self.make_invoice()
        invoice.line_items[0].quantity = Decimal("2.01")

        issues = self.get_issues(second=invoice)

        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].field, "quantity")
        self.assertEqual(issues[0].line_item_index, 0)

    def test_line_item_price_mismatch(self):

        invoice = self.make_invoice()
        invoice.line_items[0].unit_price = Decimal("110.00")

        issues = self.get_issues(second=invoice)

        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].field, "unit_price")

    def test_line_item_amount_mismatch(self):

        invoice = self.make_invoice()
        invoice.line_items[0].amount = Decimal("210.00")

        issues = self.get_issues(second=invoice)

        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].field, "amount")

    def test_line_item_count_mismatch(self):

        invoice = self.make_invoice()
        invoice.line_items.pop()

        issues = self.get_issues(second=invoice)

        self.assertEqual(
            {issue.field for issue in issues},
            {"line_item_count", "description"}
        )

    def test_ambiguous_line_items_skipped(self):

        first = self.make_invoice()
        second = self.make_invoice()

        first.line_items[1].description = "Product A"
        second.line_items[1].description = "Product A"

        second.line_items[0].unit_price = Decimal("999.00")

        self.assertEqual(
            self.get_issues(first, second),
            []
        )

    def test_different_invoice_identity(self):

        invoice = self.make_invoice()
        invoice.invoice_number = "INV-002"
        invoice.total = Decimal("500.00")

        self.assertEqual(
            self.get_issues(second=invoice),
            []
        )

    def test_same_document_excluded(self):

        document = self.make_document(
            "doc-001",
            self.make_invoice()
        )

        invoice = self.make_invoice()
        invoice.total = Decimal("500.00")

        document.invoices.append(invoice)

        self.assertEqual(
            validate_cross_documents([document]),
            {}
        )

    def test_both_documents_flagged(self):

        invoice = self.make_invoice()
        invoice.total = Decimal("500.00")

        issues = validate_cross_documents(
            self.make_batch(second=invoice)
        )

        self.assertIn(("doc-001", 0), issues)
        self.assertIn(("doc-002", 0), issues)

        self.assertEqual(
            issues[("doc-001", 0)][0].code,
            ValidationIssueCode.CROSS_DOCUMENT_MISMATCH
        )

    def test_related_document_reference(self):

        invoice = self.make_invoice()
        invoice.total = Decimal("500.00")

        issues = self.get_issues(second=invoice)

        self.assertIn("doc-002", issues[0].message)
        self.assertIn("records.xlsx", issues[0].message)

    def test_source_preservation(self):

        first = self.make_invoice()
        second = self.make_invoice()

        first.sources = [
            SourceReference(page_numbers=[1])
        ]

        second.total = Decimal("500.00")

        issues = self.get_issues(first, second)

        self.assertEqual(
            issues[0].sources[0].page_numbers,
            [1]
        )

    def test_original_data_preserved(self):

        invoice = self.make_invoice()
        invoice.total = Decimal("500.00")

        documents = self.make_batch(second=invoice)

        original = [
            document.model_dump()
            for document in documents
        ]

        validate_cross_documents(documents)

        self.assertEqual(
            [doc.model_dump() for doc in documents],
            original
        )

    def test_manual_review_flag(self):

        invoice = self.make_invoice()
        invoice.total = Decimal("500.00")

        issues = self.get_issues(second=invoice)

        result = InvoiceValidationResult(
            invoice_index=0,
            invoice=self.make_invoice(),
            issues=issues
        )

        self.assertTrue(result.requires_manual_review)

    def test_empty_batch(self):

        self.assertEqual(
            validate_cross_documents([]),
            {}
        )


