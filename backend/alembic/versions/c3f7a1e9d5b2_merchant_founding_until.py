"""merchant.founding_until: founding brands get 12 months' membership free

Revision ID: c3f7a1e9d5b2
Revises: b9d2e5f7a3c1
Create Date: 2026-12-09

The first 50 brands join as founding partners with no membership fee for their
first 12 months. The admin ticks them; this is the date their free year ends.
NULL means not a founding brand, so existing merchants default to that and the
admin ticks the ones who already signed.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = 'c3f7a1e9d5b2'
down_revision: Union[str, Sequence[str], None] = 'b9d2e5f7a3c1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    existing = {c['name'] for c in sa.inspect(op.get_bind()).get_columns('merchant')}
    if 'founding_until' not in existing:
        op.add_column('merchant', sa.Column('founding_until', sa.DateTime(), nullable=True))


def downgrade() -> None:
    op.drop_column('merchant', 'founding_until')
