"""waitlistsignup: the early-access waitlist on join.html

Revision ID: b9d2e5f7a3c1
Revises: a4e8b2c60f19
Create Date: 2026-12-06

A standalone page (not linked from the site) collects first name + email.
Emails are stored lowercased with a unique index, so a repeat sign-up is a no-op.
"""
from typing import Sequence, Union

import sqlalchemy as sa
import sqlmodel
from alembic import op

revision: str = 'b9d2e5f7a3c1'
down_revision: Union[str, Sequence[str], None] = 'a4e8b2c60f19'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    if 'waitlistsignup' in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        'waitlistsignup',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('first_name', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column('email', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_waitlistsignup_email'), 'waitlistsignup', ['email'], unique=True)


def downgrade() -> None:
    op.drop_index(op.f('ix_waitlistsignup_email'), table_name='waitlistsignup')
    op.drop_table('waitlistsignup')
