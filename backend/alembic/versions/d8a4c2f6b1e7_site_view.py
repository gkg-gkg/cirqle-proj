"""site_view: one row per page load on the public site

Revision ID: d8a4c2f6b1e7
Revises: c3f7a1e9d5b2
Create Date: 2026-12-09

Fed by assets/pageview.js; shown on the admin page as "Site views".
Anonymous: no user, no IP — just the path and when.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = 'd8a4c2f6b1e7'
down_revision: Union[str, Sequence[str], None] = 'c3f7a1e9d5b2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    if 'siteview' in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        'siteview',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('path', sa.String(), nullable=False, server_default=''),
        sa.Column('created_at', sa.DateTime(), nullable=False),
    )
    op.create_index('ix_siteview_created_at', 'siteview', ['created_at'])


def downgrade() -> None:
    op.drop_index('ix_siteview_created_at', table_name='siteview')
    op.drop_table('siteview')
