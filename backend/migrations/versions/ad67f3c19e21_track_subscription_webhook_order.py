"""track active Stripe subscription and webhook event time

Revision ID: ad67f3c19e21
Revises: 9b31c4f018fe
Create Date: 2026-11-21

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "ad67f3c19e21"
down_revision: Union[str, Sequence[str], None] = "9b31c4f018fe"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("users", sa.Column("stripe_subscription_id", sa.String(length=255), nullable=True))
    op.add_column("users", sa.Column("stripe_subscription_event_created", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "stripe_subscription_event_created")
    op.drop_column("users", "stripe_subscription_id")
