"""add owner-scoped persisted QSAR models

Revision ID: f5b1e40386ad
Revises: dfe129a173bc
Create Date: 2026-11-30
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "f5b1e40386ad"
down_revision: Union[str, Sequence[str], None] = "dfe129a173bc"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "qsar_models",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("endpoint", sa.String(length=20), nullable=False),
        sa.Column("dataset_sha256", sa.String(length=64), nullable=False),
        sa.Column("model_json", sa.JSON(), nullable=False),
        sa.Column("metrics_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_qsar_models_owner_created", "qsar_models", ["user_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_qsar_models_owner_created", table_name="qsar_models")
    op.drop_table("qsar_models")
