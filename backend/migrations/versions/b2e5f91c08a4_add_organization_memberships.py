"""add organization membership and audit foundation

Revision ID: b2e5f91c08a4
Revises: 91acbd008e17
Create Date: 2026-11-25
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "b2e5f91c08a4"
down_revision: Union[str, Sequence[str], None] = "91acbd008e17"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "organizations",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("created_by_user_id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_organizations_created_by_user_id", "organizations", ["created_by_user_id"])

    op.create_table(
        "organization_memberships",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("organization_id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("role IN ('owner', 'admin', 'researcher', 'viewer')", name="ck_org_membership_role"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organization_id", "user_id", name="uq_org_membership_org_user"),
    )
    op.create_index("ix_organization_memberships_organization_id", "organization_memberships", ["organization_id"])
    op.create_index("ix_organization_memberships_user_id", "organization_memberships", ["user_id"])

    op.create_table(
        "organization_audit_events",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("organization_id", sa.String(length=36), nullable=False),
        sa.Column("actor_user_id", sa.Integer(), nullable=False),
        sa.Column("target_user_id", sa.Integer(), nullable=True),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("role_before", sa.String(length=16), nullable=True),
        sa.Column("role_after", sa.String(length=16), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "action IN ('organization_created', 'member_added', 'member_role_changed', 'member_removed')",
            name="ck_org_audit_action",
        ),
        sa.CheckConstraint(
            "role_before IS NULL OR role_before IN ('owner', 'admin', 'researcher', 'viewer')",
            name="ck_org_audit_role_before",
        ),
        sa.CheckConstraint(
            "role_after IS NULL OR role_after IN ('owner', 'admin', 'researcher', 'viewer')",
            name="ck_org_audit_role_after",
        ),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["target_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_organization_audit_events_organization_id", "organization_audit_events", ["organization_id"])
    op.create_index("ix_organization_audit_events_actor_user_id", "organization_audit_events", ["actor_user_id"])
    op.create_index("ix_organization_audit_events_target_user_id", "organization_audit_events", ["target_user_id"])


def downgrade() -> None:
    op.drop_index("ix_organization_audit_events_target_user_id", table_name="organization_audit_events")
    op.drop_index("ix_organization_audit_events_actor_user_id", table_name="organization_audit_events")
    op.drop_index("ix_organization_audit_events_organization_id", table_name="organization_audit_events")
    op.drop_table("organization_audit_events")
    op.drop_index("ix_organization_memberships_user_id", table_name="organization_memberships")
    op.drop_index("ix_organization_memberships_organization_id", table_name="organization_memberships")
    op.drop_table("organization_memberships")
    op.drop_index("ix_organizations_created_by_user_id", table_name="organizations")
    op.drop_table("organizations")
