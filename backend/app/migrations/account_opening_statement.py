"""Opening balance lives on one statement row, which is what balances read.

Accounts that stored the pair on ``accounts`` are copied onto a statement with
``import_key`` ``opening`` when that date is free. A statement already on that
date is left as the bank wrote it. The columns then go away, so the pair
cannot drift from the document ``available()`` uses.

The copy runs only while the columns still exist, so applying the schema again
is a no-op. Downgrade puts the pair back on the account and leaves the
statement in place.
"""

UPGRADE_STATEMENTS = [
    """
    DO $$
    BEGIN
        IF EXISTS (
            SELECT 1
            FROM information_schema.columns
            WHERE table_schema = 'public'
              AND table_name = 'accounts'
              AND column_name = 'opening_balance'
        ) THEN
            INSERT INTO statements (account_id, period_end, ending_balance, import_key)
            SELECT a.id, a.opening_as_of, a.opening_balance, 'opening'
            FROM accounts a
            WHERE a.opening_balance IS NOT NULL
              AND a.opening_as_of IS NOT NULL
              AND NOT EXISTS (
                  SELECT 1
                  FROM statements existing_opening
                  WHERE existing_opening.account_id = a.id
                    AND existing_opening.import_key = 'opening'
              )
              AND NOT EXISTS (
                  SELECT 1
                  FROM statements same_day
                  WHERE same_day.account_id = a.id
                    AND same_day.period_end = a.opening_as_of
              );
            ALTER TABLE accounts DROP CONSTRAINT IF EXISTS accounts_opening_balance_pair;
            ALTER TABLE accounts DROP COLUMN IF EXISTS opening_as_of;
            ALTER TABLE accounts DROP COLUMN IF EXISTS opening_balance;
        END IF;
    END $$
    """,
]

DOWNGRADE_STATEMENTS = [
    """
    ALTER TABLE accounts
        ADD COLUMN IF NOT EXISTS opening_balance NUMERIC(14, 2)
    """,
    """
    ALTER TABLE accounts
        ADD COLUMN IF NOT EXISTS opening_as_of DATE
    """,
    """
    UPDATE accounts AS account
    SET opening_balance = opening.ending_balance,
        opening_as_of = opening.period_end
    FROM statements AS opening
    WHERE opening.account_id = account.id
      AND opening.import_key = 'opening'
      AND account.opening_balance IS NULL
      AND account.opening_as_of IS NULL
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
