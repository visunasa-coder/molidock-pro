"""Serialize short-lived storage writes across application workers.

Revision ID: b8e4f1a2c7d9
Revises: 96c126b5ef18
Create Date: 2026-11-30
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "b8e4f1a2c7d9"
down_revision: Union[str, Sequence[str], None] = "96c126b5ef18"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "storage_admission_mutex",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.execute(sa.text("INSERT INTO storage_admission_mutex (id, updated_at) VALUES (1, CURRENT_TIMESTAMP)"))
    op.create_table(
        "storage_write_reservations",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("owner_id", sa.Integer(), nullable=True),
        sa.Column("retention_mode", sa.String(length=20), nullable=True),
        sa.Column("purpose", sa.String(length=80), nullable=False),
        sa.Column("reserved_bytes", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("reserved_bytes > 0", name="ck_storage_write_reservation_positive_bytes"),
        sa.CheckConstraint("retention_mode IS NULL OR retention_mode IN ('temporary', 'cached', 'archive')", name="ck_storage_write_reservation_mode"),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_storage_write_reservations_expiry", "storage_write_reservations", ["expires_at"])
    op.create_index("ix_storage_write_reservations_owner_mode", "storage_write_reservations", ["owner_id", "retention_mode", "expires_at"])


def downgrade() -> None:
    op.drop_index("ix_storage_write_reservations_owner_mode", table_name="storage_write_reservations")
    op.drop_index("ix_storage_write_reservations_expiry", table_name="storage_write_reservations")
    op.drop_table("storage_write_reservations")
    op.drop_table("storage_admission_mutex")
