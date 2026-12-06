"""store source-reported phytochemical activity evidence

Revision ID: c31a6e4b8d20
Revises: b20f14c8d3a6
Create Date: 2026-11-29
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "c31a6e4b8d20"
down_revision: Union[str, Sequence[str], None] = "b20f14c8d3a6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "phytochemical_activities",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("record_id", sa.String(length=36), nullable=False),
        sa.Column("provider", sa.String(length=100), nullable=False),
        sa.Column("provider_activity_id", sa.String(length=200), nullable=False),
        sa.Column("activity_name", sa.String(length=300), nullable=False),
        sa.Column("dosage_or_observation", sa.Text(), nullable=False, server_default=""),
        sa.Column("evidence_reference", sa.Text(), nullable=False, server_default=""),
        sa.Column("evidence_status", sa.String(length=40), nullable=False, server_default="provider_reported"),
        sa.Column("provenance_json", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["record_id"], ["phytochemical_records.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("record_id", "provider", "provider_activity_id", name="uq_phyto_activity_source"),
    )
    op.create_index("ix_phytochemical_activities_record_id", "phytochemical_activities", ["record_id"])
    op.create_index("ix_phytochemical_activities_activity_name", "phytochemical_activities", ["activity_name"])


def downgrade() -> None:
    op.drop_index("ix_phytochemical_activities_activity_name", table_name="phytochemical_activities")
    op.drop_index("ix_phytochemical_activities_record_id", table_name="phytochemical_activities")
    op.drop_table("phytochemical_activities")
