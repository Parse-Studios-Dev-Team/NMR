"""Open a client account and its opening statement. Idempotent on name per user."""

from __future__ import annotations

from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.auth.personal_deployment import personal_deployment
from app.domain.statements import OPENING_IMPORT_KEY, record_statement
from app.utils.account_access import grant_created_account, grant_personal_automation_account

ALLOWED_TYPES = frozenset({"checking", "savings", "cash"})
CENTS = Decimal("0.01")


def create_client_account(
    db: Connection,
    user_id: int,
    name: object,
    account_type: object,
    opening_balance: object = None,
    opening_date: object = None,
) -> dict[str, Any]:
    cleaned_name = str(name or "").strip()
    if not cleaned_name:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="name is required")
    if len(cleaned_name) > 255:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="name must be 255 characters or fewer",
        )
    cleaned_type = str(account_type or "").strip().lower()
    if cleaned_type not in ALLOWED_TYPES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="type must be checking, savings, or cash",
        )
    has_balance = opening_balance is not None and opening_balance != ""
    has_date = opening_date is not None and opening_date != ""
    if has_balance != has_date:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="opening_balance and opening_date must be sent together",
        )
    balance: Decimal | None = None
    period_end: date | None = None
    if has_balance:
        try:
            balance = _money(opening_balance)
        except (ValueError, ArithmeticError) as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="opening_balance must be a decimal",
            ) from exc
        try:
            period_end = _opening_date(opening_date)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="opening_date must be YYYY-MM-DD",
            ) from exc

    existing = _find_by_name(db, user_id, cleaned_name)
    if existing is not None:
        payload = _account_payload(
            existing, created=False, opening=_opening_statement(db, int(existing["id"]))
        )
        if personal_deployment() and _is_automation(db, user_id):
            payload["opening_balance"] = None
            payload["opening_date"] = None
        return payload

    row = db.execute(
        text(
            """
            INSERT INTO accounts (name, type, active)
            VALUES (:name, :type, true)
            RETURNING id, name, type, active
            """
        ),
        {"name": cleaned_name, "type": cleaned_type},
    ).mappings().one()
    if personal_deployment() and _is_automation(db, user_id):
        grant_personal_automation_account(db, int(row["id"]), user_id)
    else:
        grant_created_account(db, int(row["id"]), user_id)
    if balance is None or period_end is None:
        return _account_payload(row, created=True, opening=None)
    recorded = record_statement(
        db,
        user_id,
        {
            "account_id": int(row["id"]),
            "period_end": period_end,
            "ending_balance": balance,
            "import_key": OPENING_IMPORT_KEY,
        },
    )
    return {
        "id": int(row["id"]),
        "name": row["name"],
        "type": row["type"],
        "active": bool(row["active"]),
        "created": True,
        "opening_balance": recorded["ending_balance"],
        "opening_date": recorded["period_end"],
    }


def _is_automation(db: Connection, user_id: int) -> bool:
    return bool(
        db.execute(
            text("SELECT is_automation FROM users WHERE id = :user_id"),
            {"user_id": user_id},
        ).scalar()
    )


def _find_by_name(db: Connection, user_id: int, name: str) -> Any:
    return db.execute(
        text(
            """
            SELECT a.id, a.name, a.type, a.active
            FROM accounts a
            INNER JOIN user_accounts ua ON ua.account_id = a.id
            WHERE ua.user_id = :user_id
              AND lower(btrim(a.name)) = lower(:name)
            ORDER BY a.id
            LIMIT 1
            """
        ),
        {"user_id": user_id, "name": name},
    ).mappings().fetchone()


def _opening_statement(db: Connection, account_id: int) -> Any:
    return db.execute(
        text(
            """
            SELECT period_end, ending_balance
            FROM statements
            WHERE account_id = :account_id AND import_key = :import_key
            ORDER BY id
            LIMIT 1
            """
        ),
        {"account_id": account_id, "import_key": OPENING_IMPORT_KEY},
    ).mappings().fetchone()


def _account_payload(row: Any, *, created: bool, opening: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "id": int(row["id"]),
        "name": row["name"],
        "type": row["type"],
        "active": bool(row["active"]),
        "created": created,
        "opening_balance": None,
        "opening_date": None,
    }
    if opening is None:
        return body
    period_end = opening["period_end"]
    body["opening_balance"] = str(_money(opening["ending_balance"]))
    body["opening_date"] = period_end.isoformat() if hasattr(period_end, "isoformat") else str(period_end)
    return body


def _money(value: object) -> Decimal:
    if isinstance(value, bool) or value is None or value == "":
        raise ValueError("opening_balance must be a decimal")
    if isinstance(value, float):
        amount = Decimal(str(round(value, 2)))
    else:
        amount = Decimal(str(value).strip())
    return amount.quantize(CENTS, rounding=ROUND_HALF_UP)


def _opening_date(value: object) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value).strip())
