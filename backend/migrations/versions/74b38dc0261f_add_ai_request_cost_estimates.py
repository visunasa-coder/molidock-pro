"""store optional configured AI token-cost estimates

Revision ID: 74b38dc0261f
Revises: 51c8b041df72
Create Date: 2026-11-23

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "74b38dc0261f"
down_revision: Union[str, Sequence[str], None] = "51c8b041df72"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("research_ai_requests", sa.Column("input_rate_usd_per_million", sa.Numeric(14, 6), nullable=True))
    op.add_column("research_ai_requests", sa.Column("output_rate_usd_per_million", sa.Numeric(14, 6), nullable=True))
    op.add_column("research_ai_requests", sa.Column("estimated_cost_usd", sa.Numeric(16, 8), nullable=True))


def downgrade() -> None:
    connection = op.get_bind()
    if connection.execute(sa.text(
        "SELECT 1 FROM research_ai_requests WHERE input_rate_usd_per_million IS NOT NULL "
        "OR output_rate_usd_per_million IS NOT NULL OR estimated_cost_usd IS NOT NULL LIMIT 1"
    )).first():
        raise RuntimeError("Cannot downgrade while AI request cost estimates exist; export or remove cost data first.")
    op.drop_column("research_ai_requests", "estimated_cost_usd")
    op.drop_column("research_ai_requests", "output_rate_usd_per_million")
    op.drop_column("research_ai_requests", "input_rate_usd_per_million")
