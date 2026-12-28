"""Schema contract for NMR-260. No Plaid, no cached balances."""

from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.schema import _ensure_automation_user

REQUIRED_TABLES = {
    "users",
    "accounts",
    "user_accounts",
    "categories",
    "category_rules",
    "ledger_entries",
    "ledger_splits",
    "statements",
    "statement_lines",
    "dismissed_pairs",
    "audit_log",
    "scheduled",
    "budget_months",
    "budget_envelopes",
    "budget_envelope_imprints",
    "budget_envelope_adjustments",
    "budget_envelope_assignment_history",
    "ledger_embeddings",
    "debts",
    "user_debts",
    "floor_policy",
    "floor_opening",
    "floor_transfers",
    "floor_transfer_moves",
}

FORBIDDEN_TABLES = {
    "plaid_items",
    "plaid_accounts",
    "plaid_transactions",
    "balance_checkpoints",
    "csv_import_sessions",
}


def _table_names(engine: Engine) -> set[str]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT table_name
                FROM information_schema.tables
                WHERE table_schema = 'public' AND table_type = 'BASE TABLE'
                """
            )
        ).fetchall()
    return {row[0] for row in rows}


def test_required_tables_exist(engine: Engine) -> None:
    names = _table_names(engine)
    missing = REQUIRED_TABLES - names
    assert missing == set(), f"missing tables: {sorted(missing)}"


def test_forbidden_tables_do_not_exist(engine: Engine) -> None:
    names = _table_names(engine)
    present = FORBIDDEN_TABLES & names
    assert present == set(), f"forbidden tables present: {sorted(present)}"


def test_accounts_have_no_cached_balance_columns(engine: Engine) -> None:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT column_name
                FROM information_schema.columns
                WHERE table_schema = 'public' AND table_name = 'accounts'
                """
            )
        ).fetchall()
    columns = {row[0] for row in rows}
    forbidden = {"initial_balance", "current_balance", "projected_balance"}
    assert columns.isdisjoint(forbidden)


def test_apply_schema_repeatedly_does_not_grow_account_attributes(engine: Engine) -> None:
    """Dropped columns still count toward Postgres's 1600-column limit.

    apply_schema runs once per test. Adding opening_balance and opening_as_of
    and then dropping them leaves two dead attributes every time.
    """
    from app.schema import apply_schema

    def attribute_count() -> int:
        with engine.connect() as conn:
            return int(
                conn.execute(
                    text(
                        """
                        SELECT COUNT(*)
                        FROM pg_attribute
                        WHERE attrelid = 'accounts'::regclass
                          AND attnum > 0
                        """
                    )
                ).scalar_one()
            )

    apply_schema(engine)
    after_first = attribute_count()
    for _ in range(4):
        apply_schema(engine)
    assert attribute_count() == after_first


def test_opening_is_a_statement_not_a_cached_account_column(engine: Engine) -> None:
    with engine.connect() as conn:
        columns = conn.execute(
            text(
                """
                SELECT column_name
                FROM information_schema.columns
                WHERE table_schema = 'public'
                  AND table_name = 'accounts'
                  AND column_name IN ('opening_balance', 'opening_as_of')
                """
            )
        ).scalars().all()
    assert list(columns) == []


def test_users_role_is_constrained_to_known_roles(engine: Engine) -> None:
    from sqlalchemy.exc import IntegrityError

    with engine.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT pg_get_constraintdef(oid)
                FROM pg_constraint
                WHERE conrelid = 'users'::regclass AND contype = 'c'
                """
            )
        ).fetchall()
    defs = " ".join(row[0].lower() for row in rows)
    for role in ("super_admin", "admin", "owner", "editor", "viewer", "arch"):
        assert role in defs

    with engine.begin() as conn:
        try:
            conn.execute(
                text(
                    """
                    INSERT INTO users (username, email, password_hash, role, is_active)
                    VALUES ('badrole', 'badrole@example.com', 'x', 'moderator', true)
                    """
                )
            )
        except IntegrityError:
            return
        raise AssertionError("users.role accepted a value outside the V2 set")


def test_ensure_automation_user_grants_existing_debts(db: Engine) -> None:
    with db.begin() as conn:
        admin_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        debt_id = conn.execute(
            text(
                """
                INSERT INTO debts (
                    name, type, current_balance, original_balance, minimum_payment, due_day, status
                )
                VALUES ('Orphan Card', 'credit_card', 100.00, 100.00, 10.00, 8, 'active')
                RETURNING id
                """
            )
        ).scalar_one()
        conn.execute(
            text("INSERT INTO user_debts (user_id, debt_id) VALUES (:user_id, :debt_id)"),
            {"user_id": admin_id, "debt_id": debt_id},
        )
        granted = conn.execute(
            text(
                """
                SELECT 1
                FROM user_debts ud
                INNER JOIN users u ON u.id = ud.user_id
                WHERE ud.debt_id = :debt_id AND u.is_automation = true
                """
            ),
            {"debt_id": debt_id},
        ).scalar()
        assert granted is None

    _ensure_automation_user(db)

    with db.connect() as conn:
        granted = conn.execute(
            text(
                """
                SELECT 1
                FROM user_debts ud
                INNER JOIN users u ON u.id = ud.user_id
                WHERE ud.debt_id = :debt_id AND u.is_automation = true
                """
            ),
            {"debt_id": debt_id},
        ).scalar()
    assert granted == 1


def test_ensure_automation_user_grants_existing_accounts(db: Engine) -> None:
    with db.begin() as conn:
        account_id = conn.execute(
            text(
                """
                INSERT INTO accounts (name, type, active)
                VALUES ('Orphan Checking', 'checking', true)
                RETURNING id
                """
            )
        ).scalar_one()
        granted = conn.execute(
            text(
                """
                SELECT 1
                FROM user_accounts ua
                INNER JOIN users u ON u.id = ua.user_id
                WHERE ua.account_id = :account_id AND u.is_automation = true
                """
            ),
            {"account_id": account_id},
        ).scalar()
        assert granted is None

    _ensure_automation_user(db)

    with db.connect() as conn:
        granted = conn.execute(
            text(
                """
                SELECT 1
                FROM user_accounts ua
                INNER JOIN users u ON u.id = ua.user_id
                WHERE ua.account_id = :account_id AND u.is_automation = true
                """
            ),
            {"account_id": account_id},
        ).scalar()
    assert granted == 1


def test_ledger_fingerprint_unique_when_present(engine: Engine) -> None:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT indexdef
                FROM pg_indexes
                WHERE schemaname = 'public' AND tablename = 'ledger_entries'
                """
            )
        ).fetchall()
    defs = " ".join(row[0].lower() for row in rows)
    assert "fingerprint" in defs
    assert "account_id" in defs
