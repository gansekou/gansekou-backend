
"""Add content reference to student questions.

Revision ID: a7b8c9d0e1f2
Revises: f1a2b3c4d5e6
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "a7b8c9d0e1f2"
down_revision = "f1a2b3c4d5e6"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "student_questions",
        sa.Column(
            "content_id",
            postgresql.UUID(as_uuid=True),
            nullable=True,
        ),
    )

    op.create_index(
        "ix_student_questions_content_id",
        "student_questions",
        ["content_id"],
    )

    op.create_foreign_key(
        "fk_student_questions_content_id_contents",
        "student_questions",
        "contents",
        ["content_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade():
    op.drop_constraint(
        "fk_student_questions_content_id_contents",
        "student_questions",
        type_="foreignkey",
    )

    op.drop_index(
        "ix_student_questions_content_id",
        table_name="student_questions",
    )

    op.drop_column(
        "student_questions",
        "content_id",
    )
