"""Persist storage reservations for admitted scientific jobs.

Revision ID: 96c126b5ef18
Revises: a6c41d982e50
Create Date: 2026-11-30
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "96c126b5ef18"
down_revision: Union[str, Sequence[str], None] = "a6c41d982e50"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "scientific_storage_reservations",
        sa.Column("job_id", sa.String(length=36), nullable=False),
        sa.Column("owner_id", sa.Integer(), nullable=False),
        sa.Column("reserved_bytes", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("reserved_bytes >= 0", name="ck_scientific_storage_reservation_bytes"),
        sa.ForeignKeyConstraint(["job_id"], ["scientific_execution_jobs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("job_id"),
    )
    op.create_index("ix_scientific_storage_reservations_owner", "scientific_storage_reservations", ["owner_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_scientific_storage_reservations_owner", table_name="scientific_storage_reservations")
    op.drop_table("scientific_storage_reservations")
