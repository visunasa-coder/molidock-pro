"""reconcile screening campaign item structure inputs

Revision ID: e8a42c7d91b0
Revises: d7e4a91c603b
Create Date: 2026-12-03
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "e8a42c7d91b0"
down_revision: Union[str, Sequence[str], None] = "d7e4a91c603b"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("screening_campaign_items") as batch:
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
        "SELECT COUNT(*) FROM screening_campaign_items WHERE compound_id IS NULL"
    )).scalar_one()
    structure_count = connection.execute(sa.text(
        "SELECT COUNT(*) FROM screening_campaign_items "
        "WHERE structure_name != '' OR structure_input != '' OR structure_format != '' "
        "OR structure_validation_status != 'not_supplied'"
    )).scalar_one()
    if standalone_count or structure_count:
        raise RuntimeError(
            "Cannot downgrade screening campaign item schema while standalone or direct-structure rows exist."
        )
    with op.batch_alter_table("screening_campaign_items") as batch:
        batch.alter_column("compound_id", existing_type=sa.String(length=36), nullable=False)
        batch.drop_column("structure_validation_status")
        batch.drop_column("structure_format")
        batch.drop_column("structure_input")
        batch.drop_column("structure_name")
