"""add owner-scoped compound library

Revision ID: 9b31c4f018fe
Revises: f849d8500746
Create Date: 2026-11-21

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "9b31c4f018fe"
down_revision: Union[str, Sequence[str], None] = "f849d8500746"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "compound_records",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("input_smiles", sa.Text(), nullable=False),
        sa.Column("canonical_smiles", sa.Text(), nullable=False),
        sa.Column("source", sa.String(length=100), nullable=False),
        sa.Column("source_identifier", sa.String(length=120), nullable=False),
        sa.Column("descriptor_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "name", "canonical_smiles", name="uq_compound_user_name_structure"),
    )
    op.create_index(op.f("ix_compound_records_user_id"), "compound_records", ["user_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_compound_records_user_id"), table_name="compound_records")
    op.drop_table("compound_records")
