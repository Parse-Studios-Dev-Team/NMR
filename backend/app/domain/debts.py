"""User-scoped debt liabilities. Balance is stored and user-editable — not derived."""

from __future__ import annotations

from calendar import monthrange
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import bindparam, text
from sqlalchemy.engine import Connection

from app.domain.balance import business_today
from app.domain.money import strict_money
from app.utils.account_access import require_owned_account


def _as_decimal(value: object) -> Decimal:
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


ALLOWED_TYPES = frozenset({"credit_card", "loan", "student", "medical", "other"})
ALLOWED_STATUSES = frozenset({"active", "paid_off", "paused"})
ALLOWED_VIEWS = frozenset({"active", "archive", "all"})
ZERO = Decimal("0.00")
CENTS = Decimal("0.01")
APR_STEP = Decimal("0.01")


def _money(value: object) -> str:
    return str(_as_decimal(value).quantize(CENTS))


def _apr(value: object | None) -> str | None:
    if value is None:
        return None
    return str(_as_decimal(value).quantize(APR_STEP))


def _iso(value: object | None) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def _iso_date(value: object | None) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value)[:10]


def _as_date(value: object | None) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def _clamp_first_due(due_day: int, value: object | None) -> date | None:
    parsed = _as_date(value)
    if parsed is None:
        return None
    last = monthrange(parsed.year, parsed.month)[1]
    return date(parsed.year, parsed.month, min(max(int(due_day), 1), last))


def _serialize(row: Any) -> dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "type": row["type"],
        "current_balance": _money(row["current_balance"]),
        "original_balance": _money(row["original_balance"] if row["original_balance"] is not None else row["current_balance"]),
        "apr": _apr(row["apr"]),
        "minimum_payment": _money(row["minimum_payment"]),
        "due_day": int(row["due_day"]),
        "first_due_on": _iso_date(row["first_due_on"] if "first_due_on" in row.keys() else None),
        "funding_account_id": row["funding_account_id"],
        "notes": row["notes"],
        "status": row["status"],
        "archived_at": _iso(row["archived_at"]),
    }


def _validate_type(value: str) -> str:
    debt_type = value.strip().lower().replace(" ", "_")
    if debt_type not in ALLOWED_TYPES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="type must be credit_card, loan, student, medical, or other",
        )
    return debt_type


def _validate_status(value: str) -> str:
    debt_status = value.strip().lower().replace(" ", "_")
    if debt_status not in ALLOWED_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="status must be active, paid_off, or paused",
        )
    return debt_status


def _validate_due_day(value: int) -> int:
    due_day = int(value)
    if due_day < 1 or due_day > 31:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="due_day must be 1-31")
    return due_day


def _validate_money(value: object, field: str) -> Decimal:
    try:
        amount = strict_money(value)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    if amount < ZERO:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"{field} must be zero or greater")
    return amount


def _validate_apr(value: object | None) -> Decimal | None:
    if value is None:
        return None
    apr = _as_decimal(value).quantize(APR_STEP)
    if apr < ZERO:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="apr must be zero or greater")
    return apr


def _maybe_funding_account(db: Connection, user_id: int, account_id: int | None) -> int | None:
    if account_id is None:
        return None
    require_owned_account(db, user_id, account_id)
    return account_id


def _archive_fields(status_value: str, archived_at: object | None) -> tuple[str, object | None]:
    if status_value == "paid_off":
        return status_value, archived_at or datetime.now().astimezone()
    return status_value, None


def share_debt_with_funding_account_users(
    db: Connection, debt_id: int, funding_account_id: int | None
) -> None:
    if funding_account_id is None:
        return
    db.execute(
        text(
            """
            INSERT INTO user_debts (user_id, debt_id)
            SELECT ua.user_id, :debt_id
            FROM user_accounts ua
            WHERE ua.account_id = :account_id
            ON CONFLICT (user_id, debt_id) DO NOTHING
            """
        ),
        {"debt_id": debt_id, "account_id": funding_account_id},
    )


def grant_funding_account_debts(db: Connection, user_id: int, account_ids: list[int]) -> None:
    if not account_ids:
        return
    db.execute(
        text(
            """
            INSERT INTO user_debts (user_id, debt_id)
            SELECT :user_id, d.id
            FROM debts d
            WHERE d.funding_account_id IN :account_ids
            ON CONFLICT (user_id, debt_id) DO NOTHING
            """
        ).bindparams(bindparam("account_ids", expanding=True)),
        {"user_id": user_id, "account_ids": account_ids},
    )


def require_owned_debt(db: Connection, user_id: int, debt_id: int, *, lock: bool = False) -> Any:
    lock_sql = " FOR UPDATE OF d" if lock else ""
    row = db.execute(
        text(
            f"""
            SELECT d.id, d.name, d.type, d.current_balance, d.original_balance, d.apr, d.minimum_payment,
                   d.due_day, d.first_due_on, d.funding_account_id, d.notes, d.status, d.archived_at
            FROM debts d
            INNER JOIN user_debts ud ON ud.debt_id = d.id
            WHERE d.id = :debt_id AND ud.user_id = :user_id
            {lock_sql}
            """
        ),
        {"debt_id": debt_id, "user_id": user_id},
    ).mappings().fetchone()
    if row is None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")
    return row


def create_debt(db: Connection, user_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    debt_type = _validate_type(payload["type"])
    debt_status, archived_at = _archive_fields(_validate_status(payload.get("status") or "active"), None)
    due_day = _validate_due_day(payload["due_day"])
    funding_account_id = _maybe_funding_account(db, user_id, payload.get("funding_account_id"))
    row = db.execute(
        text(
            """
            INSERT INTO debts (
                name, type, current_balance, original_balance, apr, minimum_payment, due_day, first_due_on,
                funding_account_id, notes, status, archived_at
            )
            VALUES (
                :name, :type, :current_balance, :original_balance, :apr, :minimum_payment, :due_day, :first_due_on,
                :funding_account_id, :notes, :status, :archived_at
            )
            RETURNING id, name, type, current_balance, original_balance, apr, minimum_payment, due_day,
                      first_due_on, funding_account_id, notes, status, archived_at
            """
        ),
        {
            "name": str(payload["name"]).strip(),
            "type": debt_type,
            "current_balance": _validate_money(payload["current_balance"], "current_balance"),
            "original_balance": _validate_money(payload["current_balance"], "current_balance"),
            "apr": _validate_apr(payload.get("apr")),
            "minimum_payment": _validate_money(payload["minimum_payment"], "minimum_payment"),
            "due_day": due_day,
            "first_due_on": _clamp_first_due(due_day, payload.get("first_due_on")),
            "funding_account_id": funding_account_id,
            "notes": payload.get("notes"),
            "status": debt_status,
            "archived_at": archived_at,
        },
    ).mappings().one()
    db.execute(
        text("INSERT INTO user_debts (user_id, debt_id) VALUES (:user_id, :debt_id)"),
        {"user_id": user_id, "debt_id": row["id"]},
    )
    db.execute(
        text(
            """
            INSERT INTO user_debts (user_id, debt_id)
            SELECT id, :debt_id
            FROM users
            WHERE is_automation = true
              AND id <> :user_id
              AND NOT EXISTS (
                SELECT 1
                FROM user_debts
                WHERE user_id = users.id AND debt_id = :debt_id
              )
            """
        ),
        {"debt_id": row["id"], "user_id": user_id},
    )
    share_debt_with_funding_account_users(db, row["id"], funding_account_id)
    return _serialize(row)


def list_debts(db: Connection, user_id: int, view: str = "active") -> list[dict[str, Any]]:
    chosen = (view or "active").strip().lower()
    if chosen not in ALLOWED_VIEWS:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="view must be active, archive, or all")
    clauses = ["ud.user_id = :user_id"]
    if chosen == "active":
        clauses.append("d.status IN ('active', 'paused')")
    elif chosen == "archive":
        clauses.append("d.status = 'paid_off'")
    rows = db.execute(
        text(
            f"""
            SELECT d.id, d.name, d.type, d.current_balance, d.original_balance, d.apr, d.minimum_payment,
                   d.due_day, d.first_due_on, d.funding_account_id, d.notes, d.status, d.archived_at
            FROM debts d
            INNER JOIN user_debts ud ON ud.debt_id = d.id
            WHERE {' AND '.join(clauses)}
            ORDER BY d.id
            """
        ),
        {"user_id": user_id},
    ).mappings().all()
    return [_serialize(row) for row in rows]


def get_debt(db: Connection, user_id: int, debt_id: int) -> dict[str, Any]:
    return _serialize(require_owned_debt(db, user_id, debt_id))


def update_debt(db: Connection, user_id: int, debt_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    current = require_owned_debt(db, user_id, debt_id)
    name = current["name"] if payload.get("name") is None else str(payload["name"]).strip()
    debt_type = current["type"] if payload.get("type") is None else _validate_type(payload["type"])
    balance = (
        _as_decimal(current["current_balance"])
        if payload.get("current_balance") is None
        else _validate_money(payload["current_balance"], "current_balance")
    )
    apr = current["apr"] if "apr" not in payload else _validate_apr(payload.get("apr"))
    minimum_payment = (
        _as_decimal(current["minimum_payment"])
        if payload.get("minimum_payment") is None
        else _validate_money(payload["minimum_payment"], "minimum_payment")
    )
    due_day = current["due_day"] if payload.get("due_day") is None else _validate_due_day(payload["due_day"])
    if "first_due_on" in payload:
        first_due_on = _clamp_first_due(due_day, payload.get("first_due_on"))
    elif payload.get("due_day") is not None:
        first_due_on = _clamp_first_due(due_day, current["first_due_on"])
    else:
        first_due_on = current["first_due_on"]
    funding_account_id = (
        current["funding_account_id"]
        if "funding_account_id" not in payload
        else _maybe_funding_account(db, user_id, payload.get("funding_account_id"))
    )
    notes = current["notes"] if "notes" not in payload else payload.get("notes")
    status_value = current["status"] if payload.get("status") is None else _validate_status(payload["status"])
    status_value, archived_at = _archive_fields(status_value, current["archived_at"])
    original = _as_decimal(current["original_balance"] if current["original_balance"] is not None else current["current_balance"])
    if balance > original:
        original = balance
    row = db.execute(
        text(
            """
            UPDATE debts
            SET name = :name,
                type = :type,
                current_balance = :current_balance,
                original_balance = :original_balance,
                apr = :apr,
                minimum_payment = :minimum_payment,
                due_day = :due_day,
                first_due_on = :first_due_on,
                funding_account_id = :funding_account_id,
                notes = :notes,
                status = :status,
                archived_at = :archived_at
            WHERE id = :debt_id
            RETURNING id, name, type, current_balance, original_balance, apr, minimum_payment, due_day,
                      first_due_on, funding_account_id, notes, status, archived_at
            """
        ),
        {
            "debt_id": debt_id,
            "name": name,
            "type": debt_type,
            "current_balance": balance,
            "original_balance": original,
            "apr": apr,
            "minimum_payment": minimum_payment,
            "due_day": due_day,
            "first_due_on": first_due_on,
            "funding_account_id": funding_account_id,
            "notes": notes,
            "status": status_value,
            "archived_at": archived_at,
        },
    ).mappings().one()
    share_debt_with_funding_account_users(db, debt_id, funding_account_id)
    return _serialize(row)


_DEBT_COLUMNS = """
    id, name, type, current_balance, original_balance, apr, minimum_payment, due_day,
    first_due_on, funding_account_id, notes, status, archived_at
"""


def _payment_key(value: str | None) -> str | None:
    key = (value or "").strip()
    return key or None


def _existing_payment(db: Connection, debt_id: int, key: str) -> Any | None:
    return db.execute(
        text(
            """
            SELECT id
            FROM ledger_entries
            WHERE debt_id = :debt_id AND payment_idempotency_key = :key
            LIMIT 1
            """
        ),
        {"debt_id": debt_id, "key": key},
    ).fetchone()


def _subtract_balance(db: Connection, debt_id: int, actual: Decimal) -> dict[str, Any]:
    archived_at = datetime.now().astimezone()
    row = db.execute(
        text(
            f"""
            UPDATE debts
            SET current_balance = current_balance - :actual,
                status = CASE
                    WHEN current_balance - :actual = 0 THEN 'paid_off'
                    WHEN status = 'paid_off' THEN 'active'
                    ELSE status
                END,
                archived_at = CASE
                    WHEN current_balance - :actual = 0 THEN COALESCE(archived_at, :archived_at)
                    ELSE NULL
                END
            WHERE id = :debt_id AND current_balance >= :actual
            RETURNING {_DEBT_COLUMNS}
            """
        ),
        {"debt_id": debt_id, "actual": actual, "archived_at": archived_at},
    ).mappings().fetchone()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="amount cannot be more than the remaining balance",
        )
    return _serialize(row)


def _add_balance(db: Connection, debt_id: int, payment: Decimal) -> dict[str, Any]:
    row = db.execute(
        text(
            f"""
            UPDATE debts
            SET current_balance = current_balance + :payment,
                status = CASE WHEN status = 'paid_off' THEN 'active' ELSE status END,
                archived_at = NULL
            WHERE id = :debt_id
            RETURNING {_DEBT_COLUMNS}
            """
        ),
        {"debt_id": debt_id, "payment": payment},
    ).mappings().one()
    return _serialize(row)


def apply_debt_payment(db: Connection, user_id: int, debt_id: int, amount: object) -> tuple[dict[str, Any], Decimal]:
    current = require_owned_debt(db, user_id, debt_id, lock=True)
    payment = _validate_money(amount, "amount")
    if payment <= ZERO:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="amount must be greater than zero")
    current_balance = _as_decimal(current["current_balance"]).quantize(CENTS)
    actual = payment if payment <= current_balance else current_balance
    if actual == ZERO:
        return _serialize(current), ZERO
    return _subtract_balance(db, int(current["id"]), actual), actual


def restore_debt_payment(db: Connection, user_id: int, debt_id: int, amount: object) -> dict[str, Any]:
    current = require_owned_debt(db, user_id, debt_id, lock=True)
    payment = _as_decimal(amount).quantize(CENTS)
    if payment <= ZERO:
        return _serialize(current)
    return _add_balance(db, int(current["id"]), payment)


def record_payment(
    db: Connection,
    user_id: int,
    debt_id: int,
    amount: object,
    account_id: int | None = None,
    occurred_on: date | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    key = _payment_key(idempotency_key)
    current = require_owned_debt(db, user_id, debt_id, lock=True)
    if key is not None and _existing_payment(db, debt_id, key) is not None:
        return get_debt(db, user_id, debt_id)
    payment = _validate_money(amount, "amount")
    if payment <= ZERO:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="amount must be greater than zero")
    remaining = _as_decimal(current["current_balance"]).quantize(CENTS)
    if payment > remaining:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="amount cannot be more than the remaining balance",
        )
    ledger_account_id = account_id if account_id is not None else current["funding_account_id"]
    if ledger_account_id is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="account_id or funding_account_id is required to record an on-books payment",
        )
    require_owned_account(db, user_id, int(ledger_account_id))
    # Circular: ledger.create_entry imports reconcile_entry_debt from this module.
    from app.domain.ledger import create_entry

    create_entry(
        db,
        user_id,
        {
            "account_id": int(ledger_account_id),
            "amount": -payment,
            "occurred_on": occurred_on or business_today(),
            "payee": current["name"],
            "status": "cleared",
            "source": "manual",
            "debt_id": debt_id,
            "splits": [{"category": "Debt", "amount": payment}],
            "payment_idempotency_key": key,
        },
    )
    return get_debt(db, user_id, debt_id)


def _desired_applied(status_value: str, amount: object, debt_id: int | None) -> Decimal:
    if debt_id is None or status_value != "cleared":
        return ZERO
    value = _as_decimal(amount)
    if value >= ZERO:
        return ZERO
    return (-value).quantize(CENTS)


def _store_applied(db: Connection, entry_id: int, applied: Decimal) -> None:
    db.execute(
        text("UPDATE ledger_entries SET debt_applied_amount = :amount WHERE id = :entry_id"),
        {"entry_id": entry_id, "amount": applied if applied > ZERO else None},
    )


def reconcile_entry_debt(db: Connection, user_id: int, before: Any, after: Any) -> Decimal:
    previous_applied = (
        _as_decimal(before["debt_applied_amount"]).quantize(CENTS)
        if before.get("debt_applied_amount") is not None
        else ZERO
    )
    unchanged = (
        before.get("debt_id") == after.get("debt_id")
        and before.get("status") == after.get("status")
        and _as_decimal(before["amount"]) == _as_decimal(after["amount"])
        and before.get("debt_applied_amount") is not None
    )
    if unchanged:
        return previous_applied

    if previous_applied > ZERO and before.get("debt_id") is not None:
        restore_debt_payment(db, user_id, int(before["debt_id"]), previous_applied)

    desired = _desired_applied(str(after["status"]), after["amount"], after.get("debt_id"))
    applied = ZERO
    if desired > ZERO and after.get("debt_id") is not None:
        _serialized, applied = apply_debt_payment(db, user_id, int(after["debt_id"]), desired)
    _store_applied(db, int(after["id"]), applied)
    return applied


def reverse_entry_debt(db: Connection, user_id: int, entry: Any) -> None:
    applied = (
        _as_decimal(entry["debt_applied_amount"]).quantize(CENTS)
        if entry.get("debt_applied_amount") is not None
        else ZERO
    )
    if applied > ZERO and entry.get("debt_id") is not None:
        restore_debt_payment(db, user_id, int(entry["debt_id"]), applied)
