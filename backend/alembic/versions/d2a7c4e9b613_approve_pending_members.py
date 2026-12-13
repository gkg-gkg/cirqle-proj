"""approve members still waiting in the old admin approval queue

Revision ID: d2a7c4e9b613
Revises: b8e2d4f6a1c3
Create Date: 2026-12-13

Sign-ups no longer need an admin's approval: confirming the email address now
activates the account. Anyone left on 'pending' under the old two-gate flow has
already passed the gate that remains, so they are approved here.
"""
from typing import Sequence, Union

from alembic import op

revision: str = 'd2a7c4e9b613'
down_revision: Union[str, Sequence[str], None] = 'b8e2d4f6a1c3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("""UPDATE "user" SET status = 'approved' WHERE status = 'pending'""")


def downgrade() -> None:
    # Which accounts were pending isn't recorded, so there is nothing to undo.
    pass
