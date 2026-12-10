"""merchantwaitlistsignup: the brand waitlist on join-brands.html

Revision ID: c7e4a9b2d815
Revises: e5c9b3a7d2f4
Create Date: 2026-12-10

The brand-side twin of waitlistsignup: brand name + name + email.
Emails are stored lowercased with a unique index, so a repeat sign-up is a no-op.
"""
from typing import Sequence, Union

import sqlalchemy as sa
import sqlmodel
from alembic import op

revision: str = 'c7e4a9b2d815'
down_revision: Union[str, Sequence[str], None] = 'e5c9b3a7d2f4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    if 'merchantwaitlistsignup' in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        'merchantwaitlistsignup',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('brand_name', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column('name', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column('email', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_merchantwaitlistsignup_email'), 'merchantwaitlistsignup',
                    ['email'], unique=True)


def downgrade() -> None:
    op.drop_index(op.f('ix_merchantwaitlistsignup_email'), table_name='merchantwaitlistsignup')
    op.drop_table('merchantwaitlistsignup')
