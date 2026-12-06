"""Persist hit, lead, and optimization candidate review lineage.

Revision ID: c2d5a9f1e701
Revises: b8e4f1a2c7d9
Create Date: 2026-12-02
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "c2d5a9f1e701"
down_revision: Union[str, Sequence[str], None] = "b8e4f1a2c7d9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "discovery_candidate_reviews",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("stage", sa.String(length=20), nullable=False),
        sa.Column("compound_id", sa.String(length=36), nullable=False),
        sa.Column("campaign_id", sa.String(length=36), nullable=True),
        sa.Column("campaign_item_id", sa.String(length=36), nullable=True),
        sa.Column("rdplmi_project_id", sa.String(length=36), nullable=True),
        sa.Column("rdplmi_candidate_id", sa.String(length=240), nullable=True),
        sa.Column("parent_candidate_id", sa.String(length=36), nullable=True),
        sa.Column("decision", sa.String(length=20), nullable=False),
        sa.Column("evidence_class", sa.String(length=40), nullable=False),
        sa.Column("evidence_reference", sa.String(length=1000), nullable=False),
        sa.Column("evidence_summary", sa.Text(), nullable=False),
        sa.Column("criteria_json", sa.JSON(), nullable=False),
        sa.Column("rationale", sa.Text(), nullable=False),
        sa.Column("provenance_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("stage IN ('hit', 'lead', 'optimization')", name="ck_discovery_candidate_stage"),
        sa.CheckConstraint("decision IN ('pending', 'accepted', 'hold', 'rejected')", name="ck_discovery_candidate_decision"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["compound_id"], ["compound_records.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["campaign_id"], ["screening_campaigns.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["campaign_item_id"], ["screening_campaign_items.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["rdplmi_project_id"], ["rdplmi_projects.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["parent_candidate_id"], ["discovery_candidate_reviews.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in ("user_id", "stage", "compound_id", "campaign_id", "campaign_item_id", "rdplmi_project_id", "parent_candidate_id", "decision"):
        op.create_index(f"ix_discovery_candidate_reviews_{column}", "discovery_candidate_reviews", [column])


def downgrade() -> None:
    for column in ("decision", "parent_candidate_id", "rdplmi_project_id", "campaign_item_id", "campaign_id", "compound_id", "stage", "user_id"):
        op.drop_index(f"ix_discovery_candidate_reviews_{column}", table_name="discovery_candidate_reviews")
    op.drop_table("discovery_candidate_reviews")
