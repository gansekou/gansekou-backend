
"""Add FCM token to device sessions.

Revision ID: f1a2b3c4d5e6
Revises: d8e9f0a1b2c3
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "f1a2b3c4d5e6"

down_revision: Union[str, Sequence[str], None] = "d8e9f0a1b2c3"

branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "device_sessions",
        sa.Column(
            "fcm_token",
            sa.Text(),
            nullable=True
        )
    )

    op.add_column(
        "device_sessions",
        sa.Column(
            "fcm_token_updated_at",
            sa.DateTime(timezone=True),
            nullable=True
        )
    )


def downgrade() -> None:
    op.drop_column(
        "device_sessions",
        "fcm_token_updated_at"
    )

    op.drop_column(
        "device_sessions",
        "fcm_token"
    )
