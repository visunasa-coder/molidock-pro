"""Add owner-scoped persistent jobs for bounded scientific operations.

Revision ID: a6c41d982e50
Revises: f5b1e40386ad
Create Date: 2026-12-01
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "a6c41d982e50"
down_revision: Union[str, Sequence[str], None] = "f5b1e40386ad"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "scientific_execution_jobs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("owner_id", sa.Integer(), nullable=False),
        sa.Column("operation", sa.String(length=40), nullable=False),
        sa.Column("priority", sa.Integer(), server_default="0", nullable=False),
        sa.Column("status", sa.String(length=20), server_default="queued", nullable=False),
        sa.Column("input_json", sa.JSON(), nullable=False),
        sa.Column("result_json", sa.JSON(), nullable=True),
        sa.Column("error_message", sa.Text(), server_default="", nullable=False),
        sa.Column("cancel_requested", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("status IN ('queued', 'running', 'completed', 'failed', 'cancelled')", name="ck_scientific_execution_job_status"),
        sa.CheckConstraint("operation IN ('mm_minimize', 'qsar_fit')", name="ck_scientific_execution_job_operation"),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_scientific_execution_jobs_queue", "scientific_execution_jobs", ["status", "priority", "created_at"])
    op.create_index("ix_scientific_execution_jobs_owner", "scientific_execution_jobs", ["owner_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_scientific_execution_jobs_owner", table_name="scientific_execution_jobs")
    op.drop_index("ix_scientific_execution_jobs_queue", table_name="scientific_execution_jobs")
    op.drop_table("scientific_execution_jobs")
