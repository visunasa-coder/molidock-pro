"""add owner-scoped, human-reviewed experiment plans

Revision ID: 27d9c6fae1b0
Revises: d3a71e9b4c20
Create Date: 2026-11-23

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "27d9c6fae1b0"
down_revision: Union[str, Sequence[str], None] = "d3a71e9b4c20"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "research_experiment_plans",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("session_id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("source_message_id", sa.String(length=36), nullable=True),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("objective", sa.Text(), nullable=False),
        sa.Column("steps_json", sa.JSON(), nullable=False),
        sa.Column("evidence_ids", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reviewed_by_user_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('proposed', 'approved', 'declined', 'completed')",
            name="ck_research_experiment_plan_status",
        ),
        sa.ForeignKeyConstraint(["session_id"], ["research_sessions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["source_message_id"], ["research_messages.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["reviewed_by_user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_research_experiment_plans_session_id"), "research_experiment_plans", ["session_id"], unique=False)
    op.create_index(op.f("ix_research_experiment_plans_user_id"), "research_experiment_plans", ["user_id"], unique=False)
    op.create_index(op.f("ix_research_experiment_plans_source_message_id"), "research_experiment_plans", ["source_message_id"], unique=False)


def downgrade() -> None:
    connection = op.get_bind()
    if connection.execute(sa.text("SELECT 1 FROM research_experiment_plans LIMIT 1")).first():
        raise RuntimeError("Cannot downgrade while saved experiment plans exist; export or remove them first.")
    op.drop_index(op.f("ix_research_experiment_plans_source_message_id"), table_name="research_experiment_plans")
    op.drop_index(op.f("ix_research_experiment_plans_user_id"), table_name="research_experiment_plans")
    op.drop_index(op.f("ix_research_experiment_plans_session_id"), table_name="research_experiment_plans")
    op.drop_table("research_experiment_plans")
