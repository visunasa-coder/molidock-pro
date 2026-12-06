"""add persistent singleton lease for heavy scientific jobs

Revision ID: dfe129a173bc
Revises: c31a6e4b8d20
Create Date: 2026-11-30
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "dfe129a173bc"
down_revision: Union[str, Sequence[str], None] = "c31a6e4b8d20"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "scientific_resource_leases",
        sa.Column("slot_name", sa.String(length=40), nullable=False),
        sa.Column("job_id", sa.String(length=36), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("slot_name"),
        sa.UniqueConstraint("job_id", name="uq_scientific_resource_leases_job_id"),
    )
    op.execute(sa.text(
        "INSERT INTO scientific_resource_leases (slot_name, job_id, updated_at) "
        "VALUES ('heavy', NULL, CURRENT_TIMESTAMP)"
    ))
    op.create_table(
        "scientific_data_policies",
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("retention_mode", sa.String(length=20), nullable=False, server_default="temporary"),
        sa.Column("cache_retention_days", sa.Integer(), nullable=False, server_default="7"),
        sa.Column("archive_quota_bytes", sa.BigInteger(), nullable=False, server_default=str(10 * 1024**3)),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("retention_mode IN ('temporary', 'cached', 'archive')", name="ck_scientific_data_policy_mode"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id"),
    )
    op.create_table(
        "scientific_data_artifacts",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("provider", sa.String(length=80), nullable=False),
        sa.Column("source_identifier", sa.String(length=120), nullable=False),
        sa.Column("source_url", sa.String(length=2048), nullable=False),
        sa.Column("relative_path", sa.String(length=512), nullable=False),
        sa.Column("file_name", sa.String(length=255), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("retention_mode", sa.String(length=20), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("active_job_id", sa.String(length=36), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("retention_mode IN ('temporary', 'cached', 'archive')", name="ck_scientific_data_artifact_mode"),
        sa.CheckConstraint("size_bytes >= 0", name="ck_scientific_data_artifact_size"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_scientific_data_artifact_owner_created", "scientific_data_artifacts", ["user_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_scientific_data_artifact_owner_created", table_name="scientific_data_artifacts")
    op.drop_table("scientific_data_artifacts")
    op.drop_table("scientific_data_policies")
    op.drop_table("scientific_resource_leases")
