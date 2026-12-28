"""Scope category rules to an account.

Existing rules were household-wide: category_rules had no account_id, so a
rule matched every account its user could write. Upgrade marks those rows
is_global so they keep matching. Guessing an account would drop matches on
the user's other accounts. New rules must name an account or set is_global.
Downgrade drops the scope columns and leaves the rule rows in place.

Revision ID: c4a1b2c3d4e5
Revises:
Create Date: 2026-10-27
"""

from alembic import op

from app.migrations.category_rule_scope import DOWNGRADE_STATEMENTS, UPGRADE_STATEMENTS

revision = "c4a1b2c3d4e5"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_STATEMENTS:
        op.execute(statement)
