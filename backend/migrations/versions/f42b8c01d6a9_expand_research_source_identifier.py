"""expand research evidence source identifier for full DOI support

Revision ID: f42b8c01d6a9
Revises: e8319cb521a7
Create Date: 2026-11-23

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "f42b8c01d6a9"
down_revision: Union[str, Sequence[str], None] = "e8319cb521a7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("research_evidence") as batch_op:
        batch_op.alter_column(
            "source_identifier", existing_type=sa.String(length=160),
            type_=sa.String(length=255), existing_nullable=False,
        )


def downgrade() -> None:
    connection = op.get_bind()
    too_long = connection.execute(sa.text(
        "SELECT 1 FROM research_evidence WHERE LENGTH(source_identifier) > 160 LIMIT 1"
    )).first()
    if too_long:
        raise RuntimeError(
            "Cannot downgrade research evidence identifiers: values longer than 160 characters exist."
        )
    with op.batch_alter_table("research_evidence") as batch_op:
        batch_op.alter_column(
            "source_identifier", existing_type=sa.String(length=255),
            type_=sa.String(length=160), existing_nullable=False,
        )
