"""add private user feedback to research assistant responses

Revision ID: 51c8b041df72
Revises: 27d9c6fae1b0
Create Date: 2026-11-23

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "51c8b041df72"
down_revision: Union[str, Sequence[str], None] = "27d9c6fae1b0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("research_messages", sa.Column("feedback_rating", sa.String(length=20), nullable=True))
    op.add_column("research_messages", sa.Column("feedback_comment", sa.Text(), nullable=True))
    op.add_column("research_messages", sa.Column("feedback_updated_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    connection = op.get_bind()
    if connection.execute(sa.text(
        "SELECT 1 FROM research_messages "
        "WHERE feedback_rating IS NOT NULL OR feedback_comment IS NOT NULL OR feedback_updated_at IS NOT NULL LIMIT 1"
    )).first():
        raise RuntimeError("Cannot downgrade while response feedback exists; export or remove it first.")
    op.drop_column("research_messages", "feedback_updated_at")
    op.drop_column("research_messages", "feedback_comment")
    op.drop_column("research_messages", "feedback_rating")
