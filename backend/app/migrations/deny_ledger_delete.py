"""Per-user refusal of ledger deletes.

Existing users keep delete: the column is NOT NULL and defaults to false.
Upgrade is one additive statement. Downgrade drops the column and leaves
the user rows in place. A second upgrade is a no-op.
"""

UPGRADE_STATEMENTS = [
    """
    ALTER TABLE users
        ADD COLUMN IF NOT EXISTS deny_ledger_delete BOOLEAN NOT NULL DEFAULT false
    """,
]

DOWNGRADE_STATEMENTS = [
    "ALTER TABLE users DROP COLUMN IF EXISTS deny_ledger_delete",
]
