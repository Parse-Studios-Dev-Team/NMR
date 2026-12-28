"""Account scope for category_rules.

Existing rules were household-wide. The table had no account_id, so one user's
rule matched every account that user could write. Those rows are marked
is_global = true so they keep matching. Pointing them at one guessed account
would drop matches on that user's other accounts. A new rule names an account,
or sets is_global explicitly. account_id stays null only on those global rows.
"""

UPGRADE_STATEMENTS = [
    """
    ALTER TABLE category_rules
        ADD COLUMN IF NOT EXISTS account_id INTEGER
    """,
    """
    DO $$
    BEGIN
        IF NOT EXISTS (
            SELECT 1 FROM pg_constraint WHERE conname = 'category_rules_account_id_fkey'
        ) THEN
            ALTER TABLE category_rules
                ADD CONSTRAINT category_rules_account_id_fkey
                FOREIGN KEY (account_id) REFERENCES accounts(id) ON DELETE CASCADE;
        END IF;
    END $$
    """,
    """
    ALTER TABLE category_rules
        ADD COLUMN IF NOT EXISTS is_global BOOLEAN
    """,
    # Idempotent: account-scoped rows have a non-null account_id, so they stay put.
    # Only the pre-scope household rows (and any null-account leftovers) become global.
    """
    UPDATE category_rules
    SET is_global = true
    WHERE account_id IS NULL
      AND is_global IS DISTINCT FROM true
    """,
    """
    UPDATE category_rules
    SET is_global = false
    WHERE is_global IS NULL
      AND account_id IS NOT NULL
    """,
    """
    ALTER TABLE category_rules
        ALTER COLUMN is_global SET DEFAULT false
    """,
    """
    ALTER TABLE category_rules
        ALTER COLUMN is_global SET NOT NULL
    """,
    """
    ALTER TABLE category_rules DROP CONSTRAINT IF EXISTS category_rules_scope_chk
    """,
    """
    ALTER TABLE category_rules
        ADD CONSTRAINT category_rules_scope_chk
        CHECK (
            (is_global = true AND account_id IS NULL)
            OR (is_global = false AND account_id IS NOT NULL)
        )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_category_rules_account_id ON category_rules (account_id)
    """,
]

DOWNGRADE_STATEMENTS = [
    """
    ALTER TABLE category_rules DROP CONSTRAINT IF EXISTS category_rules_scope_chk
    """,
    """
    DROP INDEX IF EXISTS idx_category_rules_account_id
    """,
    """
    ALTER TABLE category_rules DROP CONSTRAINT IF EXISTS category_rules_account_id_fkey
    """,
    """
    ALTER TABLE category_rules DROP COLUMN IF EXISTS is_global
    """,
    """
    ALTER TABLE category_rules DROP COLUMN IF EXISTS account_id
    """,
]
