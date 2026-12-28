"""Processing flag on ledger rows.

Hand-entered rows pending at the bank can be listed under Processing.
Existing rows default to false and keep their current list.

Revision ID: e5c3a9b7d1f2
Revises: d7e3f1a2b9c0
Create Date: 2026-11-09
"""

from alembic import op

from app.migrations.processing_flag import DOWNGRADE_STATEMENTS, UPGRADE_STATEMENTS

revision = "e5c3a9b7d1f2"
down_revision = "d7e3f1a2b9c0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_STATEMENTS:
        op.execute(statement)
