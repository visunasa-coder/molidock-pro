"""add source-preserving phytochemical catalog

Revision ID: e9b4c6d2a781
Revises: d4b9a8f13c70
Create Date: 2026-11-28
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "e9b4c6d2a781"
down_revision: Union[str, Sequence[str], None] = "d4b9a8f13c70"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "phytochemical_records",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("name", sa.String(length=300), nullable=False),
        sa.Column("canonical_smiles", sa.Text(), nullable=False),
        sa.Column("inchikey", sa.String(length=32), nullable=False),
        sa.Column("molecular_formula", sa.String(length=120), nullable=False),
        sa.Column("molecular_weight", sa.Numeric(12, 5), nullable=True),
        sa.Column("provider", sa.String(length=100), nullable=False),
        sa.Column("provider_record_id", sa.String(length=200), nullable=False),
        sa.Column("provider_version", sa.String(length=120), nullable=False),
        sa.Column("license_id", sa.String(length=200), nullable=False),
        sa.Column("commercial_use", sa.Boolean(), nullable=False),
        sa.Column("redistribution_allowed", sa.Boolean(), nullable=False),
        sa.Column("attribution", sa.Text(), nullable=False),
        sa.Column("provenance_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("provider", "provider_record_id", name="uq_phyto_provider_record"),
    )
    for column in ("name", "inchikey", "molecular_formula", "provider"):
        op.create_index(f"ix_phytochemical_records_{column}", "phytochemical_records", [column])
    op.create_table(
        "phytochemical_occurrences",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("record_id", sa.String(length=36), nullable=False),
        sa.Column("botanical_name", sa.String(length=300), nullable=False),
        sa.Column("taxon_id", sa.String(length=120), nullable=False),
        sa.Column("plant_part", sa.String(length=200), nullable=False),
        sa.Column("geographic_context", sa.String(length=300), nullable=False),
        sa.Column("evidence_reference", sa.String(length=500), nullable=False),
        sa.Column("provider", sa.String(length=100), nullable=False),
        sa.Column("provider_occurrence_id", sa.String(length=200), nullable=False),
        sa.Column("provenance_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["record_id"], ["phytochemical_records.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("record_id", "provider", "provider_occurrence_id", name="uq_phyto_occurrence_source"),
    )
    for column in ("record_id", "botanical_name", "taxon_id"):
        op.create_index(f"ix_phytochemical_occurrences_{column}", "phytochemical_occurrences", [column])


def downgrade() -> None:
    op.drop_table("phytochemical_occurrences")
    op.drop_table("phytochemical_records")
