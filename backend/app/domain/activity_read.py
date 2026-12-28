"""Side-effect-free account activity reads.

SELECT only. Does not prune planned rows, write embeddings, open budget
months, or suggest categories. Balance reads call snapshot(); they do not
add a second balance function.
"""

from __future__ import annotations

from calendar import monthrange
from datetime import date
from decimal import Decimal
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.domain import balance as balance_math
from app.domain.budget_math import budget_cash_read, category_signed_net
from app.utils.account_access import (
    account_labels,
    apply_household_account_limit,
    require_owned_account,
)

_MAX_LIMIT = 100
_DEFAULT_LIMIT = 50
_ZERO = Decimal("0.00")
_CENTS = Decimal("0.01")


def _money(value: object) -> str:
    return str(Decimal(str(value)).quantize(_CENTS))


def _parse_month(value: str) -> date:
    try:
        year_str, month_str = value.split("-")
        month_start = date(int(year_str), int(month_str), 1)
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="month must be YYYY-MM",
        ) from exc
    return month_start


def _month_end(month_start: date) -> date:
    return date(
        month_start.year,
        month_start.month,
        monthrange(month_start.year, month_start.month)[1],
    )


def _category_names(value: object) -> list[str]:
    if not value:
        return []
    if isinstance(value, str):
        inner = value.strip("{}")
        if not inner:
            return []
        return [part.strip().strip('"') for part in inner.split(",") if part.strip()]
    return [str(item) for item in value]


def _serialize_row(row: Any) -> dict[str, Any]:
    names = _category_names(row["categories"])
    posted_on = row["posted_on"]
    entry_status = row["status"]
    return {
        "id": int(row["id"]),
        "account_id": int(row["account_id"]),
        "account_name": row["account_name"] if "account_name" in row.keys() else None,
        "account_type": row["account_type"] if "account_type" in row.keys() else None,
        "payee": row["payee"],
        "amount": _money(row["amount"]),
        "occurred_on": row["occurred_on"].isoformat(),
        "posted_on": posted_on.isoformat() if posted_on else None,
        "status": entry_status,
        "planned": entry_status == "planned",
        "category": ", ".join(names) if names else None,
        "categories": names,
    }


def _bounded_limit(limit: int) -> int:
    if limit < 1:
        return _DEFAULT_LIMIT
    if limit > _MAX_LIMIT:
        return _MAX_LIMIT
    return limit


def _transaction_filter(
    account_id: int,
    date_from: date | None,
    date_to: date | None,
    uncategorized: bool,
) -> tuple[str, dict[str, Any]]:
    clauses = [
        "e.account_id = :account_id",
        "e.status <> 'skipped'",
        "e.superseded_by IS NULL",
    ]
    params: dict[str, Any] = {"account_id": account_id}
    if date_from is not None:
        clauses.append("e.occurred_on >= :date_from")
        params["date_from"] = date_from
    if date_to is not None:
        clauses.append("e.occurred_on <= :date_to")
        params["date_to"] = date_to
    if uncategorized:
        clauses.append(
            "NOT EXISTS (SELECT 1 FROM ledger_splits s WHERE s.entry_id = e.id)"
        )
    return " AND ".join(clauses), params


def read_account_transactions(
    db: Connection,
    user_id: int,
    account_id: int,
    date_from: date | None = None,
    date_to: date | None = None,
    uncategorized: bool = False,
    limit: int = _DEFAULT_LIMIT,
    offset: int = 0,
    *,
    hide_business: bool = False,
) -> dict[str, Any]:
    require_owned_account(db, user_id, account_id, hide_business=hide_business)
    if offset < 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="offset must be >= 0",
        )
    applied_limit = _bounded_limit(limit)
    where, params = _transaction_filter(account_id, date_from, date_to, uncategorized)
    total = int(
        db.execute(
            text(f"SELECT COUNT(*) FROM ledger_entries e WHERE {where}"),
            params,
        ).scalar_one()
    )
    rows = db.execute(
        text(
            f"""
            SELECT e.id, e.account_id, a.name AS account_name, a.type AS account_type,
                   e.amount, e.occurred_on, e.posted_on,
                   e.payee, e.status,
                   (
                       SELECT array_agg(c.name ORDER BY s.id)
                       FROM ledger_splits s
                       INNER JOIN categories c ON c.id = s.category_id
                       WHERE s.entry_id = e.id
                   ) AS categories
            FROM ledger_entries e
            INNER JOIN accounts a ON a.id = e.account_id
            WHERE {where}
            ORDER BY e.occurred_on DESC, e.id DESC
            LIMIT :limit OFFSET :offset
            """
        ),
        {**params, "limit": applied_limit, "offset": offset},
    ).mappings().all()
    entries = [_serialize_row(row) for row in rows]
    labels = account_labels(db, account_id)
    return {
        "account_id": account_id,
        **labels,
        "entries": entries,
        "limit": applied_limit,
        "offset": offset,
        "total": total,
        "has_more": offset + len(entries) < total,
    }


def _empty_category() -> dict[str, Any]:
    return {"spent": _ZERO, "returned": _ZERO, "planned": _ZERO, "budgeted": None}


def _add_money(current: Decimal, value: object) -> Decimal:
    return current + Decimal(str(value)).quantize(_CENTS)


def read_month_summary(
    db: Connection,
    user_id: int,
    account_id: int,
    month: str,
    *,
    hide_business: bool = False,
) -> dict[str, Any]:
    """Posted income and category activity for one calendar month.

    Actuals are ``status = 'cleared'`` rows whose ``occurred_on`` is inside
    the inclusive month. Planned rows are separate and are not part of
    income, spent, returned, or remaining. Linked transfers are not income
    and are not category inflows.

    ``spent`` is cleared outflow in the category. ``returned`` is cleared
    unlinked inflow categorized there. ``amount`` is the signed net outflow
    (``category_signed_net``). ``budgeted`` and ``remaining`` (budgeted minus
    spent) are read from the stored budget month. ``ready_to_assign``,
    ``from_last_month``, and ``to_next_month`` are the Budget page figures
    for this month, read without opening or updating it.
    """
    require_owned_account(db, user_id, account_id, hide_business=hide_business)
    month_start = _parse_month(month)
    params = {
        "account_id": account_id,
        "start": month_start,
        "end": _month_end(month_start),
    }
    income_row = db.execute(
        text(
            """
            SELECT
                COALESCE(SUM(amount) FILTER (WHERE status = 'cleared'), 0) AS income,
                COALESCE(SUM(amount) FILTER (WHERE status = 'planned'), 0) AS planned_income
            FROM ledger_entries
            WHERE account_id = :account_id
              AND amount > 0
              AND linked_entry_id IS NULL
              AND status <> 'skipped'
              AND superseded_by IS NULL
              AND occurred_on >= :start
              AND occurred_on <= :end
            """
        ),
        params,
    ).mappings().one()
    spend_rows = db.execute(
        text(
            """
            SELECT
                c.name AS category,
                COALESCE(SUM(s.amount) FILTER (
                    WHERE e.status = 'cleared' AND e.amount < 0
                ), 0) AS spent,
                COALESCE(SUM(s.amount) FILTER (
                    WHERE e.status = 'cleared'
                      AND e.amount > 0
                      AND e.linked_entry_id IS NULL
                ), 0) AS returned,
                COALESCE(SUM(s.amount) FILTER (
                    WHERE e.status = 'planned' AND e.amount < 0
                ), 0) AS planned
            FROM ledger_splits s
            INNER JOIN categories c ON c.id = s.category_id
            INNER JOIN ledger_entries e ON e.id = s.entry_id
            WHERE e.account_id = :account_id
              AND e.occurred_on >= :start
              AND e.occurred_on <= :end
              AND e.status <> 'skipped'
              AND e.superseded_by IS NULL
              AND NOT (e.amount > 0 AND e.linked_entry_id IS NOT NULL)
            GROUP BY c.name
            """
        ),
        params,
    ).mappings().all()
    uncategorized = db.execute(
        text(
            """
            SELECT
                COALESCE(SUM(-amount) FILTER (WHERE status = 'cleared'), 0) AS spent,
                COALESCE(SUM(-amount) FILTER (WHERE status = 'planned'), 0) AS planned
            FROM ledger_entries e
            WHERE e.account_id = :account_id
              AND e.amount < 0
              AND e.occurred_on >= :start
              AND e.occurred_on <= :end
              AND e.status <> 'skipped'
              AND e.superseded_by IS NULL
              AND NOT EXISTS (
                  SELECT 1 FROM ledger_splits s WHERE s.entry_id = e.id
              )
            """
        ),
        params,
    ).mappings().one()
    month_id = db.execute(
        text(
            """
            SELECT id
            FROM budget_months
            WHERE account_id = :account_id AND month = :start
            """
        ),
        params,
    ).scalar_one_or_none()
    budget_rows: list[Any] = []
    if month_id is not None:
        budget_rows = list(
            db.execute(
                text(
                    """
                    SELECT c.name AS category, e.assigned
                    FROM budget_envelopes e
                    INNER JOIN categories c ON c.id = e.category_id
                    WHERE e.budget_month_id = :month_id
                    """
                ),
                {"month_id": month_id},
            ).mappings().all()
        )

    buckets: dict[str | None, dict[str, Any]] = {}

    def bucket(name: str | None) -> dict[str, Any]:
        found = buckets.get(name)
        if found is None:
            found = _empty_category()
            buckets[name] = found
        return found

    for row in spend_rows:
        current = bucket(row["category"])
        current["spent"] = _add_money(current["spent"], row["spent"])
        current["returned"] = _add_money(current["returned"], row["returned"])
        current["planned"] = _add_money(current["planned"], row["planned"])
    uncategorized_spent = Decimal(str(uncategorized["spent"])).quantize(_CENTS)
    uncategorized_planned = Decimal(str(uncategorized["planned"])).quantize(_CENTS)
    if uncategorized_spent != _ZERO or uncategorized_planned != _ZERO:
        current = bucket(None)
        current["spent"] = uncategorized_spent
        current["planned"] = uncategorized_planned
    for row in budget_rows:
        current = bucket(row["category"])
        assigned = Decimal(str(row["assigned"])).quantize(_CENTS)
        if current["budgeted"] is None:
            current["budgeted"] = assigned
        else:
            current["budgeted"] += assigned

    spend: list[dict[str, Any]] = []
    ordered: list[str | None] = sorted(name for name in buckets if name is not None)
    if None in buckets:
        ordered.append(None)
    for name in ordered:
        current = buckets[name]
        spent = current["spent"]
        returned = current["returned"]
        planned = current["planned"]
        budgeted = current["budgeted"]
        if (
            spent == _ZERO
            and returned == _ZERO
            and planned == _ZERO
            and budgeted is None
        ):
            continue
        spend.append(
            {
                "category": name,
                "amount": _money(category_signed_net(spent, returned)),
                "spent": _money(spent),
                "returned": _money(returned),
                "planned": _money(planned),
                "budgeted": None if budgeted is None else _money(budgeted),
                "remaining": None if budgeted is None else _money(budgeted - spent),
            }
        )
    cash = budget_cash_read(db, account_id, month_start)
    return {
        "account_id": account_id,
        **account_labels(db, account_id),
        "month": month_start.strftime("%Y-%m"),
        "income": _money(income_row["income"]),
        "planned_income": _money(income_row["planned_income"]),
        "ready_to_assign": _money(cash["ready_to_assign"]),
        "from_last_month": _money(cash["from_last_month"]),
        "to_next_month": _money(cash["to_next_month"]),
        "ready_to_assign_parts": {k: _money(v) for k, v in cash["ready_to_assign_parts"].items()},
        "ready_to_assign_without_planned_income": _money(cash["ready_to_assign_without_planned_income"]),
        "spend_by_category": spend,
    }


def read_balances(
    db: Connection,
    user_id: int,
    as_of: date | None = None,
    account_id: int | None = None,
    *,
    hide_business: bool = False,
) -> dict[str, Any]:
    """Available and projected for granted accounts. SELECT only."""
    day = as_of or balance_math.business_today()
    if account_id is not None:
        require_owned_account(db, user_id, account_id, hide_business=hide_business)
        rows = db.execute(
            text(
                """
                SELECT id, name, type
                FROM accounts
                WHERE id = :account_id
                """
            ),
            {"account_id": account_id},
        ).mappings().all()
    else:
        clauses = ["ua.user_id = :user_id"]
        params: dict[str, Any] = {"user_id": user_id}
        apply_household_account_limit(clauses, params, "a.id")
        rows = db.execute(
            text(
                f"""
                SELECT a.id, a.name, a.type
                FROM accounts a
                INNER JOIN user_accounts ua ON ua.account_id = a.id
                WHERE {' AND '.join(clauses)}
                ORDER BY a.id
                """
            ),
            params,
        ).mappings().all()
    accounts: list[dict[str, Any]] = []
    for row in rows:
        snap = balance_math.snapshot_payload(balance_math.snapshot(db, int(row["id"]), day))
        accounts.append(
            {
                "id": int(row["id"]),
                "account_id": int(row["id"]),
                "name": row["name"],
                "account_name": row["name"],
                "account_type": row["type"],
                "available": snap["available"],
                "projected": snap["projected"],
            }
        )
    return {"as_of": day.isoformat(), "accounts": accounts}
