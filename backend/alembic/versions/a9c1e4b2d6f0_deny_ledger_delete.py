"""Per-user ledger delete refusal.

Adds users.deny_ledger_delete. Existing rows default to false, so current
writers keep delete. Downgrade drops the column.

Revision ID: a9c1e4b2d6f0
Revises: e5c3a9b7d1f2
Create Date: 2026-11-25
"""

from alembic import op

from app.migrations.deny_ledger_delete import DOWNGRADE_STATEMENTS, UPGRADE_STATEMENTS

revision = "a9c1e4b2d6f0"
down_revision = "e5c3a9b7d1f2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_STATEMENTS:
        op.execute(statement)
