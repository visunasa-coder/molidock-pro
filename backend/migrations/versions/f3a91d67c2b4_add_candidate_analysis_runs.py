"""persist owner-scoped candidate assay analysis runs

Revision ID: f3a91d67c2b4
Revises: e8a42c7d91b0
Create Date: 2026-12-03
"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = "f3a91d67c2b4"
down_revision: Union[str, Sequence[str], None] = "e8a42c7d91b0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "candidate_analysis_runs",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("stage", sa.String(length=20), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("input_json", sa.JSON(), nullable=False),
        sa.Column("result_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_candidate_analysis_runs_user_id", "candidate_analysis_runs", ["user_id"])


def downgrade() -> None:
    count = op.get_bind().execute(sa.text("SELECT COUNT(*) FROM candidate_analysis_runs")).scalar_one()
    if count:
        raise RuntimeError("Cannot downgrade candidate analysis while persisted scientific runs exist.")
    op.drop_index("ix_candidate_analysis_runs_user_id", table_name="candidate_analysis_runs")
    op.drop_table("candidate_analysis_runs")
