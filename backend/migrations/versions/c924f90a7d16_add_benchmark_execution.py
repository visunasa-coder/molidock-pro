"""add persistent benchmark run execution results

Revision ID: c924f90a7d16
Revises: b2e5f91c08a4
Create Date: 2026-11-25
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "c924f90a7d16"
down_revision: Union[str, Sequence[str], None] = "b2e5f91c08a4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "benchmark_runs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("engine", sa.String(length=40), nullable=False),
        sa.Column("engine_version", sa.String(length=80), nullable=False),
        sa.Column("parameters_json", sa.JSON(), nullable=False),
        sa.Column("manifest_json", sa.JSON(), nullable=False),
        sa.Column("aggregate_json", sa.JSON(), nullable=False),
        sa.Column("cancellation_requested", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("status IN ('queued', 'running', 'completed', 'failed', 'canceled')", name="ck_benchmark_run_status"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_benchmark_runs_user_id", "benchmark_runs", ["user_id"])
    op.create_index("ix_benchmark_runs_status", "benchmark_runs", ["status"])
    op.create_table(
        "benchmark_target_results",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("run_id", sa.String(length=36), nullable=False),
        sa.Column("target_id", sa.String(length=160), nullable=False),
        sa.Column("seed", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("receptor_path", sa.Text(), nullable=False),
        sa.Column("ligand_path", sa.Text(), nullable=False),
        sa.Column("reference_path", sa.Text(), nullable=False),
        sa.Column("input_hashes_json", sa.JSON(), nullable=False),
        sa.Column("job_id", sa.String(length=36), nullable=True),
        sa.Column("score", sa.Numeric(12, 6), nullable=True),
        sa.Column("rmsd_angstrom", sa.Numeric(12, 6), nullable=True),
        sa.Column("success_2a", sa.Boolean(), nullable=True),
        sa.Column("runtime_seconds", sa.Numeric(12, 3), nullable=True),
        sa.Column("exclusion_reason", sa.Text(), nullable=False),
        sa.Column("failure_reason", sa.Text(), nullable=False),
        sa.Column("execution_key", sa.String(length=64), nullable=False),
        sa.CheckConstraint("status IN ('queued', 'running', 'completed', 'failed', 'excluded', 'canceled')", name="ck_benchmark_target_status"),
        sa.ForeignKeyConstraint(["run_id"], ["benchmark_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_id", "target_id", "seed", name="uq_benchmark_run_target_seed"),
    )
    op.create_index("ix_benchmark_target_results_run_id", "benchmark_target_results", ["run_id"])
    op.create_index("ix_benchmark_target_results_status", "benchmark_target_results", ["status"])
    op.create_index("ix_benchmark_target_results_job_id", "benchmark_target_results", ["job_id"])


def downgrade() -> None:
    op.drop_index("ix_benchmark_target_results_job_id", table_name="benchmark_target_results")
    op.drop_index("ix_benchmark_target_results_status", table_name="benchmark_target_results")
    op.drop_index("ix_benchmark_target_results_run_id", table_name="benchmark_target_results")
    op.drop_table("benchmark_target_results")
    op.drop_index("ix_benchmark_runs_status", table_name="benchmark_runs")
    op.drop_index("ix_benchmark_runs_user_id", table_name="benchmark_runs")
    op.drop_table("benchmark_runs")
