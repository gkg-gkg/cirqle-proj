"""merchant.next_tier: a paid plan moving to Pay as you go at period end

Revision ID: c4e8a2f6d9b1
Revises: d2a7c4e9b613
Create Date: 2026-12-14

A brand on Starter/Growth/Scale that picks Pay as you go keeps its paid plan
until the period it has paid for ends (Stripe cancels it then). This holds
"payg" meanwhile, so the webhook knows to move them across rather than leave
them with no plan.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = 'c4e8a2f6d9b1'
down_revision: Union[str, Sequence[str], None] = 'd2a7c4e9b613'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    existing = {c['name'] for c in sa.inspect(op.get_bind()).get_columns('merchant')}
    if 'next_tier' not in existing:
        op.add_column('merchant', sa.Column('next_tier', sa.String(), nullable=False,
                                            server_default=''))


def downgrade() -> None:
    op.drop_column('merchant', 'next_tier')
