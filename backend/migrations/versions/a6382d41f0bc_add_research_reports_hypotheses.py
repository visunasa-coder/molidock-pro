"""add versioned reports and user-reviewed hypotheses

Revision ID: a6382d41f0bc
Revises: f42b8c01d6a9
Create Date: 2026-11-23

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "a6382d41f0bc"
down_revision: Union[str, Sequence[str], None] = "f42b8c01d6a9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "research_hypotheses",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("session_id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("statement", sa.Text(), nullable=False),
        sa.Column("rationale", sa.Text(), nullable=False),
        sa.Column("evidence_ids", sa.JSON(), nullable=False),
        sa.Column("review_status", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "review_status IN ('unreviewed', 'accepted_for_followup', 'declined')",
            name="ck_research_hypothesis_status",
        ),
        sa.ForeignKeyConstraint(["session_id"], ["research_sessions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_research_hypotheses_session_id"), "research_hypotheses", ["session_id"], unique=False)
    op.create_index(op.f("ix_research_hypotheses_user_id"), "research_hypotheses", ["user_id"], unique=False)

    op.create_table(
        "research_reports",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("session_id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("report_key", sa.String(length=36), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("content_markdown", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("approved_by_user_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("status IN ('draft', 'approved', 'superseded')", name="ck_research_report_status"),
        sa.CheckConstraint("revision >= 1", name="ck_research_report_revision_positive"),
        sa.ForeignKeyConstraint(["session_id"], ["research_sessions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["approved_by_user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("session_id", "report_key", "revision", name="uq_research_report_revision"),
    )
    op.create_index(op.f("ix_research_reports_session_id"), "research_reports", ["session_id"], unique=False)
    op.create_index(op.f("ix_research_reports_user_id"), "research_reports", ["user_id"], unique=False)
    op.create_index(op.f("ix_research_reports_report_key"), "research_reports", ["report_key"], unique=False)


def downgrade() -> None:
    connection = op.get_bind()
    for table_name, record_label in (
        ("research_reports", "report revisions"),
        ("research_hypotheses", "research hypotheses"),
    ):
        if connection.execute(sa.text(f"SELECT 1 FROM {table_name} LIMIT 1")).first():
            raise RuntimeError(f"Cannot downgrade while saved {record_label} exist; export or remove them first.")
    op.drop_index(op.f("ix_research_reports_report_key"), table_name="research_reports")
    op.drop_index(op.f("ix_research_reports_user_id"), table_name="research_reports")
    op.drop_index(op.f("ix_research_reports_session_id"), table_name="research_reports")
    op.drop_table("research_reports")
    op.drop_index(op.f("ix_research_hypotheses_user_id"), table_name="research_hypotheses")
    op.drop_index(op.f("ix_research_hypotheses_session_id"), table_name="research_hypotheses")
    op.drop_table("research_hypotheses")
