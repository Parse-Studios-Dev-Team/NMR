"""Questions for the owner. This does not categorize and does not guess."""

from __future__ import annotations

from calendar import monthrange
from datetime import date
from decimal import Decimal
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy.engine import Connection

from app.domain.activity_read import read_account_transactions
from app.domain.categories import deterministic_category_suggestion


def _amount_decimal(amount: object) -> Decimal:
    if isinstance(amount, Decimal):
        return amount
    return Decimal(str(amount))


def _shown_amount(amount: object) -> str:
    if isinstance(amount, Decimal):
        return f"{amount:.2f}"
    return str(amount)


def _contractor_payee(payee: str) -> bool:
    """Same contractor signal the 1099 summary uses, before a category is filed."""
    upper = payee.upper()
    return "ZELLE TO" in upper or upper.startswith("CHECK")


def _question(payee: str, amount: str) -> str:
    if _contractor_payee(payee):
        return f"Is {payee} ({amount}) a contractor, or not? It is still uncategorized."
    return f"What category should {payee} ({amount}) be? It is still uncategorized."


def owner_questions(
    db: Connection,
    user_id: int,
    account_id: int,
    month: str | None = None,
) -> dict[str, Any]:
    date_from: date | None = None
    date_to: date | None = None
    if month:
        if len(month) != 7 or month[4] != "-":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="month must be YYYY-MM"
            )
        try:
            date_from = date.fromisoformat(f"{month}-01")
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="month must be YYYY-MM"
            ) from exc
        last = monthrange(date_from.year, date_from.month)[1]
        date_to = date(date_from.year, date_from.month, last)
    entries: list[dict[str, Any]] = []
    offset = 0
    total = 0
    while True:
        page = read_account_transactions(
            db,
            user_id,
            account_id,
            date_from=date_from,
            date_to=date_to,
            uncategorized=True,
            limit=100,
            offset=offset,
        )
        batch = list(page.get("entries") or [])
        total = int(page.get("total") or 0)
        entries.extend(batch)
        if len(batch) < 100 or len(entries) >= total:
            break
        offset += len(batch)
    questions = []
    for row in entries:
        payee = str(row.get("payee") or "")
        amount = row.get("amount")
        suggestion = deterministic_category_suggestion(
            db,
            user_id,
            account_id,
            payee,
            _amount_decimal(amount),
        )
        if suggestion.get("category"):
            continue
        shown = _shown_amount(amount)
        questions.append(
            {
                "id": row["id"],
                "payee": payee,
                "amount": shown,
                "occurred_on": row.get("occurred_on"),
                "question": _question(payee, shown),
            }
        )
    return {
        "account_id": account_id,
        "total_uncategorized": total,
        "questions": questions,
        "writes": 0,
    }
