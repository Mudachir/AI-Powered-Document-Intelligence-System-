from datetime import date
from decimal import Decimal
import unittest
from app.ai_extraction.models import ExtractionIssue, InvoiceData, InvoiceLineItem, SourceReference
from app.validation.models import InvoiceValidationResult, ValidationConfig, ValidationIssueCode, ValidationStatus
from app.validation.field_validation import is_missing_value, validate_invoice_fields

class TestFieldValidation(unittest.TestCase):

    def make_invoice(self):

        return InvoiceData(
            invoice_number="INV-001",
            invoice_date=date(2026, 1, 15),
            supplier_name="Example Supplier",
            customer_name="Example Customer",
            subtotal=Decimal("100.00"),
            tax=Decimal("25.00"),
            total=Decimal("125.00"),
            currency="DKK",
            line_items=[
                InvoiceLineItem(
                    description="Product A",
                    quantity=Decimal("2"),
                    unit_price=Decimal("50.00"),
                    amount=Decimal("100.00")
                )
            ]
        )

    def test_missing_values(self):

        for value in [None, "", "   ", [], {}, ()]:

            with self.subTest(value=value):
                self.assertTrue(is_missing_value(value))

    def test_zero_not_missing(self):

        self.assertFalse(is_missing_value(0))
        self.assertFalse(is_missing_value(Decimal("0.00")))

    def test_complete_invoice(self):

        invoice = self.make_invoice()

        self.assertEqual(
            validate_invoice_fields(invoice),
            []
        )

    def test_missing_invoice_number(self):

        invoice = self.make_invoice()
        invoice.invoice_number = None

        issues = validate_invoice_fields(invoice)

        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].field, "invoice_number")
        self.assertEqual(
            issues[0].code,
            ValidationIssueCode.MISSING_FIELD
        )

    def test_empty_supplier_name(self):

        invoice = self.make_invoice()
        invoice.supplier_name = "   "

        issues = validate_invoice_fields(invoice)

        self.assertEqual(issues[0].field, "supplier_name")

    def test_missing_line_items(self):

        invoice = self.make_invoice()
        invoice.line_items = []

        issues = validate_invoice_fields(invoice)

        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].field, "line_items")

    def test_missing_line_item_quantity(self):

        invoice = self.make_invoice()
        invoice.line_items[0].quantity = None

        issues = validate_invoice_fields(invoice)

        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].field, "quantity")
        self.assertEqual(issues[0].line_item_index, 0)

    def test_zero_tax_allowed(self):

        invoice = self.make_invoice()
        invoice.tax = Decimal("0.00")

        issues = validate_invoice_fields(invoice)

        self.assertEqual(issues, [])

    def test_uncertain_extraction(self):

        invoice = self.make_invoice()

        invoice.issues.append(
            ExtractionIssue(
                field_name="total",
                issue_type="ambiguous",
                message="Total amount is uncertain."
            )
        )

        issues = validate_invoice_fields(invoice)

        self.assertEqual(len(issues), 1)
        self.assertEqual(
            issues[0].code,
            ValidationIssueCode.UNCERTAIN_FIELD
        )

    def test_unreadable_line_item(self):

        invoice = self.make_invoice()

        invoice.line_items[0].issues.append(
            ExtractionIssue(
                field_name="unit_price",
                issue_type="unreadable",
                message="Unit price is unclear.",
                raw_value="5?"
            )
        )

        issues = validate_invoice_fields(invoice)

        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].line_item_index, 0)
        self.assertEqual(issues[0].actual_value, "5?")

    def test_duplicate_issue_prevention(self):

        invoice = self.make_invoice()
        invoice.invoice_number = None

        invoice.issues.append(
            ExtractionIssue(
                field_name="invoice_number",
                issue_type="missing",
                message="Invoice number not found."
            )
        )

        issues = validate_invoice_fields(invoice)

        self.assertEqual(len(issues), 1)

    def test_source_preservation(self):

        invoice = self.make_invoice()
        invoice.invoice_number = None

        invoice.sources = [
            SourceReference(page_numbers=[1])
        ]

        issues = validate_invoice_fields(invoice)

        self.assertEqual(
            issues[0].sources[0].page_numbers,
            [1]
        )

    def test_custom_required_fields(self):

        invoice = self.make_invoice()
        invoice.customer_name = None

        config = ValidationConfig(
            required_invoice_fields=("invoice_number",)
        )

        issues = validate_invoice_fields(invoice, config)

        self.assertEqual(issues, [])

    def test_original_invoice_preserved(self):

        invoice = self.make_invoice()
        invoice.total = None

        original = invoice.model_dump()

        validate_invoice_fields(invoice)

        self.assertEqual(invoice.model_dump(), original)

    def test_manual_review_flag(self):

        invoice = self.make_invoice()
        invoice.total = None

        result = InvoiceValidationResult(
            invoice_index=0,
            invoice=invoice,
            issues=validate_invoice_fields(invoice)
        )

        self.assertTrue(result.requires_manual_review)

        self.assertEqual(
            result.status,
            ValidationStatus.REQUIRES_REVIEW
        )


