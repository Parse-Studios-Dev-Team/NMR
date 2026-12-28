"""Stored Cash Floor copy, backfilled from the floor opening when empty.

Screens compute the higher of opening and emergency. emergency_floor and
floor_opening stay. Downgrade drops only cash_floor.

Revision ID: b7d2e8a1c4f6
Revises: b6d4e2a1c8f3
Create Date: 2026-12-05
"""

from alembic import op

from app.migrations.cash_floor import DOWNGRADE_STATEMENTS, UPGRADE_STATEMENTS

revision = "b7d2e8a1c4f6"
down_revision = "b6d4e2a1c8f3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_STATEMENTS:
        op.execute(statement)
