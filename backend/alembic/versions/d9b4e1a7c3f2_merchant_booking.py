"""merchantbooking: 15-minute pop-in / video call requests from book.html

Revision ID: d9b4e1a7c3f2
Revises: c4e8a2f6d9b1
Create Date: 2026-12-18

active_slot is unique and NULL once declined, so a slot can only be held by
one pending/confirmed booking at a time.
"""
from typing import Sequence, Union

import sqlalchemy as sa
import sqlmodel
from alembic import op

revision: str = 'd9b4e1a7c3f2'
down_revision: Union[str, Sequence[str], None] = 'c4e8a2f6d9b1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    if 'merchantbooking' in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        'merchantbooking',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('brand_name', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column('name', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column('email', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column('meeting_type', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column('address', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column('notes', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column('starts_at', sa.DateTime(), nullable=False),
        sa.Column('active_slot', sa.DateTime(), nullable=True),
        sa.Column('status', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column('meeting_link', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('responded_at', sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_merchantbooking_email'), 'merchantbooking', ['email'])
    op.create_index(op.f('ix_merchantbooking_starts_at'), 'merchantbooking', ['starts_at'])
    op.create_index(op.f('ix_merchantbooking_status'), 'merchantbooking', ['status'])
    op.create_index(op.f('ix_merchantbooking_active_slot'), 'merchantbooking',
                    ['active_slot'], unique=True)


def downgrade() -> None:
    for col in ('active_slot', 'status', 'starts_at', 'email'):
        op.drop_index(op.f(f'ix_merchantbooking_{col}'), table_name='merchantbooking')
    op.drop_table('merchantbooking')
