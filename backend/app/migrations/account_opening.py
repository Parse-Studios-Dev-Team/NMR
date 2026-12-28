"""Alembic revision that adds the opening pair. Not part of apply_schema.

The next revision copies the pair onto an opening statement and drops these
columns. Splicing this upgrade into apply_schema would add and drop the
columns on every call. Postgres keeps dropped columns in the 1600-column
limit, so the test schema would eventually refuse another ALTER.
"""

UPGRADE_STATEMENTS = [
    """
    ALTER TABLE accounts
        ADD COLUMN IF NOT EXISTS opening_balance NUMERIC(14, 2)
    """,
    """
    ALTER TABLE accounts
        ADD COLUMN IF NOT EXISTS opening_as_of DATE
    """,
    """
    ALTER TABLE accounts
        DROP CONSTRAINT IF EXISTS accounts_opening_balance_pair
    """,
    """
    ALTER TABLE accounts
        ADD CONSTRAINT accounts_opening_balance_pair
        CHECK (
            (opening_balance IS NULL AND opening_as_of IS NULL)
            OR (opening_balance IS NOT NULL AND opening_as_of IS NOT NULL)
        )
    """,
]

DOWNGRADE_STATEMENTS = [
    "ALTER TABLE accounts DROP CONSTRAINT IF EXISTS accounts_opening_balance_pair",
    "ALTER TABLE accounts DROP COLUMN IF EXISTS opening_as_of",
    "ALTER TABLE accounts DROP COLUMN IF EXISTS opening_balance",
]
