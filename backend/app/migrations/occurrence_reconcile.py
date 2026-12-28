"""One scheduled date can be matched to a bank row, or skipped, without a delete.

``skipped`` is a ledger status so projection sums that read planned or cleared
leave the row out. ``superseded_by`` hides the absorbed bank row from the
ledger list while the row itself stays. ``scheduled_occurrence_resolutions``
remembers the planned date after a match moves ``occurred_on``, so the daily
sweep does not insert that date again.
"""

UPGRADE_STATEMENTS = [
    """
    DO $do$
    DECLARE
        cons text;
    BEGIN
        FOR cons IN
            SELECT con.conname
            FROM pg_constraint con
            INNER JOIN pg_class rel ON rel.oid = con.conrelid
            INNER JOIN pg_namespace nsp ON nsp.oid = rel.relnamespace
            WHERE nsp.nspname = 'public'
              AND rel.relname = 'ledger_entries'
              AND con.contype = 'c'
              AND pg_get_constraintdef(con.oid) ILIKE '%status%'
        LOOP
            EXECUTE format('ALTER TABLE ledger_entries DROP CONSTRAINT %I', cons);
        END LOOP;
    END
    $do$
    """,
    """
    ALTER TABLE ledger_entries
        ADD CONSTRAINT ledger_entries_status_check
        CHECK (status IN ('planned', 'cleared', 'skipped'))
    """,
    """
    ALTER TABLE ledger_entries
        ADD COLUMN IF NOT EXISTS superseded_by INTEGER REFERENCES ledger_entries(id) ON DELETE SET NULL
    """,
    """
    CREATE TABLE IF NOT EXISTS scheduled_occurrence_resolutions (
        id SERIAL PRIMARY KEY,
        scheduled_id INTEGER NOT NULL REFERENCES scheduled(id) ON DELETE CASCADE,
        occurred_on DATE NOT NULL,
        action VARCHAR(20) NOT NULL CHECK (action IN ('skipped', 'matched')),
        entry_id INTEGER REFERENCES ledger_entries(id) ON DELETE SET NULL,
        bank_entry_id INTEGER REFERENCES ledger_entries(id) ON DELETE SET NULL,
        user_id INTEGER REFERENCES users(id),
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        UNIQUE (scheduled_id, occurred_on)
    )
    """,
    """
    ALTER TABLE scheduled_occurrence_resolutions
        ADD COLUMN IF NOT EXISTS prior_state JSONB
    """,
    """
    ALTER TABLE scheduled
        ADD COLUMN IF NOT EXISTS anchor_amount NUMERIC(14, 2)
    """,
    """
    CREATE TABLE IF NOT EXISTS schema_flags (
        name TEXT PRIMARY KEY
    )
    """,
    """
    DO $do$
    BEGIN
        IF NOT EXISTS (SELECT 1 FROM schema_flags WHERE name = 'scheduled_anchor_backfill') THEN
            UPDATE scheduled SET anchor_amount = amount WHERE anchor_amount IS NULL;
            INSERT INTO schema_flags (name) VALUES ('scheduled_anchor_backfill');
        END IF;
    END
    $do$
    """,
]

DOWNGRADE_STATEMENTS = [
    """
    DO $do$
    BEGIN
        IF EXISTS (
            SELECT 1 FROM ledger_entries
            WHERE status = 'skipped' OR superseded_by IS NOT NULL
        ) OR EXISTS (
            SELECT 1 FROM scheduled_occurrence_resolutions
        ) THEN
            RAISE EXCEPTION
                'Refusing to downgrade occurrence reconcile while matched or skipped rows exist';
        END IF;
    END
    $do$
    """,
    "ALTER TABLE scheduled DROP COLUMN IF EXISTS anchor_amount",
    "DELETE FROM schema_flags WHERE name = 'scheduled_anchor_backfill'",
    "DROP TABLE IF EXISTS scheduled_occurrence_resolutions",
    "ALTER TABLE ledger_entries DROP COLUMN IF EXISTS superseded_by",
    "UPDATE ledger_entries SET status = 'planned' WHERE status = 'skipped'",
    "ALTER TABLE ledger_entries DROP CONSTRAINT IF EXISTS ledger_entries_status_check",
    """
    ALTER TABLE ledger_entries
        ADD CONSTRAINT ledger_entries_status_check
        CHECK (status IN ('planned', 'cleared'))
    """,
]
