"""add owner-scoped research workspace

Revision ID: e8319cb521a7
Revises: c31a6d54be20
Create Date: 2026-11-23

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "e8319cb521a7"
down_revision: Union[str, Sequence[str], None] = "c31a6d54be20"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "research_sessions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("external_data_consent", sa.Boolean(), nullable=False),
        sa.Column("external_consent_provider", sa.String(length=80), nullable=False),
        sa.Column("external_consent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_research_sessions_user_id"), "research_sessions", ["user_id"], unique=False)
    op.create_table(
        "research_messages",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("session_id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("role", sa.String(length=20), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("provider", sa.String(length=80), nullable=False),
        sa.Column("model", sa.String(length=120), nullable=False),
        sa.Column("prompt_version", sa.String(length=40), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("evidence_ids", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["session_id"], ["research_sessions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_research_messages_session_id"), "research_messages", ["session_id"], unique=False)
    op.create_index(op.f("ix_research_messages_user_id"), "research_messages", ["user_id"], unique=False)
    op.create_table(
        "research_evidence",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("session_id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("source", sa.String(length=40), nullable=False),
        sa.Column("source_identifier", sa.String(length=160), nullable=False),
        sa.Column("title", sa.String(length=1000), nullable=False),
        sa.Column("url", sa.String(length=2048), nullable=False),
        sa.Column("year", sa.Integer(), nullable=True),
        sa.Column("snippet", sa.Text(), nullable=False),
        sa.Column("metadata_json", sa.JSON(), nullable=False),
        sa.Column("retrieved_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["session_id"], ["research_sessions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("session_id", "source", "source_identifier", name="uq_research_evidence_source"),
    )
    op.create_index(op.f("ix_research_evidence_session_id"), "research_evidence", ["session_id"], unique=False)
    op.create_index(op.f("ix_research_evidence_user_id"), "research_evidence", ["user_id"], unique=False)
    op.create_table(
        "research_searches",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("session_id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("source", sa.String(length=40), nullable=False),
        sa.Column("query", sa.String(length=300), nullable=False),
        sa.Column("result_count", sa.Integer(), nullable=False),
        sa.Column("result_identifiers", sa.JSON(), nullable=False),
        sa.Column("retrieved_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["session_id"], ["research_sessions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_research_searches_session_id"), "research_searches", ["session_id"], unique=False)
    op.create_index(op.f("ix_research_searches_user_id"), "research_searches", ["user_id"], unique=False)
    op.create_table(
        "research_usage_quotas",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column("request_count", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "period_start", name="uq_research_usage_user_period"),
    )
    op.create_index(op.f("ix_research_usage_quotas_user_id"), "research_usage_quotas", ["user_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_research_usage_quotas_user_id"), table_name="research_usage_quotas")
    op.drop_table("research_usage_quotas")
    op.drop_index(op.f("ix_research_searches_user_id"), table_name="research_searches")
    op.drop_index(op.f("ix_research_searches_session_id"), table_name="research_searches")
    op.drop_table("research_searches")
    op.drop_index(op.f("ix_research_evidence_user_id"), table_name="research_evidence")
    op.drop_index(op.f("ix_research_evidence_session_id"), table_name="research_evidence")
    op.drop_table("research_evidence")
    op.drop_index(op.f("ix_research_messages_user_id"), table_name="research_messages")
    op.drop_index(op.f("ix_research_messages_session_id"), table_name="research_messages")
    op.drop_table("research_messages")
    op.drop_index(op.f("ix_research_sessions_user_id"), table_name="research_sessions")
    op.drop_table("research_sessions")
