"""Opening balance is the opening statement, which balances already read.

Copies any account-column pair onto that statement, then drops the columns.
A statement already dated on the as-of day is kept. Downgrade restores the
columns from the opening statement and leaves the statement in place.

Revision ID: a1b9c3d7e5f2
Revises: f8c2a1d4e6b3
Create Date: 2026-12-14
"""

from alembic import op

from app.migrations.account_opening_statement import DOWNGRADE_STATEMENTS, UPGRADE_STATEMENTS

revision = "a1b9c3d7e5f2"
down_revision = "f8c2a1d4e6b3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_STATEMENTS:
        op.execute(statement)
