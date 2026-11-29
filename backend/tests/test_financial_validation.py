from decimal import Decimal
import unittest
from app.ai_extraction.models import InvoiceData, InvoiceLineItem, SourceReference
from app.validation.models import InvoiceValidationResult, ValidationConfig, ValidationIssueCode, ValidationStatus
from app.validation.financial_validation import to_valid_decimal, validate_numeric_values, validate_line_item_calculations, validate_invoice_calculations, validate_invoice_financials

class TestFinancialValidation(unittest.TestCase):

    def make_invoice(self):

        return InvoiceData(
            invoice_number="INV-001",
            supplier_name="Example Supplier",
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

    def test_valid_invoice(self):

        issues = validate_invoice_financials(
            self.make_invoice()
        )

        self.assertEqual(issues, [])

    def test_valid_decimal_conversion(self):

        self.assertEqual(
            to_valid_decimal("100.50"),
            Decimal("100.50")
        )

    def test_invalid_numeric_values(self):

        for value in [
            "invalid", "NaN", "Infinity", True
        ]:

            with self.subTest(value=value):

                self.assertIsNone(
                    to_valid_decimal(value)
                )

    def test_zero_numeric_value(self):

        self.assertEqual(
            to_valid_decimal(0),
            Decimal("0")
        )

    def test_negative_invoice_value(self):

        invoice = self.make_invoice()
        invoice.tax = Decimal("-10.00")

        issues = validate_numeric_values(invoice)

        self.assertEqual(len(issues), 1)

        self.assertEqual(
            issues[0].code,
            ValidationIssueCode.NEGATIVE_VALUE
        )

    def test_negative_line_item_quantity(self):

        invoice = self.make_invoice()
        invoice.line_items[0].quantity = Decimal("-2")

        issues = validate_numeric_values(invoice)

        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].line_item_index, 0)

    def test_line_item_mismatch(self):

        invoice = self.make_invoice()
        invoice.line_items[0].amount = Decimal("210.00")

        issues = validate_line_item_calculations(
            invoice,
            ValidationConfig()
        )

        self.assertEqual(len(issues), 1)

        self.assertEqual(
            issues[0].code,
            ValidationIssueCode.LINE_ITEM_MISMATCH
        )

        self.assertEqual(
            issues[0].difference,
            Decimal("10.00")
        )

    def test_subtotal_mismatch(self):

        invoice = self.make_invoice()
        invoice.subtotal = Decimal("360.00")
        invoice.total = Decimal("447.50")

        issues = validate_invoice_calculations(
            invoice,
            ValidationConfig()
        )

        self.assertEqual(len(issues), 1)

        self.assertEqual(
            issues[0].code,
            ValidationIssueCode.SUBTOTAL_MISMATCH
        )

    def test_total_mismatch(self):

        invoice = self.make_invoice()
        invoice.total = Decimal("450.00")

        issues = validate_invoice_financials(invoice)

        self.assertEqual(len(issues), 1)

        self.assertEqual(
            issues[0].code,
            ValidationIssueCode.TOTAL_MISMATCH
        )

        self.assertEqual(
            issues[0].difference,
            Decimal("12.50")
        )

    def test_difference_within_tolerance(self):

        invoice = self.make_invoice()
        invoice.total = Decimal("437.51")

        self.assertEqual(
            validate_invoice_financials(invoice),
            []
        )

    def test_difference_exceeds_tolerance(self):

        invoice = self.make_invoice()
        invoice.total = Decimal("437.52")

        issues = validate_invoice_financials(invoice)

        self.assertEqual(len(issues), 1)

    def test_custom_tolerance(self):

        invoice = self.make_invoice()
        invoice.total = Decimal("437.54")

        config = ValidationConfig(
            monetary_tolerance=Decimal("0.05")
        )

        self.assertEqual(
            validate_invoice_financials(invoice, config),
            []
        )

    def test_missing_quantity(self):

        invoice = self.make_invoice()
        invoice.line_items[0].quantity = None

        issues = validate_line_item_calculations(
            invoice,
            ValidationConfig()
        )

        self.assertEqual(len(issues), 1)

        self.assertEqual(
            issues[0].code,
            ValidationIssueCode.CALCULATION_UNVERIFIABLE
        )

    def test_missing_line_amount(self):

        invoice = self.make_invoice()
        invoice.line_items[0].amount = None

        issues = validate_invoice_calculations(
            invoice,
            ValidationConfig()
        )

        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].field, "subtotal")

    def test_missing_tax(self):

        invoice = self.make_invoice()
        invoice.tax = None

        issues = validate_invoice_calculations(
            invoice,
            ValidationConfig()
        )

        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].field, "total")

    def test_zero_tax(self):

        invoice = self.make_invoice()
        invoice.tax = Decimal("0.00")
        invoice.total = Decimal("350.00")

        self.assertEqual(
            validate_invoice_financials(invoice),
            []
        )

    def test_empty_line_items(self):

        invoice = self.make_invoice()
        invoice.line_items = []

        issues = validate_invoice_calculations(
            invoice,
            ValidationConfig()
        )

        self.assertEqual(len(issues), 1)

        self.assertEqual(
            issues[0].code,
            ValidationIssueCode.CALCULATION_UNVERIFIABLE
        )

    def test_source_preservation(self):

        invoice = self.make_invoice()
        invoice.total = Decimal("450.00")

        invoice.sources = [
            SourceReference(page_numbers=[1])
        ]

        issues = validate_invoice_financials(invoice)

        self.assertEqual(
            issues[0].sources[0].page_numbers,
            [1]
        )

    def test_original_invoice_preserved(self):

        invoice = self.make_invoice()
        invoice.total = Decimal("450.00")

        original = invoice.model_dump()

        validate_invoice_financials(invoice)

        self.assertEqual(
            invoice.model_dump(),
            original
        )

    def test_manual_review_flag(self):

        invoice = self.make_invoice()
        invoice.total = Decimal("450.00")

        result = InvoiceValidationResult(
            invoice_index=0,
            invoice=invoice,
            issues=validate_invoice_financials(invoice)
        )

        self.assertTrue(result.requires_manual_review)

        self.assertEqual(
            result.status,
            ValidationStatus.REQUIRES_REVIEW
        )


