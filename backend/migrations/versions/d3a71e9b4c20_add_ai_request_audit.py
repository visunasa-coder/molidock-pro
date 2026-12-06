"""add privacy-minimized AI request lifecycle ledger

Revision ID: d3a71e9b4c20
Revises: a6382d41f0bc
Create Date: 2026-11-23

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "d3a71e9b4c20"
down_revision: Union[str, Sequence[str], None] = "a6382d41f0bc"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "research_ai_requests",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("session_id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("provider", sa.String(length=80), nullable=False),
        sa.Column("model", sa.String(length=120), nullable=False),
        sa.Column("prompt_version", sa.String(length=40), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("error_code", sa.String(length=80), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("message_id", sa.String(length=36), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('pending', 'succeeded', 'failed', 'provider_unavailable', 'consent_rejected', 'quota_rejected', 'persistence_failed')",
            name="ck_research_ai_request_status",
        ),
        sa.ForeignKeyConstraint(["session_id"], ["research_sessions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["message_id"], ["research_messages.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("message_id", name="uq_research_ai_request_message"),
    )
    op.create_index(op.f("ix_research_ai_requests_session_id"), "research_ai_requests", ["session_id"], unique=False)
    op.create_index(op.f("ix_research_ai_requests_user_id"), "research_ai_requests", ["user_id"], unique=False)


def downgrade() -> None:
    connection = op.get_bind()
    if connection.execute(sa.text("SELECT 1 FROM research_ai_requests LIMIT 1")).first():
        raise RuntimeError("Cannot downgrade while AI request audit records exist; export or remove them first.")
    op.drop_index(op.f("ix_research_ai_requests_user_id"), table_name="research_ai_requests")
    op.drop_index(op.f("ix_research_ai_requests_session_id"), table_name="research_ai_requests")
    op.drop_table("research_ai_requests")
