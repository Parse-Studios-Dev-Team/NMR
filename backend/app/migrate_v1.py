"""One-shot v1 → v2 ledger migrate. Does not seed statements from cached balances."""

from __future__ import annotations

import argparse
import os
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection

from app.domain.ledger import _as_decimal, _get_or_create_category

IMPORT_KEY = "v1-migrate"
ALLOWED_TYPES = {"checking", "savings", "cash"}


def _q(schema: str, table: str) -> str:
    return f'"{schema}"."{table}"'


def _has_column(conn: Connection, schema: str, table: str, column: str) -> bool:
    return (
        conn.execute(
            text(
                """
                SELECT 1
                FROM information_schema.columns
                WHERE table_schema = :schema AND table_name = :table AND column_name = :column
                """
            ),
            {"schema": schema, "table": table, "column": column},
        ).scalar()
        is not None
    )


def _write_category_split(dest: Connection, entry_id: int, category: str, amount: Any) -> None:
    label = (category or "").strip()
    if not label:
        return
    dest.execute(
        text(
            """
            INSERT INTO ledger_splits (entry_id, category_id, amount)
            VALUES (:entry_id, :category_id, :amount)
            """
        ),
        {
            "entry_id": entry_id,
            "category_id": _get_or_create_category(dest, label),
            "amount": abs(_as_decimal(amount)),
        },
    )


def _ensure_v1_category_split(
    dest: Connection,
    entry_id: int,
    amount: Any,
    category: str | None,
    explicit_splits: list[Any],
) -> None:
    existing = dest.execute(
        text("SELECT 1 FROM ledger_splits WHERE entry_id = :entry_id LIMIT 1"),
        {"entry_id": entry_id},
    ).scalar()
    if existing:
        return
    parent_abs = abs(_as_decimal(amount))
    cleaned: list[tuple[str, Any]] = []
    for split in explicit_splits:
        label = str(split["category"] or "").strip()
        piece = abs(_as_decimal(split["amount"]))
        if label and piece > 0:
            cleaned.append((label, piece))
    split_sum = sum((piece for _label, piece in cleaned), start=_as_decimal("0"))
    if cleaned and split_sum == parent_abs:
        for label, piece in cleaned:
            dest.execute(
                text(
                    """
                    INSERT INTO ledger_splits (entry_id, category_id, amount)
                    VALUES (:entry_id, :category_id, :amount)
                    """
                ),
                {
                    "entry_id": entry_id,
                    "category_id": _get_or_create_category(dest, label),
                    "amount": piece,
                },
            )
        return
    if category:
        _write_category_split(dest, entry_id, str(category), amount)


def _count(source: Connection, schema: str, table: str) -> int:
    exists = source.execute(
        text(
            """
            SELECT 1
            FROM information_schema.tables
            WHERE table_schema = :schema AND table_name = :table
            """
        ),
        {"schema": schema, "table": table},
    ).scalar()
    if not exists:
        return 0
    return int(source.execute(text(f"SELECT count(*) FROM {_q(schema, table)}")).scalar_one())


def _map_users(source: Connection, dest: Connection, schema: str) -> dict[int, int]:
    mapping: dict[int, int] = {}
    rows = source.execute(text(f"SELECT id, username FROM {_q(schema, 'users')}")).mappings().all()
    for row in rows:
        dest_id = dest.execute(
            text("SELECT id FROM users WHERE username = :username"),
            {"username": row["username"]},
        ).scalar()
        if dest_id is None:
            dest_id = dest.execute(
                text(
                    """
                    INSERT INTO users (username, email, password_hash, role, is_active)
                    VALUES (:username, :email, '!', 'viewer', false)
                    RETURNING id
                    """
                ),
                {"username": row["username"], "email": f"{row['username']}@migrated.invalid"},
            ).scalar_one()
        mapping[int(row["id"])] = int(dest_id)
    return mapping


def _map_type(value: str) -> str:
    lowered = (value or "checking").strip().lower()
    return lowered if lowered in ALLOWED_TYPES else "checking"


def _upsert_account(dest: Connection, name: str, account_type: str, active: bool) -> int:
    existing = dest.execute(
        text("SELECT id FROM accounts WHERE name = :name AND type = :type ORDER BY id LIMIT 1"),
        {"name": name, "type": account_type},
    ).scalar()
    if existing:
        return int(existing)
    return int(
        dest.execute(
            text(
                """
                INSERT INTO accounts (name, type, active)
                VALUES (:name, :type, :active)
                RETURNING id
                """
            ),
            {"name": name, "type": account_type, "active": active},
        ).scalar_one()
    )


def _grant(dest: Connection, user_id: int, account_id: int) -> None:
    dest.execute(
        text(
            """
            INSERT INTO user_accounts (user_id, account_id)
            VALUES (:user_id, :account_id)
            ON CONFLICT (user_id, account_id) DO NOTHING
            """
        ),
        {"user_id": user_id, "account_id": account_id},
    )


def _parse_day(value: Any) -> int:
    if value is None:
        return 1
    if isinstance(value, date):
        return value.day
    text_value = str(value)
    try:
        return datetime.strptime(text_value[:10], "%Y-%m-%d").day
    except ValueError:
        return 1


def migrate_v1(source: Connection, dest: Connection, source_schema: str = "public") -> dict[str, Any]:
    user_map = _map_users(source, dest, source_schema)
    account_map: dict[int, int] = {}
    needs_statement: list[str] = []

    for row in source.execute(
        text(f"SELECT id, name, account_type, is_active FROM {_q(source_schema, 'accounts')}")
    ).mappings():
        dest_id = _upsert_account(
            dest,
            str(row["name"]),
            _map_type(str(row["account_type"])),
            bool(row["is_active"]),
        )
        account_map[int(row["id"])] = dest_id
        needs_statement.append(str(row["name"]))

    grants = source.execute(
        text(f"SELECT user_id, account_id FROM {_q(source_schema, 'user_accounts')}")
    ).mappings().all()
    for grant in grants:
        dest_user = user_map.get(int(grant["user_id"]))
        dest_account = account_map.get(int(grant["account_id"]))
        if dest_user and dest_account:
            _grant(dest, dest_user, dest_account)

    for row in source.execute(text(f"SELECT name FROM {_q(source_schema, 'categories')}")):
        _get_or_create_category(dest, str(row[0]))

    ledger_inserted = 0
    category_column = ", category" if _has_column(source, source_schema, "ledger", "category") else ", NULL::text AS category"
    ledgers = source.execute(
        text(
            f"""
            SELECT id, account_id, payee, date, posted_date, amount, paid, description{category_column}
            FROM {_q(source_schema, 'ledger')}
            ORDER BY id
            """
        )
    ).mappings().all()
    for row in ledgers:
        dest_account = account_map.get(int(row["account_id"]))
        if dest_account is None:
            continue
        client_id = f"v1-{row['id']}"
        existing = dest.execute(
            text(
                """
                SELECT id FROM ledger_entries
                WHERE account_id = :account_id AND import_key = :import_key AND client_id = :client_id
                """
            ),
            {"account_id": dest_account, "import_key": IMPORT_KEY, "client_id": client_id},
        ).scalar()
        splits = source.execute(
            text(
                f"""
                SELECT category, amount FROM {_q(source_schema, 'ledger_splits')}
                WHERE ledger_id = :ledger_id
                """
            ),
            {"ledger_id": row["id"]},
        ).mappings().all()
        if existing:
            _ensure_v1_category_split(dest, int(existing), row["amount"], row.get("category"), list(splits))
            continue
        status_value = "cleared" if int(row["paid"] or 0) == 1 else "planned"
        entry_id = dest.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, posted_on, payee, memo, status, source,
                    import_key, client_id
                )
                VALUES (
                    :account_id, :amount, :occurred_on, :posted_on, :payee, :memo, :status, 'import',
                    :import_key, :client_id
                )
                RETURNING id
                """
            ),
            {
                "account_id": dest_account,
                "amount": _as_decimal(row["amount"]),
                "occurred_on": row["date"],
                "posted_on": row["posted_date"],
                "payee": row["payee"],
                "memo": row["description"],
                "status": status_value,
                "import_key": IMPORT_KEY,
                "client_id": client_id,
            },
        ).scalar_one()
        _ensure_v1_category_split(dest, int(entry_id), row["amount"], row.get("category"), list(splits))
        ledger_inserted += 1

    budgets = source.execute(
        text(f"SELECT month, category, allocation, account_id FROM {_q(source_schema, 'budget')}")
    ).mappings().all()
    for row in budgets:
        dest_account = account_map.get(int(row["account_id"]))
        if dest_account is None:
            continue
        month_start = date.fromisoformat(f"{row['month']}-01")
        month_id = dest.execute(
            text(
                """
                INSERT INTO budget_months (account_id, month, opened_at, history_imported)
                VALUES (:account_id, :month, :opened_at, true)
                ON CONFLICT (account_id, month) DO UPDATE SET month = EXCLUDED.month
                RETURNING id
                """
            ),
            {
                "account_id": dest_account,
                "month": month_start,
                "opened_at": datetime.combine(month_start, datetime.min.time(), tzinfo=timezone.utc),
            },
        ).scalar_one()
        category_id = _get_or_create_category(dest, str(row["category"]).strip())
        assigned = _as_decimal(row["allocation"])
        dest.execute(
            text(
                """
                INSERT INTO budget_envelopes (budget_month_id, category_id, assigned)
                VALUES (:budget_month_id, :category_id, :assigned)
                ON CONFLICT (budget_month_id, category_id)
                DO UPDATE SET assigned = EXCLUDED.assigned
                """
            ),
            {
                "budget_month_id": month_id,
                "category_id": category_id,
                "assigned": assigned,
            },
        )
        dest.execute(
            text(
                """
                INSERT INTO budget_envelope_imprints (budget_month_id, category_id, imprint)
                VALUES (:budget_month_id, :category_id, :imprint)
                ON CONFLICT (budget_month_id, category_id) DO NOTHING
                """
            ),
            {
                "budget_month_id": month_id,
                "category_id": category_id,
                "imprint": assigned,
            },
        )

    scheduled_rows = source.execute(
        text(
            f"""
            SELECT account_id, payee, category, amount, frequency, start_date
            FROM {_q(source_schema, 'scheduled_transactions')}
            """
        )
    ).mappings().all()
    for row in scheduled_rows:
        if str(row["frequency"] or "").lower() != "monthly":
            continue
        payee = str(row["payee"] or "")
        if "transfer to business checking" in payee.casefold():
            continue
        dest_account = account_map.get(int(row["account_id"])) if row["account_id"] is not None else None
        if dest_account is None:
            continue
        day = _parse_day(row["start_date"])
        amount = _as_decimal(row["amount"]) if row["amount"] is not None else Decimal("0.00")
        exists = dest.execute(
            text(
                """
                SELECT id FROM scheduled
                WHERE account_id = :account_id AND payee = :payee
                  AND day_of_month = :day AND amount = :amount
                """
            ),
            {"account_id": dest_account, "payee": row["payee"], "day": day, "amount": amount},
        ).scalar()
        if exists:
            continue
        category_id = (
            _get_or_create_category(dest, str(row["category"]).strip()) if row["category"] else None
        )
        dest.execute(
            text(
                """
                INSERT INTO scheduled (account_id, payee, category_id, amount, cadence, day_of_month, active)
                VALUES (:account_id, :payee, :category_id, :amount, 'monthly', :day, true)
                """
            ),
            {
                "account_id": dest_account,
                "payee": row["payee"],
                "category_id": category_id,
                "amount": amount,
                "day": day,
            },
        )

    report = {
        "accounts": len(account_map),
        "ledger": ledger_inserted,
        "needs_statement": needs_statement,
        "skipped": {
            "plaid": _count(source, source_schema, "plaid_items"),
            "checkpoints": _count(source, source_schema, "balance_checkpoints"),
            "csv": _count(source, source_schema, "csv_import_sessions"),
        },
    }
    print("needs statement: " + ", ".join(needs_statement))
    print(report)
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Migrate v1 ledger into NMR-V2. Does not copy cached balances.")
    parser.add_argument("--source-url", default=os.environ.get("V1_DATABASE_URL"))
    parser.add_argument("--dest-url", default=os.environ.get("DATABASE_URL"))
    parser.add_argument("--source-schema", default="public")
    args = parser.parse_args()
    if not args.source_url or not args.dest_url:
        raise SystemExit("V1_DATABASE_URL and DATABASE_URL (or --source-url/--dest-url) are required")
    source_engine = create_engine(args.source_url)
    dest_engine = create_engine(args.dest_url)
    with source_engine.connect() as source, dest_engine.begin() as dest:
        migrate_v1(source, dest, source_schema=args.source_schema)


if __name__ == "__main__":
    main()
