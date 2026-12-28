"""Match or skip one scheduled occurrence without deleting the row.

Revision ID: b6d4e2a1c8f3
Revises: a9c1e4b2d6f0
Create Date: 2026-11-29
"""

from alembic import op

from app.migrations.occurrence_reconcile import DOWNGRADE_STATEMENTS, UPGRADE_STATEMENTS

revision = "b6d4e2a1c8f3"
down_revision = "a9c1e4b2d6f0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_STATEMENTS:
        op.execute(statement)
