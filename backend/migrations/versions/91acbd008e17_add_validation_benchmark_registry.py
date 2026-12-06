"""add owner-scoped validation benchmark records

Revision ID: 91acbd008e17
Revises: 74b38dc0261f
Create Date: 2026-11-24
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "91acbd008e17"
down_revision: Union[str, Sequence[str], None] = "74b38dc0261f"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "validation_benchmark_records",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("job_id", sa.String(length=36), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("category", sa.String(length=24), nullable=False),
        sa.Column("dataset_identifier", sa.String(length=160), nullable=False),
        sa.Column("native_ligand_identifier", sa.String(length=120), nullable=False),
        sa.Column("notes", sa.Text(), nullable=False),
        sa.Column("provenance_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "category IN ('redocking', 'reproducibility', 'screening', 'other')",
            name="ck_validation_benchmark_category",
        ),
        sa.ForeignKeyConstraint(["job_id"], ["docking_jobs.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("job_id", name="uq_validation_benchmark_job"),
    )
    op.create_index("ix_validation_benchmark_records_user_id", "validation_benchmark_records", ["user_id"])
    op.create_index("ix_validation_benchmark_records_job_id", "validation_benchmark_records", ["job_id"])


def downgrade() -> None:
    connection = op.get_bind()
    if connection.execute(sa.text("SELECT 1 FROM validation_benchmark_records LIMIT 1")).first():
        raise RuntimeError("Cannot downgrade while benchmark provenance exists; export or remove it first.")
    op.drop_index("ix_validation_benchmark_records_job_id", table_name="validation_benchmark_records")
    op.drop_index("ix_validation_benchmark_records_user_id", table_name="validation_benchmark_records")
    op.drop_table("validation_benchmark_records")
