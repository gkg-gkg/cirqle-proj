"""campaign.visit_pct: repeat visits pay a % of the receipt

Revision ID: b8e2d4f6a1c3
Revises: a3d6f1c8e902
Create Date: 2026-12-13

A repeat-visit claim used to pay a flat £ (campaign.visit_earn, now unread).
It now pays this % of the visit's receipt total, like post cashback.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = 'b8e2d4f6a1c3'
down_revision: Union[str, Sequence[str], None] = 'a3d6f1c8e902'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    existing = {c['name'] for c in sa.inspect(op.get_bind()).get_columns('campaign')}
    if 'visit_pct' not in existing:
        op.add_column('campaign', sa.Column('visit_pct', sa.Float(), nullable=False,
                                            server_default='10'))


def downgrade() -> None:
    op.drop_column('campaign', 'visit_pct')
