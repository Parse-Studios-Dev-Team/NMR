"""Owner-approved account access grants and client offboarding (T14).

Adds ``account_access_grants`` and ``accounts.offboarded_at``. Additive:
no existing row changes. Downgrade drops the table and the column.

Revision ID: d7e3f1a2b9c0
Revises: c4a1b2c3d4e5
Create Date: 2026-10-27
"""

from alembic import op

from app.migrations.client_access import DOWNGRADE_STATEMENTS, UPGRADE_STATEMENTS

revision = "d7e3f1a2b9c0"
down_revision = "c4a1b2c3d4e5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_STATEMENTS:
        op.execute(statement)
