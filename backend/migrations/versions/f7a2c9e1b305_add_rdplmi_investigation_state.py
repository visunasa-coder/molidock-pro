"""persist RDPLMI investigation progress

Revision ID: f7a2c9e1b305
Revises: f1c8a0d4b392
Create Date: 2026-11-28
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "f7a2c9e1b305"
down_revision: Union[str, Sequence[str], None] = "f1c8a0d4b392"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("rdplmi_projects", sa.Column("investigation_state", sa.JSON(), nullable=False, server_default="{}"))


def downgrade() -> None:
    op.drop_column("rdplmi_projects", "investigation_state")
