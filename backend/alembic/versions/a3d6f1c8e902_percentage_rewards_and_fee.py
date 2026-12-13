"""percentage rewards + Cirqle fee on rewards

Revision ID: a3d6f1c8e902
Revises: c7e4a9b2d815
Create Date: 2026-12-13

Pricing v3: cashback and referral bonuses become a % of the receipt total, and
Cirqle's 12.5% fee is charged on each reward as it's paid (app/rewards.py).

  • receipt.platform_fee / referralreward.platform_fee — the fee on that reward.
    Existing rows get 0: nothing approved before today is charged retroactively.
  • campaign / campaignsubmission.referral_pct_referrer (5) and
    referral_pct_referee (15) — the friend gets 15%, the referrer 5%.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = 'a3d6f1c8e902'
down_revision: Union[str, Sequence[str], None] = 'c7e4a9b2d815'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_COLUMNS = [
    ('receipt', 'platform_fee', '0'),
    ('referralreward', 'platform_fee', '0'),
    ('campaign', 'referral_pct_referrer', '5'),
    ('campaign', 'referral_pct_referee', '15'),
    ('campaignsubmission', 'referral_pct_referrer', '5'),
    ('campaignsubmission', 'referral_pct_referee', '15'),
]


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    for table, column, default in _COLUMNS:
        existing = {c['name'] for c in inspector.get_columns(table)}
        if column not in existing:
            op.add_column(table, sa.Column(column, sa.Float(), nullable=False,
                                           server_default=default))


def downgrade() -> None:
    for table, column, _default in reversed(_COLUMNS):
        op.drop_column(table, column)
