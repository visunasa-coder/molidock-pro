"""add explicit phytochemical structure validation state

Revision ID: a17e2b9c6d40
Revises: f7a2c9e1b305
Create Date: 2026-11-29
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "a17e2b9c6d40"
down_revision: Union[str, Sequence[str], None] = "f7a2c9e1b305"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "phytochemical_records",
        sa.Column("structure_validation_status", sa.String(length=20), nullable=False, server_default="unverified"),
    )
    op.create_index(
        "ix_phytochemical_records_structure_validation_status",
        "phytochemical_records",
        ["structure_validation_status"],
    )


def downgrade() -> None:
    op.drop_index("ix_phytochemical_records_structure_validation_status", table_name="phytochemical_records")
    op.drop_column("phytochemical_records", "structure_validation_status")
