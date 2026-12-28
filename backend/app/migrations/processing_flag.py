"""Processing flag for hand-entered rows that are already pending at the bank.

The column defaults to false. Rows that already exist stay unflagged, so
import-key Processing and Past due do not move. Downgrade drops the column
and leaves the rows in place.
"""

UPGRADE_STATEMENTS = [
    """
    ALTER TABLE ledger_entries
        ADD COLUMN IF NOT EXISTS processing_flag BOOLEAN NOT NULL DEFAULT false
    """,
]

DOWNGRADE_STATEMENTS = [
    "ALTER TABLE ledger_entries DROP COLUMN IF EXISTS processing_flag",
]
