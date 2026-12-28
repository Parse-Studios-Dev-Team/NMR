"""Flip one processing row to cleared when a posted bank line matches it.

Exact amount, an agreeing payee, and a date inside the -3/+8 day window.
A pending line, a different amount, more than one row, or no row is returned
unchanged. This does not insert, delete, or move money.

Only an owner password session may call this. Masked callers are refused
by the router before this function runs.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.domain.ledger import update_entry
from app.domain.scheduled import payees_agree
from app.domain.tracing import batch_span
from app.utils.account_access import require_owned_account

CENTS = Decimal("0.01")
DAYS_BEFORE = 3
DAYS_AFTER = 8


def _money(value: object) -> str:
    return f"{Decimal(str(value)).quantize(CENTS):.2f}"


def _cents(value: object) -> Decimal:
    return Decimal(str(value)).quantize(CENTS)


def _as_date(value: object) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def _in_window(occurred_on: date, bank_on: date) -> bool:
    return bank_on - timedelta(days=DAYS_BEFORE) <= occurred_on <= bank_on + timedelta(days=DAYS_AFTER)


def _processing_rows(db: Connection, account_id: int) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            """
            SELECT id, amount, occurred_on, payee
            FROM ledger_entries
            WHERE account_id = :account_id
              AND processing_flag IS TRUE
              AND status = 'planned'
              AND posted_on IS NULL
            ORDER BY occurred_on, id
            """
        ),
        {"account_id": account_id},
    ).mappings().all()
    return [dict(row) for row in rows]


def _require_owner_line(item: dict[str, Any]) -> None:
    if item.get("date") is None or item.get("amount") is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="date and amount are required",
        )


def clear_posted(
    db: Connection,
    user_id: int,
    account_id: int,
    items: list[dict[str, Any]],
) -> dict[str, Any]:
    require_owned_account(db, user_id, account_id)
    for item in items:
        _require_owner_line(item)
    rows = _processing_rows(db, account_id)
    used: set[int] = set()
    results: list[dict[str, Any]] = []
    with (
        batch_span("rag.retrieve") as retrieve_span,
        batch_span("embedder.embed") as embed_span,
        batch_span("rag.suggest") as suggest_span,
    ):
        for item in items:
            bank_status = str(item.get("status") or "")
            if bank_status not in {"pending", "posted"}:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="status must be pending or posted",
                )
            bank_on = _as_date(item["date"])
            amount = _cents(item["amount"])
            payee = str(item.get("payee") or "")
            base = {
                "date": bank_on.isoformat(),
                "amount": _money(amount),
                "payee": payee,
                "status": bank_status,
                "entry_id": None,
            }
            if bank_status == "pending":
                results.append({**base, "code": "pending"})
                continue
            candidates = [
                row
                for row in rows
                if int(row["id"]) not in used
                and _in_window(_as_date(row["occurred_on"]), bank_on)
                and payees_agree(payee, row["payee"])
            ]
            exact = [row for row in candidates if _cents(row["amount"]) == amount]
            if len(exact) == 1:
                entry_id = int(exact[0]["id"])
                update_entry(
                    db,
                    user_id,
                    entry_id,
                    {"status": "cleared", "posted_on": bank_on},
                    posting=True,
                )
                used.add(entry_id)
                results.append({**base, "code": "cleared", "entry_id": entry_id})
            elif len(exact) > 1:
                results.append({**base, "code": "ambiguous"})
            elif candidates:
                results.append({**base, "code": "amount_mismatch"})
            else:
                results.append({**base, "code": "no_match"})
        cleared = sum(1 for row in results if row.get("code") == "cleared")
        retrieve_span.observe(chunk_count=cleared)
        embed_span.observe(chunk_count=cleared)
        suggest_span.observe(chunk_count=cleared)
    return {"account_id": account_id, "results": results}
