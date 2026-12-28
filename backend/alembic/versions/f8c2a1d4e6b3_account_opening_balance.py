"""Optional account opening balance and as-of date.

Existing accounts stay NULL. Downgrade drops only these columns.

Revision ID: f8c2a1d4e6b3
Revises: b7d2e8a1c4f6
Create Date: 2026-12-14
"""

from alembic import op

from app.migrations.account_opening import DOWNGRADE_STATEMENTS, UPGRADE_STATEMENTS

revision = "f8c2a1d4e6b3"
down_revision = "b7d2e8a1c4f6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_STATEMENTS:
        op.execute(statement)
