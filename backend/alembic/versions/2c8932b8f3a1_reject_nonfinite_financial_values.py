"""Reject non-finite financial numbers at the database boundary.

Revision ID: 2c8932b8f3a1
Revises: 4aa7903b4cd2
"""

from alembic import op

revision = "2c8932b8f3a1"
down_revision = "4aa7903b4cd2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for table, prefix, columns in (
        ("invoices", "invoice", ("subtotal", "tax", "total")),
        ("invoice_line_items", "line_item", ("quantity", "unit_price", "amount")),
    ):
        for column in columns:
            op.create_check_constraint(
                f"ck_{prefix}_{column}_finite",
                table,
                f"{column} IS NULL OR {column} NOT IN "
                "('NaN'::numeric, 'Infinity'::numeric, '-Infinity'::numeric)",
            )


def downgrade() -> None:
    for table, prefix, columns in (
        ("invoices", "invoice", ("subtotal", "tax", "total")),
        ("invoice_line_items", "line_item", ("quantity", "unit_price", "amount")),
    ):
        for column in columns:
            op.drop_constraint(f"ck_{prefix}_{column}_finite", table, type_="check")
