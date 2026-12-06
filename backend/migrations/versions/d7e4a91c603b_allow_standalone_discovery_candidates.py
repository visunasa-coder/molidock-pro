"""Allow standalone candidate structures and optional compound-library links.

Revision ID: d7e4a91c603b
Revises: c2d5a9f1e701
Create Date: 2026-12-02
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "d7e4a91c603b"
down_revision: Union[str, Sequence[str], None] = "c2d5a9f1e701"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("discovery_candidate_reviews") as batch:
        batch.alter_column("compound_id", existing_type=sa.String(length=36), nullable=True)
        batch.add_column(sa.Column("structure_name", sa.String(length=200), nullable=False, server_default=""))
        batch.add_column(sa.Column("structure_input", sa.Text(), nullable=False, server_default=""))
        batch.add_column(sa.Column("structure_format", sa.String(length=20), nullable=False, server_default=""))
        batch.add_column(sa.Column("structure_validation_status", sa.String(length=60), nullable=False, server_default="not_supplied"))
        batch.alter_column("structure_name", server_default=None)
        batch.alter_column("structure_input", server_default=None)
        batch.alter_column("structure_format", server_default=None)
        batch.alter_column("structure_validation_status", server_default=None)


def downgrade() -> None:
    connection = op.get_bind()
    standalone_count = connection.execute(sa.text(
        "SELECT COUNT(*) FROM discovery_candidate_reviews WHERE compound_id IS NULL"
    )).scalar_one()
    if standalone_count:
        raise RuntimeError("Cannot downgrade while standalone candidate records exist; export or resolve them first.")
    with op.batch_alter_table("discovery_candidate_reviews") as batch:
        batch.alter_column("compound_id", existing_type=sa.String(length=36), nullable=False)
        batch.drop_column("structure_validation_status")
        batch.drop_column("structure_format")
        batch.drop_column("structure_input")
        batch.drop_column("structure_name")
