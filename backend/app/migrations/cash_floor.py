"""Stored copy of Cash Floor. Screens do not read this column.

The column is filled from the opening when it is empty, and emergency_floor
and floor_opening stay. resolve_cash_floor is the higher of those two, so a
higher emergency floor is not dropped when this copy still holds the opening.
Downgrade drops only cash_floor. A second upgrade does not put the default
back over a customized opening.
"""

UPGRADE_STATEMENTS = [
    """
    ALTER TABLE floor_policy
        ADD COLUMN IF NOT EXISTS cash_floor NUMERIC(14, 2)
    """,
    """
    UPDATE floor_policy
    SET cash_floor = (SELECT amount FROM floor_opening WHERE id = 1)
    WHERE cash_floor IS NULL
      AND EXISTS (SELECT 1 FROM floor_opening WHERE id = 1)
    """,
    """
    UPDATE floor_policy
    SET cash_floor = 50.00
    WHERE cash_floor IS NULL
    """,
    """
    ALTER TABLE floor_policy
        ALTER COLUMN cash_floor SET DEFAULT 50.00
    """,
    """
    ALTER TABLE floor_policy
        ALTER COLUMN cash_floor SET NOT NULL
    """,
    """
    ALTER TABLE floor_policy
        DROP CONSTRAINT IF EXISTS floor_policy_cash_floor_check
    """,
    """
    ALTER TABLE floor_policy
        ADD CONSTRAINT floor_policy_cash_floor_check CHECK (cash_floor >= 0)
    """,
    """
    ALTER TABLE floor_policy
        ADD COLUMN IF NOT EXISTS cash_floor_custom BOOLEAN NOT NULL DEFAULT false
    """,
]

DOWNGRADE_STATEMENTS = [
    "ALTER TABLE floor_policy DROP CONSTRAINT IF EXISTS floor_policy_cash_floor_check",
    "ALTER TABLE floor_policy DROP COLUMN IF EXISTS cash_floor",
]
