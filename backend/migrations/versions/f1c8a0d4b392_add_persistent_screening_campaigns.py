"""add durable owner-scoped screening campaigns

Revision ID: f1c8a0d4b392
Revises: e9b4c6d2a781
Create Date: 2026-11-28
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "f1c8a0d4b392"
down_revision: Union[str, Sequence[str], None] = "e9b4c6d2a781"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "screening_campaigns",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("source_job_id", sa.String(length=36), nullable=False),
        sa.Column("target_review_json", sa.JSON(), nullable=False),
        sa.Column("compound_ids_json", sa.JSON(), nullable=False),
        sa.Column("parameters_json", sa.JSON(), nullable=False),
        sa.Column("resource_estimate_json", sa.JSON(), nullable=False),
        sa.Column("resource_approval_json", sa.JSON(), nullable=False),
        sa.Column("execution_cursor", sa.Integer(), nullable=False),
        sa.Column("worker_id", sa.String(length=80), nullable=False),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancellation_requested", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("status IN ('awaiting_approval', 'queued', 'running', 'paused', 'completed', 'completed_with_failures', 'failed', 'canceled')", name="ck_screening_campaign_status"),
        sa.CheckConstraint("execution_cursor >= 0", name="ck_screening_campaign_cursor"),
        sa.ForeignKeyConstraint(["source_job_id"], ["docking_jobs.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in ("user_id", "status", "source_job_id", "lease_expires_at"):
        op.create_index(f"ix_screening_campaigns_{column}", "screening_campaigns", [column])

    op.create_table(
        "screening_campaign_items",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("campaign_id", sa.String(length=36), nullable=False),
        sa.Column("compound_id", sa.String(length=36), nullable=False),
        sa.Column("job_id", sa.String(length=36), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=False),
        sa.Column("result_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("status IN ('queued', 'running', 'completed', 'failed', 'canceled')", name="ck_screening_campaign_item_status"),
        sa.CheckConstraint("attempt >= 0", name="ck_screening_campaign_item_attempt"),
        sa.ForeignKeyConstraint(["campaign_id"], ["screening_campaigns.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["compound_id"], ["compound_records.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["job_id"], ["docking_jobs.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("campaign_id", "compound_id", name="uq_screening_campaign_compound"),
        sa.UniqueConstraint("job_id"),
    )
    for column in ("campaign_id", "compound_id", "status"):
        op.create_index(f"ix_screening_campaign_items_{column}", "screening_campaign_items", [column])


def downgrade() -> None:
    op.drop_table("screening_campaign_items")
    op.drop_table("screening_campaigns")
