"""Add private RDPLMI discovery projects and provider run provenance.

Revision ID: d4b9a8f13c70
Revises: c924f90a7d16
Create Date: 2026-11-26
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "d4b9a8f13c70"
down_revision: Union[str, Sequence[str], None] = "c924f90a7d16"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "rdplmi_projects",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("objective", sa.Text(), nullable=False),
        sa.Column("input_type", sa.String(length=40), nullable=False),
        sa.Column("input_value", sa.String(length=4000), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("resolved_disease_identifier", sa.String(length=100), nullable=False),
        sa.Column("resolved_disease_profile", sa.JSON(), nullable=False),
        sa.Column("external_data_consent", sa.Boolean(), nullable=False),
        sa.Column("external_data_consent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("status IN ('active', 'archived')", name="ck_rdplmi_project_status"),
        sa.CheckConstraint(
            "input_type IN ('rare_disease', 'disease', 'gene_symbol', 'protein_name', 'uniprot_accession', 'pdb_id', 'compound_name', 'smiles', 'botanical_name', 'unknown')",
            name="ck_rdplmi_project_input_type",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_rdplmi_projects_user_id", "rdplmi_projects", ["user_id"])
    op.create_table(
        "rdplmi_discovery_runs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("project_id", sa.String(length=36), nullable=False),
        sa.Column("provider", sa.String(length=40), nullable=False),
        sa.Column("capability", sa.String(length=60), nullable=False),
        sa.Column("query", sa.String(length=300), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("result_count", sa.Integer(), nullable=False),
        sa.Column("results", sa.JSON(), nullable=False),
        sa.Column("provenance", sa.JSON(), nullable=False),
        sa.Column("retrieved_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("status IN ('completed', 'empty', 'failed')", name="ck_rdplmi_discovery_run_status"),
        sa.CheckConstraint("result_count >= 0", name="ck_rdplmi_discovery_result_count"),
        sa.ForeignKeyConstraint(["project_id"], ["rdplmi_projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_rdplmi_discovery_runs_project_id", "rdplmi_discovery_runs", ["project_id"])
    op.create_table(
        "rdplmi_project_evidence",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("project_id", sa.String(length=36), nullable=False),
        sa.Column("record_id", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["rdplmi_projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["record_id"], ["rdplmi_records.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id", "record_id", name="uq_rdplmi_project_evidence"),
    )
    op.create_index("ix_rdplmi_project_evidence_project_id", "rdplmi_project_evidence", ["project_id"])
    op.create_index("ix_rdplmi_project_evidence_record_id", "rdplmi_project_evidence", ["record_id"])


def downgrade() -> None:
    op.drop_index("ix_rdplmi_project_evidence_record_id", table_name="rdplmi_project_evidence")
    op.drop_index("ix_rdplmi_project_evidence_project_id", table_name="rdplmi_project_evidence")
    op.drop_table("rdplmi_project_evidence")
    op.drop_index("ix_rdplmi_discovery_runs_project_id", table_name="rdplmi_discovery_runs")
    op.drop_table("rdplmi_discovery_runs")
    op.drop_index("ix_rdplmi_projects_user_id", table_name="rdplmi_projects")
    op.drop_table("rdplmi_projects")
