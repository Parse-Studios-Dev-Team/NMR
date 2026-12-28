"""NMR-272: v1 fixture rows migrate; Plaid/checkpoints/CSV and cached balances do not."""

from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.migrate_v1 import migrate_v1


def _build_v1(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA IF EXISTS v1 CASCADE"))
        conn.execute(text("CREATE SCHEMA v1"))
        conn.execute(
            text(
                """
                CREATE TABLE v1.users (
                    id SERIAL PRIMARY KEY,
                    username TEXT UNIQUE NOT NULL
                );
                CREATE TABLE v1.accounts (
                    id SERIAL PRIMARY KEY,
                    name TEXT NOT NULL,
                    account_type TEXT NOT NULL,
                    is_active INTEGER DEFAULT 1,
                    current_balance REAL DEFAULT 0
                );
                CREATE TABLE v1.user_accounts (
                    user_id INTEGER NOT NULL,
                    account_id INTEGER NOT NULL,
                    PRIMARY KEY (user_id, account_id)
                );
                CREATE TABLE v1.categories (
                    id SERIAL PRIMARY KEY,
                    name TEXT UNIQUE NOT NULL,
                    archived INTEGER DEFAULT 0
                );
                CREATE TABLE v1.ledger (
                    id SERIAL PRIMARY KEY,
                    account_id INTEGER NOT NULL,
                    payee TEXT NOT NULL,
                    category TEXT,
                    date DATE NOT NULL,
                    posted_date DATE,
                    amount REAL NOT NULL,
                    paid INTEGER DEFAULT 0,
                    description TEXT
                );
                CREATE TABLE v1.ledger_splits (
                    id SERIAL PRIMARY KEY,
                    ledger_id INTEGER NOT NULL,
                    category TEXT NOT NULL,
                    amount REAL NOT NULL
                );
                CREATE TABLE v1.budget (
                    id SERIAL PRIMARY KEY,
                    month VARCHAR(7) NOT NULL,
                    category VARCHAR(255) NOT NULL,
                    allocation NUMERIC(15, 2) NOT NULL,
                    account_id INTEGER NOT NULL
                );
                CREATE TABLE v1.scheduled_transactions (
                    id SERIAL PRIMARY KEY,
                    account_id INTEGER,
                    payee TEXT,
                    category TEXT,
                    amount REAL,
                    frequency TEXT,
                    start_date TEXT
                );
                CREATE TABLE v1.plaid_items (id SERIAL PRIMARY KEY, item_id TEXT);
                CREATE TABLE v1.balance_checkpoints (
                    id SERIAL PRIMARY KEY,
                    account_id INTEGER,
                    balance REAL,
                    source TEXT
                );
                CREATE TABLE v1.csv_import_sessions (id SERIAL PRIMARY KEY, filename TEXT);
                """
            )
        )
        conn.execute(text("INSERT INTO v1.users (username) VALUES ('admin')"))
        conn.execute(
            text(
                """
                INSERT INTO v1.accounts (name, account_type, is_active, current_balance)
                VALUES ('Checking', 'checking', 1, 9999.00)
                """
            )
        )
        conn.execute(text("INSERT INTO v1.user_accounts (user_id, account_id) VALUES (1, 1)"))
        conn.execute(text("INSERT INTO v1.categories (name) VALUES ('Gas')"))
        conn.execute(
            text(
                """
                INSERT INTO v1.ledger (account_id, payee, category, date, posted_date, amount, paid, description)
                VALUES
                    (1, 'Wawa', 'Gas', '2026-08-10', '2026-08-11', -12.50, 1, 'fuel'),
                    (1, 'Costco', 'Groceries', '2026-08-20', NULL, -40.00, 0, NULL)
                """
            )
        )
        conn.execute(
            text("INSERT INTO v1.ledger_splits (ledger_id, category, amount) VALUES (1, 'Gas', 12.50)")
        )
        conn.execute(
            text(
                """
                INSERT INTO v1.budget (month, category, allocation, account_id)
                VALUES ('2026-08', 'Groceries', 200.00, 1)
                """
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO v1.scheduled_transactions
                    (account_id, payee, category, amount, frequency, start_date)
                VALUES
                    (1, 'Rent', 'Housing', -1800.00, 'monthly', '2026-08-01'),
                    (1, 'Transfer to Business Checking', 'Transfer', -300.00, 'monthly', '2026-09-19')
                """
            )
        )
        conn.execute(text("INSERT INTO v1.plaid_items (item_id) VALUES ('item-skip')"))
        conn.execute(
            text(
                """
                INSERT INTO v1.balance_checkpoints (account_id, balance, source)
                VALUES (1, 9999.00, 'plaid_sync')
                """
            )
        )
        conn.execute(text("INSERT INTO v1.csv_import_sessions (filename) VALUES ('old.csv')"))


def test_v1_ledger_rows_migrate_occurred_on_and_status(db: Engine) -> None:
    _build_v1(db)
    with db.connect() as source, db.connect() as dest:
        report = migrate_v1(source, dest, source_schema="v1")
        dest.commit()
    assert report["ledger"] == 2
    assert "Checking" in report["needs_statement"]

    with db.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT payee, occurred_on::text, posted_on::text, amount::text, status
                FROM ledger_entries
                ORDER BY occurred_on, id
                """
            )
        ).mappings().all()
    assert rows[0]["payee"] == "Wawa"
    assert rows[0]["occurred_on"] == "2026-08-10"
    assert rows[0]["posted_on"] == "2026-08-11"
    assert rows[0]["amount"] == "-12.50"
    assert rows[0]["status"] == "cleared"
    assert rows[1]["payee"] == "Costco"
    assert rows[1]["occurred_on"] == "2026-08-20"
    assert rows[1]["posted_on"] is None
    assert rows[1]["status"] == "planned"

    with db.connect() as conn:
        splits = conn.execute(
            text(
                """
                SELECT c.name, s.amount::text
                FROM ledger_splits s
                INNER JOIN categories c ON c.id = s.category_id
                """
            )
        ).mappings().all()
    assert {"name": "Gas", "amount": "12.50"} in splits
    assert {"name": "Groceries", "amount": "40.00"} in splits


def test_migrate_copies_row_category_when_v1_has_no_splits(db: Engine) -> None:
    _build_v1(db)
    with db.connect() as source, db.connect() as dest:
        migrate_v1(source, dest, source_schema="v1")
        dest.commit()
    with db.connect() as conn:
        costco = conn.execute(
            text(
                """
                SELECT c.name, s.amount::text
                FROM ledger_entries e
                INNER JOIN ledger_splits s ON s.entry_id = e.id
                INNER JOIN categories c ON c.id = s.category_id
                WHERE e.payee = 'Costco'
                """
            )
        ).mappings().one()
    assert costco["name"] == "Groceries"
    assert costco["amount"] == "40.00"


def test_migrate_falls_back_to_row_category_when_v1_splits_do_not_sum(db: Engine) -> None:
    _build_v1(db)
    with db.begin() as conn:
        conn.execute(
            text("INSERT INTO v1.ledger_splits (ledger_id, category, amount) VALUES (2, 'Dining', -11)")
        )
        conn.execute(text("UPDATE v1.ledger SET category = 'Groceries' WHERE id = 2"))
    with db.connect() as source, db.connect() as dest:
        migrate_v1(source, dest, source_schema="v1")
        dest.commit()
    with db.connect() as conn:
        costco = conn.execute(
            text(
                """
                SELECT c.name, s.amount::text
                FROM ledger_entries e
                INNER JOIN ledger_splits s ON s.entry_id = e.id
                INNER JOIN categories c ON c.id = s.category_id
                WHERE e.payee = 'Costco'
                """
            )
        ).mappings().all()
    assert costco == [{"name": "Groceries", "amount": "40.00"}]


def test_migrate_backfills_missing_splits_on_existing_v1_rows(db: Engine) -> None:
    _build_v1(db)
    with db.connect() as source, db.connect() as dest:
        migrate_v1(source, dest, source_schema="v1")
        dest.commit()
    with db.begin() as conn:
        conn.execute(
            text(
                """
                DELETE FROM ledger_splits
                WHERE entry_id IN (SELECT id FROM ledger_entries WHERE payee = 'Costco')
                """
            )
        )
    with db.connect() as source, db.connect() as dest:
        migrate_v1(source, dest, source_schema="v1")
        dest.commit()
    with db.connect() as conn:
        count = conn.execute(
            text(
                """
                SELECT COUNT(*)
                FROM ledger_splits s
                INNER JOIN ledger_entries e ON e.id = s.entry_id
                WHERE e.payee = 'Costco'
                """
            )
        ).scalar_one()
    assert count == 1


def test_plaid_checkpoints_csv_and_cached_balance_are_ignored(db: Engine) -> None:
    _build_v1(db)
    with db.connect() as source, db.connect() as dest:
        report = migrate_v1(source, dest, source_schema="v1")
        dest.commit()

    assert report["skipped"]["plaid"] >= 1
    assert report["skipped"]["checkpoints"] >= 1
    assert report["skipped"]["csv"] >= 1

    with db.connect() as conn:
        statements = conn.execute(text("SELECT count(*) FROM statements")).scalar_one()
        names = {
            row[0]
            for row in conn.execute(
                text(
                    """
                    SELECT table_name
                    FROM information_schema.tables
                    WHERE table_schema = 'public'
                    """
                )
            )
        }
    assert statements == 0
    assert "plaid_items" not in names
    assert "balance_checkpoints" not in names
    assert "csv_import_sessions" not in names


def test_budget_and_monthly_scheduled_migrate(db: Engine) -> None:
    _build_v1(db)
    with db.connect() as source, db.connect() as dest:
        migrate_v1(source, dest, source_schema="v1")
        dest.commit()

    with db.connect() as conn:
        envelope = conn.execute(
            text(
                """
                SELECT c.name, e.assigned::text, m.month::text
                FROM budget_envelopes e
                INNER JOIN budget_months m ON m.id = e.budget_month_id
                INNER JOIN categories c ON c.id = e.category_id
                """
            )
        ).mappings().one()
        scheduled = conn.execute(
            text("SELECT payee, cadence, day_of_month, amount::text FROM scheduled")
        ).mappings().one()
        payees = conn.execute(text("SELECT payee FROM scheduled ORDER BY id")).scalars().all()
    assert envelope["name"] == "Groceries"
    assert envelope["assigned"] == "200.00"
    assert envelope["month"].startswith("2026-08")
    assert scheduled["payee"] == "Rent"
    assert scheduled["cadence"] == "monthly"
    assert scheduled["day_of_month"] == 1
    assert scheduled["amount"] == "-1800.00"
    assert list(payees) == ["Rent"]


def test_migrate_is_idempotent_on_v1_client_ids(db: Engine) -> None:
    _build_v1(db)
    with db.connect() as source, db.connect() as dest:
        migrate_v1(source, dest, source_schema="v1")
        dest.commit()
    with db.connect() as source, db.connect() as dest:
        migrate_v1(source, dest, source_schema="v1")
        dest.commit()
    with db.connect() as conn:
        count = conn.execute(text("SELECT count(*) FROM ledger_entries")).scalar_one()
    assert count == 2
