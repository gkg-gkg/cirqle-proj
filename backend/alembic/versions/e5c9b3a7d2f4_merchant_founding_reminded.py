"""merchant.founding_reminded: which founding-year-ending email was last sent

Revision ID: e5c9b3a7d2f4
Revises: d8a4c2f6b1e7
Create Date: 2026-12-09

Founding brands are emailed 30 days and 7 days before their free year ends,
and on the day it ends (scripts/send_founding_reminders.py, daily timer). This
holds the last stage sent so each email goes out once.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = 'e5c9b3a7d2f4'
down_revision: Union[str, Sequence[str], None] = 'd8a4c2f6b1e7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    existing = {c['name'] for c in sa.inspect(op.get_bind()).get_columns('merchant')}
    if 'founding_reminded' not in existing:
        op.add_column('merchant', sa.Column('founding_reminded', sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column('merchant', 'founding_reminded')
