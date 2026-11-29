
"""Add book price in XAF to contents.

Revision ID: 9a4f2c7d1e60
Revises: ef3a9b7c2d10
"""

from alembic import op
import sqlalchemy as sa


revision = "9a4f2c7d1e60"
down_revision = "ef3a9b7c2d10"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "contents",
        sa.Column(
            "price_xaf",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
    )

    op.create_check_constraint(
        "ck_contents_price_xaf_non_negative",
        "contents",
        "price_xaf >= 0",
    )


def downgrade():
    op.drop_constraint(
        "ck_contents_price_xaf_non_negative",
        "contents",
        type_="check",
    )

    op.drop_column(
        "contents",
        "price_xaf",
    )
