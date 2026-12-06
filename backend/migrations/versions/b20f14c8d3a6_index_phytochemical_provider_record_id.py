"""index provider record identifiers for catalog search

Revision ID: b20f14c8d3a6
Revises: a17e2b9c6d40
Create Date: 2026-11-29
"""
from typing import Sequence, Union

from alembic import op


revision: str = "b20f14c8d3a6"
down_revision: Union[str, Sequence[str], None] = "a17e2b9c6d40"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_phytochemical_records_provider_record_id",
        "phytochemical_records",
        ["provider_record_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_phytochemical_records_provider_record_id", table_name="phytochemical_records")
