"""Apply the V2 schema. Running balances are not cached on accounts.

An opening balance is a statement row (import_key ``opening``), which is
what ``available()`` already reads. apply_schema does not add
``opening_balance`` or ``opening_as_of``. If those columns are still present,
they are copied onto the opening statement and dropped. Repeating apply_schema
does not alter accounts for that pair.
"""

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

from app.auth.password import UNUSABLE_PASSWORD_HASH, hash_password
from app.config import get_settings
from app.domain.budget_math import migrate_nmr421_housing_hold
from app.domain.payroll_marks import (
    category_marks_payroll_sql,
    folded_label_sql,
    salary_or_direct_deposit_sql,
    specific_payroll_category_sql,
    text_marks_non_payroll_sql,
    text_marks_payroll_sql,
    text_marks_transfer_sql,
)
from app.migrations.account_opening_statement import (
    UPGRADE_STATEMENTS as ACCOUNT_OPENING_STATEMENT_UPGRADE,
)
from app.migrations.cash_floor import UPGRADE_STATEMENTS as CASH_FLOOR_UPGRADE
from app.migrations.category_rule_scope import UPGRADE_STATEMENTS as CATEGORY_RULE_SCOPE_UPGRADE
from app.migrations.client_access import UPGRADE_STATEMENTS as CLIENT_ACCESS_UPGRADE
from app.migrations.deny_ledger_delete import UPGRADE_STATEMENTS as DENY_LEDGER_DELETE_UPGRADE
from app.migrations.occurrence_reconcile import UPGRADE_STATEMENTS as OCCURRENCE_RECONCILE_UPGRADE
from app.migrations.business_account_flag import UPGRADE_STATEMENTS as BUSINESS_ACCOUNT_FLAG_UPGRADE
from app.migrations.processing_flag import UPGRADE_STATEMENTS as PROCESSING_FLAG_UPGRADE
from app.migrations.token_revocation import UPGRADE_STATEMENTS as TOKEN_REVOCATION_UPGRADE

SCHEMA_STATEMENTS = [
    """
    CREATE TABLE IF NOT EXISTS users (
        id SERIAL PRIMARY KEY,
        username VARCHAR(50) UNIQUE NOT NULL,
        email VARCHAR(255) UNIQUE NOT NULL,
        password_hash VARCHAR(255) NOT NULL,
        role VARCHAR(20) NOT NULL DEFAULT 'viewer'
            CHECK (role IN ('super_admin', 'admin', 'owner', 'editor', 'viewer', 'arch')),
        is_active BOOLEAN NOT NULL DEFAULT true,
        is_automation BOOLEAN NOT NULL DEFAULT false,
        deny_ledger_delete BOOLEAN NOT NULL DEFAULT false,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    ALTER TABLE users ADD COLUMN IF NOT EXISTS is_automation BOOLEAN NOT NULL DEFAULT false
    """,
    *DENY_LEDGER_DELETE_UPGRADE,
    *TOKEN_REVOCATION_UPGRADE,
    """
    ALTER TABLE users DROP CONSTRAINT IF EXISTS users_role_check
    """,
    """
    ALTER TABLE users ADD CONSTRAINT users_role_check
        CHECK (role IN ('super_admin', 'admin', 'owner', 'editor', 'viewer', 'arch'))
    """,
    """
    CREATE TABLE IF NOT EXISTS accounts (
        id SERIAL PRIMARY KEY,
        name VARCHAR(255) NOT NULL,
        type VARCHAR(20) NOT NULL CHECK (type IN ('checking', 'savings', 'cash')),
        active BOOLEAN NOT NULL DEFAULT true,
        business BOOLEAN NOT NULL DEFAULT false
    )
    """,
    """
    ALTER TABLE accounts ADD COLUMN IF NOT EXISTS business BOOLEAN NOT NULL DEFAULT false
    """,
    """
    CREATE TABLE IF NOT EXISTS user_accounts (
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
        PRIMARY KEY (user_id, account_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS user_agent_credentials (
        id SERIAL PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        secret_hash VARCHAR(64) NOT NULL UNIQUE,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        revoked_at TIMESTAMPTZ
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_user_agent_credentials_user
        ON user_agent_credentials (user_id)
    """,
    """
    ALTER TABLE user_agent_credentials
        ADD COLUMN IF NOT EXISTS issued_deployment VARCHAR(16)
    """,
    """
    CREATE TABLE IF NOT EXISTS categories (
        id SERIAL PRIMARY KEY,
        name VARCHAR(255) NOT NULL,
        archived BOOLEAN NOT NULL DEFAULT false
    )
    """,
    """
    ALTER TABLE categories ADD COLUMN IF NOT EXISTS rollover BOOLEAN NOT NULL DEFAULT false
    """,
    """
    UPDATE categories SET rollover = false WHERE lower(name) = 'housing'
    """,
    # Conveniences: non-fuel buys at gas stations / c-stores (Dining = meals only).
    # Renamed from 'Convenience Store' (2026-10-21): rename that row, never duplicate it.
    """
    UPDATE categories SET name = 'Conveniences'
    WHERE name = 'Convenience Store'
      AND NOT EXISTS (SELECT 1 FROM categories WHERE name = 'Conveniences')
    """,
    """
    INSERT INTO categories (name, archived, rollover)
    SELECT 'Conveniences', false, false
    WHERE NOT EXISTS (SELECT 1 FROM categories WHERE name = 'Conveniences')
    """,
    # Per-ledger rule-layer settings (no row = defaults; see domain/ledger_config.py).
    """
    CREATE TABLE IF NOT EXISTS ledger_rule_config (
        account_id INTEGER PRIMARY KEY REFERENCES accounts(id) ON DELETE CASCADE,
        cstore_default BOOLEAN NOT NULL DEFAULT true,
        fuel_threshold NUMERIC(14, 2) NOT NULL DEFAULT 25,
        history_first BOOLEAN NOT NULL DEFAULT true,
        require_row_approval BOOLEAN NOT NULL DEFAULT true,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "ALTER TABLE ledger_rule_config ADD COLUMN IF NOT EXISTS cstore_force TEXT NOT NULL DEFAULT ''",
    # Retro reconciliation runs: the inverse of each apply, for undo.
    """
    CREATE TABLE IF NOT EXISTS retro_reconcile_runs (
        id SERIAL PRIMARY KEY,
        user_id INTEGER REFERENCES users(id),
        plan_hash VARCHAR(64) NOT NULL,
        why TEXT NOT NULL,
        selector JSONB NOT NULL,
        inverse JSONB NOT NULL,
        move_count INTEGER NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        undone_at TIMESTAMPTZ,
        undone_by INTEGER REFERENCES users(id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS category_rules (
        id SERIAL PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        match_text VARCHAR(255) NOT NULL,
        match_type VARCHAR(20) NOT NULL DEFAULT 'contains'
            CHECK (match_type IN ('contains', 'equals', 'starts_with')),
        category_id INTEGER NOT NULL REFERENCES categories(id),
        amount_min NUMERIC(14, 2),
        amount_max NUMERIC(14, 2),
        direction VARCHAR(10) NOT NULL DEFAULT 'any'
            CHECK (direction IN ('any', 'credit', 'debit')),
        priority INTEGER NOT NULL DEFAULT 0,
        enabled BOOLEAN NOT NULL DEFAULT true,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        account_id INTEGER,
        is_global BOOLEAN NOT NULL DEFAULT false,
        CONSTRAINT category_rules_account_id_fkey
            FOREIGN KEY (account_id) REFERENCES accounts(id) ON DELETE CASCADE,
        CONSTRAINT category_rules_scope_chk CHECK (
            (is_global = true AND account_id IS NULL)
            OR (is_global = false AND account_id IS NOT NULL)
        )
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_category_rules_user_id ON category_rules(user_id)
    """,
    *CATEGORY_RULE_SCOPE_UPGRADE,
    """
    CREATE TABLE IF NOT EXISTS statements (
        id SERIAL PRIMARY KEY,
        account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
        period_end DATE NOT NULL,
        ending_balance NUMERIC(14, 2) NOT NULL,
        import_key VARCHAR(255),
        UNIQUE (account_id, period_end)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS ledger_entries (
        id SERIAL PRIMARY KEY,
        account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
        amount NUMERIC(14, 2) NOT NULL,
        occurred_on DATE NOT NULL,
        posted_on DATE,
        payee VARCHAR(255),
        memo TEXT,
        status VARCHAR(20) NOT NULL CHECK (status IN ('planned', 'cleared', 'skipped')),
        source VARCHAR(20) NOT NULL CHECK (source IN ('manual', 'import')),
        fingerprint VARCHAR(255),
        statement_id INTEGER REFERENCES statements(id),
        import_key VARCHAR(255),
        client_id VARCHAR(255),
        processing_flag BOOLEAN NOT NULL DEFAULT false
    )
    """,
    *PROCESSING_FLAG_UPGRADE,
    """
    CREATE TABLE IF NOT EXISTS ledger_splits (
        id SERIAL PRIMARY KEY,
        entry_id INTEGER NOT NULL REFERENCES ledger_entries(id) ON DELETE CASCADE,
        category_id INTEGER NOT NULL REFERENCES categories(id),
        amount NUMERIC(14, 2) NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS statement_lines (
        id SERIAL PRIMARY KEY,
        statement_id INTEGER NOT NULL REFERENCES statements(id) ON DELETE CASCADE,
        posted_on DATE NOT NULL,
        amount NUMERIC(14, 2) NOT NULL,
        payee_raw VARCHAR(255) NOT NULL,
        fingerprint VARCHAR(255),
        matched_entry_id INTEGER REFERENCES ledger_entries(id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS dismissed_pairs (
        entry_id_a INTEGER NOT NULL REFERENCES ledger_entries(id) ON DELETE CASCADE,
        entry_id_b INTEGER NOT NULL REFERENCES ledger_entries(id) ON DELETE CASCADE,
        UNIQUE (entry_id_a, entry_id_b),
        CHECK (entry_id_a < entry_id_b)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS audit_log (
        id SERIAL PRIMARY KEY,
        user_id INTEGER REFERENCES users(id),
        action VARCHAR(100) NOT NULL,
        entity VARCHAR(100),
        entity_id INTEGER,
        payload JSONB,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS scheduled (
        id SERIAL PRIMARY KEY,
        account_id INTEGER REFERENCES accounts(id),
        payee VARCHAR(255),
        category_id INTEGER REFERENCES categories(id),
        amount NUMERIC(14, 2),
        cadence VARCHAR(20),
        day_of_month INTEGER,
        active BOOLEAN NOT NULL DEFAULT true
    )
    """,
    """
    ALTER TABLE scheduled ADD COLUMN IF NOT EXISTS day_of_month INTEGER
    """,
    """
    ALTER TABLE scheduled ADD COLUMN IF NOT EXISTS next_date DATE
    """,
    """
    ALTER TABLE scheduled ADD COLUMN IF NOT EXISTS archived_at TIMESTAMPTZ
    """,
    """
    ALTER TABLE scheduled ADD COLUMN IF NOT EXISTS income_type VARCHAR(20)
    """,
    """
    ALTER TABLE ledger_entries
        ADD COLUMN IF NOT EXISTS scheduled_id INTEGER REFERENCES scheduled(id) ON DELETE SET NULL
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS ledger_entries_scheduled_occurred
        ON ledger_entries (scheduled_id, occurred_on)
        WHERE scheduled_id IS NOT NULL
    """,
    """
    ALTER TABLE ledger_entries
        ADD COLUMN IF NOT EXISTS linked_entry_id INTEGER REFERENCES ledger_entries(id) ON DELETE SET NULL
    """,
    """
    ALTER TABLE ledger_entries
        ADD COLUMN IF NOT EXISTS transfer_leg_withheld BOOLEAN NOT NULL DEFAULT false
    """,
    """
    ALTER TABLE scheduled
        ADD COLUMN IF NOT EXISTS transfer_account_id INTEGER REFERENCES accounts(id)
    """,
    f"""
    UPDATE scheduled AS s
    SET income_type = CASE
        WHEN src.amount IS NULL OR src.amount <= 0 THEN NULL
        WHEN src.transfer_account_id IS NOT NULL
          OR {folded_label_sql("c.name")} = 'transfer'
          OR {text_marks_transfer_sql("src.payee")}
          OR {text_marks_transfer_sql("c.name")} THEN 'transfer'
        WHEN {specific_payroll_category_sql("c.name")}
          OR {text_marks_payroll_sql("src.payee")} THEN 'payroll'
        WHEN {text_marks_non_payroll_sql("src.payee")}
          OR {text_marks_non_payroll_sql("c.name")} THEN 'other'
        WHEN {category_marks_payroll_sql("c.name")} THEN 'payroll'
        WHEN lower(coalesce(src.payee, '')) LIKE '%bonus%' THEN 'bonus'
        ELSE 'other'
    END
    FROM scheduled AS src
    LEFT JOIN categories c ON c.id = src.category_id
    WHERE s.id = src.id
      AND s.income_type IS NULL
    """,
    """
    ALTER TABLE scheduled DROP CONSTRAINT IF EXISTS scheduled_income_type_check
    """,
    """
    ALTER TABLE scheduled
        ADD CONSTRAINT scheduled_income_type_check
        CHECK (
            income_type IS NULL
            OR income_type IN ('payroll', 'bonus', 'shared_bill', 'transfer', 'other')
        )
    """,
    """
    CREATE TABLE IF NOT EXISTS budget_months (
        id SERIAL PRIMARY KEY,
        account_id INTEGER REFERENCES accounts(id),
        month DATE NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS budget_envelopes (
        id SERIAL PRIMARY KEY,
        budget_month_id INTEGER REFERENCES budget_months(id) ON DELETE CASCADE,
        category_id INTEGER REFERENCES categories(id),
        assigned NUMERIC(14, 2) NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS budget_months_account_month
        ON budget_months (account_id, month)
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS budget_envelopes_month_category
        ON budget_envelopes (budget_month_id, category_id)
    """,
    """
    ALTER TABLE budget_envelopes ADD COLUMN IF NOT EXISTS rollover_snapshot NUMERIC(14, 2)
    """,
    """
    ALTER TABLE budget_months ADD COLUMN IF NOT EXISTS opened_at TIMESTAMPTZ
    """,
    """
    ALTER TABLE budget_months ADD COLUMN IF NOT EXISTS locked_at TIMESTAMPTZ
    """,
    """
    ALTER TABLE budget_months ADD COLUMN IF NOT EXISTS history_imported BOOLEAN NOT NULL DEFAULT false
    """,
    """
    ALTER TABLE budget_months ADD COLUMN IF NOT EXISTS released_to_leftover NUMERIC(14, 2)
    """,
    """
    ALTER TABLE budget_months ADD COLUMN IF NOT EXISTS leftover_rta_credit NUMERIC(14, 2) NOT NULL DEFAULT 0
    """,
    """
    ALTER TABLE budget_months ADD COLUMN IF NOT EXISTS nmr421_housing_hold_migrated BOOLEAN NOT NULL DEFAULT false
    """,
    """
    CREATE TABLE IF NOT EXISTS budget_envelope_imprints (
        id SERIAL PRIMARY KEY,
        budget_month_id INTEGER REFERENCES budget_months(id) ON DELETE CASCADE,
        category_id INTEGER REFERENCES categories(id),
        imprint NUMERIC(14, 2) NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS budget_envelope_imprints_month_category
        ON budget_envelope_imprints (budget_month_id, category_id)
    """,
    """
    CREATE TABLE IF NOT EXISTS budget_envelope_adjustments (
        id SERIAL PRIMARY KEY,
        budget_month_id INTEGER REFERENCES budget_months(id) ON DELETE CASCADE,
        category_id INTEGER REFERENCES categories(id),
        delta NUMERIC(14, 2) NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS budget_envelope_assignment_history (
        id SERIAL PRIMARY KEY,
        account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
        month DATE NOT NULL,
        category_id INTEGER NOT NULL REFERENCES categories(id),
        previous_assigned NUMERIC(14, 2) NOT NULL,
        new_assigned NUMERIC(14, 2) NOT NULL,
        changed_by INTEGER NOT NULL REFERENCES users(id),
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS budget_envelope_assignment_history_account_month
        ON budget_envelope_assignment_history (account_id, month, category_id, created_at)
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS statements_account_import_key
        ON statements (account_id, import_key)
        WHERE import_key IS NOT NULL
    """,
    *ACCOUNT_OPENING_STATEMENT_UPGRADE,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS ledger_entries_account_fingerprint
        ON ledger_entries (account_id, fingerprint)
        WHERE fingerprint IS NOT NULL
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS ledger_entries_account_import_client
        ON ledger_entries (account_id, import_key, client_id)
        WHERE import_key IS NOT NULL AND client_id IS NOT NULL
    """,
    """
    CREATE TABLE IF NOT EXISTS ledger_embeddings (
        entry_id INTEGER PRIMARY KEY REFERENCES ledger_entries(id) ON DELETE CASCADE,
        embedding DOUBLE PRECISION[] NOT NULL,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "ALTER TABLE ledger_embeddings ADD COLUMN IF NOT EXISTS model VARCHAR(64) NOT NULL DEFAULT 'hash-v0'",
    "CREATE INDEX IF NOT EXISTS idx_ledger_embeddings_model ON ledger_embeddings (model)",
    """
    CREATE TABLE IF NOT EXISTS debts (
        id SERIAL PRIMARY KEY,
        name VARCHAR(255) NOT NULL,
        type VARCHAR(20) NOT NULL
            CHECK (type IN ('credit_card', 'loan', 'student', 'medical', 'other')),
        current_balance NUMERIC(14, 2) NOT NULL CHECK (current_balance >= 0),
        original_balance NUMERIC(14, 2) NOT NULL CHECK (original_balance >= 0),
        apr NUMERIC(8, 4),
        minimum_payment NUMERIC(14, 2) NOT NULL CHECK (minimum_payment >= 0),
        due_day INTEGER NOT NULL CHECK (due_day BETWEEN 1 AND 31),
        funding_account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
        notes TEXT,
        status VARCHAR(20) NOT NULL DEFAULT 'active'
            CHECK (status IN ('active', 'paid_off', 'paused')),
        archived_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS user_debts (
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        debt_id INTEGER NOT NULL REFERENCES debts(id) ON DELETE CASCADE,
        PRIMARY KEY (user_id, debt_id)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_user_debts_user_id ON user_debts(user_id)
    """,
    """
    ALTER TABLE debts ADD COLUMN IF NOT EXISTS original_balance NUMERIC(14, 2)
    """,
    """
    UPDATE debts SET original_balance = current_balance WHERE original_balance IS NULL
    """,
    """
    ALTER TABLE debts ALTER COLUMN original_balance SET NOT NULL
    """,
    """
    ALTER TABLE ledger_entries
        ADD COLUMN IF NOT EXISTS debt_id INTEGER REFERENCES debts(id) ON DELETE SET NULL
    """,
    """
    ALTER TABLE ledger_entries
        ADD COLUMN IF NOT EXISTS debt_applied_amount NUMERIC(14, 2)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_ledger_entries_debt_id ON ledger_entries(debt_id)
    """,
    """
    ALTER TABLE scheduled
        ADD COLUMN IF NOT EXISTS debt_id INTEGER REFERENCES debts(id) ON DELETE SET NULL
    """,
    """
    ALTER TABLE scheduled
        ADD COLUMN IF NOT EXISTS is_estimate BOOLEAN NOT NULL DEFAULT false
    """,
    """
    ALTER TABLE scheduled
        ADD COLUMN IF NOT EXISTS bank_payee_alias VARCHAR(255)
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS scheduled_debt_id
        ON scheduled (debt_id)
        WHERE debt_id IS NOT NULL
    """,
    """
    ALTER TABLE debts ADD COLUMN IF NOT EXISTS first_due_on DATE
    """,
    """
    ALTER TABLE ledger_entries
        ADD COLUMN IF NOT EXISTS payment_idempotency_key VARCHAR(255)
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS ledger_entries_debt_payment_key
        ON ledger_entries (debt_id, payment_idempotency_key)
        WHERE debt_id IS NOT NULL AND payment_idempotency_key IS NOT NULL
    """,
    """
    CREATE OR REPLACE FUNCTION ledger_splits_match_parent()
    RETURNS trigger AS $$
    DECLARE
        target_entry INTEGER;
        parent_abs NUMERIC(14, 2);
        split_sum NUMERIC(14, 2);
    BEGIN
        IF TG_OP = 'DELETE' THEN
            target_entry := OLD.entry_id;
        ELSE
            target_entry := NEW.entry_id;
        END IF;
        IF NOT EXISTS (SELECT 1 FROM ledger_splits WHERE entry_id = target_entry) THEN
            IF TG_OP = 'DELETE' THEN
                RETURN OLD;
            END IF;
            RETURN NEW;
        END IF;
        SELECT ABS(amount) INTO parent_abs FROM ledger_entries WHERE id = target_entry;
        SELECT COALESCE(SUM(amount), 0) INTO split_sum FROM ledger_splits WHERE entry_id = target_entry;
        IF split_sum <> parent_abs THEN
            RAISE EXCEPTION 'ledger_splits for entry % must sum to abs(parent.amount)', target_entry;
        END IF;
        IF TG_OP = 'DELETE' THEN
            RETURN OLD;
        END IF;
        RETURN NEW;
    END;
    $$ LANGUAGE plpgsql
    """,
    """
    DROP TRIGGER IF EXISTS ledger_splits_match_parent_trg ON ledger_splits
    """,
    """
    CREATE CONSTRAINT TRIGGER ledger_splits_match_parent_trg
        AFTER INSERT OR UPDATE OR DELETE ON ledger_splits
        DEFERRABLE INITIALLY DEFERRED
        FOR EACH ROW
        EXECUTE FUNCTION ledger_splits_match_parent()
    """,
    """
    CREATE TABLE IF NOT EXISTS floor_policy (
        id SMALLINT PRIMARY KEY DEFAULT 1 CHECK (id = 1),
        emergency_floor NUMERIC(14, 2) NOT NULL DEFAULT 1000.00,
        checking_threshold NUMERIC(14, 2) NOT NULL DEFAULT 1500.00,
        sweep_step NUMERIC(14, 2) NOT NULL DEFAULT 500.00,
        CHECK (emergency_floor >= 0),
        CHECK (checking_threshold > 0),
        CHECK (sweep_step > 0)
    )
    """,
    """
    INSERT INTO floor_policy (id)
    VALUES (1)
    ON CONFLICT (id) DO NOTHING
    """,
    """
    CREATE TABLE IF NOT EXISTS floor_transfers (
        id SERIAL PRIMARY KEY,
        account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
        amount NUMERIC(14, 2) NOT NULL CHECK (amount >= 0),
        scheduled_on DATE NOT NULL,
        label VARCHAR(120) NOT NULL,
        payee VARCHAR(255) NOT NULL,
        bank_payee_alias VARCHAR(255),
        status VARCHAR(20) NOT NULL DEFAULT 'scheduled'
            CHECK (status IN ('scheduled', 'done')),
        matched_entry_id INTEGER REFERENCES ledger_entries(id) ON DELETE SET NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        CHECK (
            (status = 'scheduled' AND matched_entry_id IS NULL)
            OR (status = 'done' AND matched_entry_id IS NOT NULL)
        )
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS floor_transfers_account_date
        ON floor_transfers (account_id, scheduled_on)
    """,
    """
    ALTER TABLE floor_transfers DROP CONSTRAINT IF EXISTS floor_transfers_amount_check
    """,
    """
    ALTER TABLE floor_transfers
        ADD CONSTRAINT floor_transfers_amount_check CHECK (amount >= 0)
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS floor_transfers_matched_entry
        ON floor_transfers (matched_entry_id)
        WHERE matched_entry_id IS NOT NULL
    """,
    """
    CREATE TABLE IF NOT EXISTS floor_transfer_moves (
        id SERIAL PRIMARY KEY,
        floor_transfer_id INTEGER NOT NULL REFERENCES floor_transfers(id) ON DELETE CASCADE,
        old_date DATE NOT NULL,
        new_date DATE NOT NULL,
        note TEXT,
        moved_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        moved_by INTEGER REFERENCES users(id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS floor_opening (
        id SMALLINT PRIMARY KEY DEFAULT 1 CHECK (id = 1),
        effective_on DATE NOT NULL,
        amount NUMERIC(14, 2) NOT NULL CHECK (amount >= 0)
    )
    """,
    """
    INSERT INTO floor_opening (id, effective_on, amount)
    VALUES (1, DATE '2026-10-01', 50.00)
    ON CONFLICT (id) DO NOTHING
    """,
    """
    ALTER TABLE ledger_entries
        ADD COLUMN IF NOT EXISTS pending_transaction_id VARCHAR(255)
    """,
    """
    CREATE INDEX IF NOT EXISTS ledger_entries_account_pending_transaction
        ON ledger_entries (account_id, pending_transaction_id)
        WHERE pending_transaction_id IS NOT NULL
    """,
    # Accountant on file and the delivery queue. NMR inserts status 'queued'
    # and does not email. A human or ops step delivers the row.
    """
    CREATE TABLE IF NOT EXISTS accountant_contacts (
        account_id INTEGER PRIMARY KEY REFERENCES accounts(id) ON DELETE CASCADE,
        name VARCHAR(255) NOT NULL,
        email VARCHAR(255) NOT NULL,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS accountant_outbox (
        id SERIAL PRIMARY KEY,
        account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
        month VARCHAR(7) NOT NULL,
        recipient_name VARCHAR(255) NOT NULL,
        recipient_email VARCHAR(255) NOT NULL,
        status VARCHAR(20) NOT NULL DEFAULT 'queued'
            CHECK (status IN ('queued', 'sent', 'cancelled')),
        package JSONB NOT NULL,
        created_by INTEGER REFERENCES users(id),
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        sent_at TIMESTAMPTZ
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_accountant_outbox_account_month
        ON accountant_outbox (account_id, month, id)
    """,
    """
    CREATE TABLE IF NOT EXISTS statement_reconcile_runs (
        id SERIAL PRIMARY KEY,
        account_id INTEGER NOT NULL REFERENCES accounts(id),
        user_id INTEGER NOT NULL REFERENCES users(id),
        period_start DATE NOT NULL,
        period_end DATE NOT NULL,
        payload JSONB NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS statement_reconcile_runs_account_id
        ON statement_reconcile_runs (account_id, id DESC)
    """,
    """
    CREATE TABLE IF NOT EXISTS household_proposals (
        id SERIAL PRIMARY KEY,
        account_id INTEGER NOT NULL REFERENCES accounts(id),
        user_id INTEGER NOT NULL REFERENCES users(id),
        kind VARCHAR(40) NOT NULL,
        fingerprint TEXT NOT NULL,
        payload JSONB NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        applied_at TIMESTAMPTZ
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS qwen_proposals (
        id SERIAL PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        account_id INTEGER NOT NULL REFERENCES accounts(id),
        action VARCHAR(40) NOT NULL,
        payload JSONB NOT NULL,
        summary JSONB NOT NULL,
        expires_at TIMESTAMPTZ NOT NULL,
        applied_at TIMESTAMPTZ,
        cancelled_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    *OCCURRENCE_RECONCILE_UPGRADE,
    f"""
    DO $do$
    BEGIN
        IF NOT EXISTS (
            SELECT 1 FROM schema_flags
            WHERE name = 'salary_direct_deposit_payroll_backfill'
        ) THEN
            UPDATE scheduled AS s
            SET income_type = 'payroll'
            FROM scheduled AS src
            LEFT JOIN categories c ON c.id = src.category_id
            WHERE s.id = src.id
              AND s.income_type = 'other'
              AND src.amount > 0
              AND src.transfer_account_id IS NULL
              AND {folded_label_sql("c.name")} <> 'transfer'
              AND (
                    {salary_or_direct_deposit_sql("c.name")}
                 OR {salary_or_direct_deposit_sql("src.payee")}
              );
            INSERT INTO schema_flags (name)
            VALUES ('salary_direct_deposit_payroll_backfill');
        END IF;
    END
    $do$
    """,
    *CASH_FLOOR_UPGRADE,
]


def _ensure_bootstrap_admin(engine: Engine) -> None:
    settings = get_settings()
    if not settings.default_admin_password:
        return
    with engine.begin() as conn:
        existing = conn.execute(
            text("SELECT id FROM users WHERE username = :username"),
            {"username": settings.default_admin_username},
        ).fetchone()
        if existing:
            return
        conn.execute(
            text(
                """
                INSERT INTO users (username, email, password_hash, role, is_active)
                VALUES (:username, :email, :password_hash, 'super_admin', true)
                """
            ),
            {
                "username": settings.default_admin_username,
                "email": settings.default_admin_email,
                "password_hash": hash_password(settings.default_admin_password),
            },
        )


def _grant_automation_active_accounts(conn: Connection) -> None:
    conn.execute(
        text(
            """
            INSERT INTO user_accounts (user_id, account_id)
            SELECT u.id, a.id
            FROM users u
            CROSS JOIN accounts a
            WHERE u.is_automation = true
              AND a.active = true
              AND NOT EXISTS (
                SELECT 1
                FROM user_accounts ua
                WHERE ua.user_id = u.id AND ua.account_id = a.id
              )
            """
        )
    )


# --- Audit hardening (2026-10-16): provenance columns, server-only approvals,
# append-only audit_log, and grants for the least-privilege nmr_app role.
AUDIT_HARDENING_STATEMENTS = [
    """
    CREATE TABLE IF NOT EXISTS approvals (
        id SERIAL PRIMARY KEY,
        approver_user_id INTEGER NOT NULL REFERENCES users(id),
        action VARCHAR(100) NOT NULL,
        entity VARCHAR(100),
        entity_id INTEGER,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        consumed_at TIMESTAMPTZ
    )
    """,
    "ALTER TABLE audit_log ADD COLUMN IF NOT EXISTS db_role TEXT",
    "ALTER TABLE audit_log ADD COLUMN IF NOT EXISTS application_name TEXT",
    "ALTER TABLE audit_log ADD COLUMN IF NOT EXISTS client_addr INET",
    "ALTER TABLE audit_log ADD COLUMN IF NOT EXISTS approval_id INTEGER REFERENCES approvals(id)",
    """
    CREATE OR REPLACE FUNCTION audit_log_stamp() RETURNS trigger
    LANGUAGE plpgsql AS $fn$
    DECLARE
        appr approvals%ROWTYPE;
        appr_setting TEXT;
    BEGIN
        NEW.db_role := current_user;
        NEW.application_name := current_setting('application_name', true);
        NEW.client_addr := inet_client_addr();
        NEW.created_at := now();
        IF NEW.action = 'recategorize' THEN
            RAISE EXCEPTION 'audit_log: action recategorize is not allowed';
        END IF;
        IF NEW.payload IS NOT NULL AND NEW.payload ? 'approved_by' THEN
            appr_setting := current_setting('nmr.approval_id', true);
            IF appr_setting IS NULL OR appr_setting = '' THEN
                RAISE EXCEPTION 'audit_log: approved_by requires a server approval record';
            END IF;
            SELECT * INTO appr FROM approvals WHERE id = appr_setting::int;
            IF NOT FOUND OR NEW.approval_id IS DISTINCT FROM appr.id
               OR (NEW.payload->>'approved_by_user_id') IS DISTINCT FROM appr.approver_user_id::text THEN
                RAISE EXCEPTION 'audit_log: approved_by does not match approval record';
            END IF;
        ELSIF NEW.approval_id IS NOT NULL THEN
            RAISE EXCEPTION 'audit_log: approval_id without approved_by';
        END IF;
        RETURN NEW;
    END
    $fn$
    """,
    "DROP TRIGGER IF EXISTS audit_log_stamp ON audit_log",
    """
    CREATE TRIGGER audit_log_stamp BEFORE INSERT ON audit_log
    FOR EACH ROW EXECUTE FUNCTION audit_log_stamp()
    """,
    """
    CREATE OR REPLACE FUNCTION audit_log_append_only() RETURNS trigger
    LANGUAGE plpgsql AS $fn$
    BEGIN
        RAISE EXCEPTION 'audit_log is append-only';
    END
    $fn$
    """,
    "DROP TRIGGER IF EXISTS audit_log_append_only ON audit_log",
    """
    CREATE TRIGGER audit_log_append_only BEFORE UPDATE OR DELETE ON audit_log
    FOR EACH ROW EXECUTE FUNCTION audit_log_append_only()
    """,
    """
    DO $do$
    BEGIN
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nmr_app') THEN
            EXECUTE 'GRANT CONNECT ON DATABASE ' || quote_ident(current_database()) || ' TO nmr_app';
            GRANT USAGE ON SCHEMA public TO nmr_app;
            REVOKE CREATE ON SCHEMA public FROM nmr_app;
            GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO nmr_app;
            GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO nmr_app;
            REVOKE ALL ON audit_log FROM nmr_app;
            GRANT INSERT ON audit_log TO nmr_app;
            REVOKE ALL ON approvals FROM nmr_app;
            GRANT SELECT, INSERT, UPDATE ON approvals TO nmr_app;
        END IF;
    END
    $do$
    """,
]


def _grant_automation_debts(conn: Connection) -> None:
    conn.execute(
        text(
            """
            INSERT INTO user_debts (user_id, debt_id)
            SELECT u.id, d.id
            FROM users u
            CROSS JOIN debts d
            WHERE u.is_automation = true
              AND NOT EXISTS (
                SELECT 1
                FROM user_debts ud
                WHERE ud.user_id = u.id AND ud.debt_id = d.id
              )
            """
        )
    )


def _ensure_automation_user(engine: Engine) -> None:
    with engine.begin() as conn:
        existing = conn.execute(
            text("SELECT id FROM users WHERE username = 'automation' OR is_automation = true LIMIT 1")
        ).fetchone()
        if not existing:
            conn.execute(
                text(
                    """
                    INSERT INTO users (username, email, password_hash, role, is_active, is_automation)
                    VALUES ('automation', 'automation@local', :password_hash, 'viewer', true, true)
                    """
                ),
                {"password_hash": UNUSABLE_PASSWORD_HASH},
            )
        conn.execute(
            text(
                """
                UPDATE users
                SET password_hash = :password_hash
                WHERE is_automation = true
                  AND password_hash IS DISTINCT FROM :password_hash
                """
            ),
            {"password_hash": UNUSABLE_PASSWORD_HASH},
        )
        _grant_automation_active_accounts(conn)
        _grant_automation_debts(conn)


def apply_schema(engine: Engine) -> None:
    with engine.begin() as conn:
        for statement in SCHEMA_STATEMENTS:
            conn.execute(text(statement))
        # The Personal→Business transfer repair is a one-time v1 fix.
        # Calling it on every start recreates a template the owner archived.
        migrate_nmr421_housing_hold(conn)
        for statement in CLIENT_ACCESS_UPGRADE:
            conn.execute(text(statement))
        for statement in BUSINESS_ACCOUNT_FLAG_UPGRADE:
            conn.execute(text(statement))
        for statement in AUDIT_HARDENING_STATEMENTS:
            conn.execute(text(statement))
    _ensure_bootstrap_admin(engine)
    _ensure_automation_user(engine)
