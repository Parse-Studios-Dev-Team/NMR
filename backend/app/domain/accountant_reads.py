"""Read-only household answers for the in-app Accountant.

Dates are ``occurred_on``. The spent rows are the envelope spent predicate:
cleared, in-flight, and scheduled planned rows that are not a debt payment.
Zero, skipped, and superseded rows are out. Category totals use the unsigned
split, signed from the parent row. Merchant totals use the parent amount once.
This module does not write.
"""

from __future__ import annotations

from calendar import monthrange
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import bindparam, text
from sqlalchemy.engine import Connection

from app.domain.balance import processing_sql
from app.domain.budget_math import (
    _category_activity,
    _get_month_row,
    envelope_spent_predicate,
    envelope_visible_predicate,
    left_to_assign_breakdown,
    parse_month,
)

_CENTS = Decimal("0.01")
_ZERO = Decimal("0.00")
_MAX_HISTORY = 6
_ALLOWLIST_ERROR = "The household account list is empty or malformed."

_COUNTED = f"""
    e.account_id IN :account_ids
    AND e.occurred_on >= :date_from
    AND e.occurred_on <= :date_to
    AND (
        {envelope_spent_predicate("e")}
        OR (e.amount > 0 AND {envelope_visible_predicate("e")})
    )
"""


def _money(value: Decimal) -> str:
    return f"{value.quantize(_CENTS):.2f}"


def _kind(row: Any) -> str:
    if row["status"] == "cleared":
        return "cleared"
    if row["in_flight"]:
        return "processing"
    return "scheduled"


def _parts() -> dict[str, Decimal]:
    return {"cleared": _ZERO, "processing": _ZERO, "scheduled": _ZERO}


def _signed(parent: object, split: object) -> Decimal:
    amount = Decimal(str(split)).quantize(_CENTS)
    if Decimal(str(parent)) < 0:
        return -amount
    return amount


def _names(accounts: list[dict[str, Any]]) -> list[str]:
    return [str(row["name"]) for row in accounts]


def _ids(accounts: list[dict[str, Any]]) -> list[int]:
    return [int(row["id"]) for row in accounts]


def _require_accounts(accounts: list[dict[str, Any]]) -> dict[str, str] | None:
    if not accounts:
        return {"error": _ALLOWLIST_ERROR}
    return None


def _rows(db: Connection, accounts: list[dict[str, Any]], date_from: date, date_to: date) -> list[Any]:
    if not accounts:
        return []
    statement = text(
        f"""
        SELECT e.id, e.account_id, a.name AS account_name,
               e.amount AS row_amount, e.occurred_on, e.payee, e.memo,
               e.status, ({processing_sql("e")}) AS in_flight,
               s.amount AS split_amount, c.name AS category
        FROM ledger_entries e
        INNER JOIN accounts a ON a.id = e.account_id
        INNER JOIN ledger_splits s ON s.entry_id = e.id
        INNER JOIN categories c ON c.id = s.category_id
        WHERE {_COUNTED}
          AND s.amount <> 0
        """
    ).bindparams(bindparam("account_ids", expanding=True))
    return list(
        db.execute(
            statement,
            {
                "account_ids": _ids(accounts),
                "date_from": date_from,
                "date_to": date_to,
            },
        ).mappings().all()
    )


def _merchant_rows(
    db: Connection,
    accounts: list[dict[str, Any]],
    date_from: date,
    date_to: date,
    pattern: str,
) -> list[Any]:
    if not accounts:
        return []
    statement = text(
        f"""
        SELECT e.id, e.amount AS row_amount, e.occurred_on, e.payee, e.memo,
               e.status, ({processing_sql("e")}) AS in_flight,
               a.name AS account_name
        FROM ledger_entries e
        INNER JOIN accounts a ON a.id = e.account_id
        WHERE {_COUNTED}
          AND (
              e.payee ILIKE :pattern ESCAPE '\\'
              OR COALESCE(e.memo, '') ILIKE :pattern ESCAPE '\\'
          )
        """
    ).bindparams(bindparam("account_ids", expanding=True))
    return list(
        db.execute(
            statement,
            {
                "account_ids": _ids(accounts),
                "date_from": date_from,
                "date_to": date_to,
                "pattern": pattern,
            },
        ).mappings().all()
    )


def _like(query: str) -> str:
    escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _forms(name: str) -> set[str]:
    """The case-folded name and its singular or plural twin."""
    folded = name.casefold().strip()
    forms = {folded}
    if len(folded) < 3:
        return forms
    if folded.endswith("ies"):
        forms.add(folded[:-3] + "y")
    elif folded.endswith("es"):
        forms.add(folded[:-2])
        forms.add(folded[:-1])
    elif folded.endswith("s") and not folded.endswith("ss"):
        forms.add(folded[:-1])
    elif folded.endswith("y"):
        forms.add(folded[:-1] + "ies")
    else:
        forms.add(folded + "s")
        forms.add(folded + "es")
    return forms


def _inflection_hits(wanted: str, names: list[str]) -> list[str]:
    folded = wanted.casefold().strip()
    forms = _forms(folded)
    hits: list[str] = []
    for name in names:
        key = name.casefold()
        if key == folded or name in hits:
            continue
        if key in forms or folded in _forms(key):
            hits.append(name)
    return hits


def _booked_category_names(db: Connection) -> list[str]:
    """Every category on the books, including ones with no rows in the asked window."""
    rows = db.execute(
        text("SELECT name FROM categories WHERE archived = false ORDER BY name")
    ).mappings().all()
    return [str(row["name"]) for row in rows]


def _category_spans(db: Connection, accounts: list[dict[str, Any]]) -> list[Any]:
    """First and last counted day for each category on these accounts."""
    if not accounts:
        return []
    statement = text(
        f"""
        SELECT c.name AS category,
               MIN(e.occurred_on) AS first_on,
               MAX(e.occurred_on) AS last_on
        FROM ledger_entries e
        INNER JOIN ledger_splits s ON s.entry_id = e.id
        INNER JOIN categories c ON c.id = s.category_id
        WHERE e.account_id IN :account_ids
          AND (
              {envelope_spent_predicate("e")}
              OR (e.amount > 0 AND {envelope_visible_predicate("e")})
          )
          AND s.amount <> 0
        GROUP BY c.name
        """
    ).bindparams(bindparam("account_ids", expanding=True))
    return list(
        db.execute(statement, {"account_ids": _ids(accounts)}).mappings().all()
    )


def _month_end(month_start: date) -> date:
    return date(month_start.year, month_start.month, monthrange(month_start.year, month_start.month)[1])


def _shift_month(month_start: date, back: int) -> date:
    year = month_start.year
    month = month_start.month - back
    while month <= 0:
        month += 12
        year -= 1
    return date(year, month, 1)


def category_spend(
    db: Connection,
    accounts: list[dict[str, Any]],
    category: str,
    date_from: date,
    date_to: date,
) -> dict[str, Any]:
    """Gross, refunds, and signed net for one booked category."""
    blocked = _require_accounts(accounts)
    if blocked is not None:
        return blocked
    wanted = category.casefold()
    rows = _rows(db, accounts, date_from, date_to)
    by_payee: dict[str, set[str]] = {}
    for row in rows:
        by_payee.setdefault(row["payee"] or "", set()).add(str(row["category"]))
    window_names = sorted({str(row["category"]) for row in rows})
    booked_names = _booked_category_names(db)
    exact_names = [name for name in booked_names if name.casefold() == wanted]
    if exact_names:
        booked = next((name for name in exact_names if name == category), exact_names[0])
        matched = [row for row in rows if str(row["category"]).casefold() == wanted]
    else:
        hits = _inflection_hits(category, booked_names)
        if len(hits) == 1:
            matched = [row for row in rows if str(row["category"]) == hits[0]]
            booked = hits[0]
        else:
            matched = []
            booked = category
    gross = _ZERO
    refunds = _ZERO
    net = _ZERO
    parts = _parts()
    largest: dict[str, Any] | None = None
    largest_key: tuple[Decimal, Decimal] | None = None
    seen_payees: set[str] = set()
    inconsistent: list[dict[str, Any]] = []
    flagged: set[str] = set()
    for row in matched:
        signed = _signed(row["row_amount"], row["split_amount"])
        net += signed
        if signed < 0:
            gross += -signed
            parts[_kind(row)] += -signed
        elif signed > 0:
            refunds += signed
        payee = row["payee"] or ""
        seen_payees.add(payee)
        key = (abs(signed), -signed)
        if largest_key is None or key > largest_key:
            largest_key = key
            largest = {
                "payee": payee,
                "amount": _money(signed),
                "occurred_on": row["occurred_on"].isoformat(),
                "account_name": row["account_name"],
                "category": booked,
            }
    for payee in sorted(seen_payees):
        others = sorted(name for name in by_payee.get(payee, set()) if name.casefold() != booked.casefold())
        if others and payee not in flagged:
            flagged.add(payee)
            inconsistent.append({"payee": payee, "booked_as": others})
    found = bool(matched)
    payload: dict[str, Any] = {
        "category": booked if found or exact_names else category,
        "date_from": date_from.isoformat(),
        "date_to": date_to.isoformat(),
        "accounts": _names(accounts),
        "gross": _money(gross),
        "spent": _money(gross),
        "cleared": _money(parts["cleared"]),
        "processing": _money(parts["processing"]),
        "scheduled": _money(parts["scheduled"]),
        "refunds": _money(refunds),
        "net": _money(net),
        "count": len(matched),
        "largest": largest,
        "inconsistent": inconsistent,
        "matched": found,
        "note": "" if found else f"no {category} transactions",
    }
    if found:
        return payload
    outside = _category_spans(db, accounts)
    if exact_names:
        close = [row for row in outside if str(row["category"]).casefold() == wanted]
    else:
        variant = _inflection_hits(category, booked_names)
        close = [
            row for row in outside if len(variant) == 1 and str(row["category"]) == variant[0]
        ]
    if len(close) == 1:
        span = close[0]
        payload["elsewhere"] = {
            "category": str(span["category"]),
            "date_from": span["first_on"].isoformat(),
            "date_to": span["last_on"].isoformat(),
        }
    ambiguous = _inflection_hits(category, window_names)
    if len(ambiguous) > 1:
        payload["similar_categories"] = ambiguous[:8]
    elif window_names:
        payload["similar_categories"] = window_names[:8]
    return payload


def merchant_spend(
    db: Connection,
    accounts: list[dict[str, Any]],
    query: str,
    date_from: date,
    date_to: date,
) -> dict[str, Any]:
    """Signed parent-row total. Categories stay as booked."""
    blocked = _require_accounts(accounts)
    if blocked is not None:
        return blocked
    parents = _merchant_rows(db, accounts, date_from, date_to, _like(query))
    categories: set[str] = set()
    if parents:
        ids = [int(row["id"]) for row in parents]
        statement = text(
            """
            SELECT c.name AS category
            FROM ledger_splits s
            INNER JOIN categories c ON c.id = s.category_id
            WHERE s.entry_id IN :entry_ids
              AND s.amount <> 0
            """
        ).bindparams(bindparam("entry_ids", expanding=True))
        for row in db.execute(statement, {"entry_ids": ids}).mappings().all():
            categories.add(str(row["category"]))
    total = _ZERO
    parts = _parts()
    for row in parents:
        signed = Decimal(str(row["row_amount"])).quantize(_CENTS)
        total += signed
        if signed < 0:
            parts[_kind(row)] += -signed
    booked = sorted(categories)
    found = bool(parents)
    inconsistent = len(booked) > 1
    if not found:
        note = f"no {query} transactions"
    elif inconsistent:
        note = f"Booked as {', '.join(booked)}. Not recategorized."
    else:
        note = ""
    return {
        "query": query,
        "date_from": date_from.isoformat(),
        "date_to": date_to.isoformat(),
        "accounts": _names(accounts),
        "amount": _money(total),
        "cleared": _money(parts["cleared"]),
        "processing": _money(parts["processing"]),
        "scheduled": _money(parts["scheduled"]),
        "count": len(parents),
        "categories": booked,
        "inconsistent": inconsistent,
        "matched": found,
        "note": note,
    }


def spend_history(
    db: Connection,
    accounts: list[dict[str, Any]],
    through: date,
    months: int,
) -> dict[str, Any]:
    """Signed net per category for ``months`` months ending at ``through``."""
    blocked = _require_accounts(accounts)
    if blocked is not None:
        return blocked
    if isinstance(months, bool) or not isinstance(months, int) or months < 1 or months > _MAX_HISTORY:
        return {"error": "months must be from 1 to 6"}
    count = months
    starts = [_shift_month(through, back) for back in range(count - 1, -1, -1)]
    labels = [start.strftime("%Y-%m") for start in starts]
    nets: dict[str, list[Decimal]] = {}
    parts: dict[str, dict[str, list[Decimal]]] = {}
    if starts:
        rows = _rows(db, accounts, starts[0], _month_end(starts[-1]))
        index = {label: position for position, label in enumerate(labels)}
        for row in rows:
            label = row["occurred_on"].strftime("%Y-%m")
            position = index.get(label)
            if position is None:
                continue
            name = str(row["category"])
            bucket = nets.setdefault(name, [_ZERO] * count)
            signed = _signed(row["row_amount"], row["split_amount"])
            bucket[position] += signed
            breakdown = parts.setdefault(
                name,
                {key: [_ZERO] * count for key in ("cleared", "processing", "scheduled")},
            )
            if signed < 0:
                breakdown[_kind(row)][position] += -signed
    categories = [
        {
            "category": name,
            "net": [_money(amount) for amount in nets[name]],
            "cleared": [_money(amount) for amount in parts[name]["cleared"]],
            "processing": [_money(amount) for amount in parts[name]["processing"]],
            "scheduled": [_money(amount) for amount in parts[name]["scheduled"]],
        }
        for name in sorted(nets)
        if any(amount != _ZERO for amount in nets[name])
    ]
    return {
        "through": through.strftime("%Y-%m"),
        "months": labels,
        "accounts": _names(accounts),
        "categories": categories,
    }


def envelope_report(
    db: Connection,
    accounts: list[dict[str, Any]],
    month: str,
    category: str | None,
) -> dict[str, Any]:
    """Envelope screen figures for every allowlisted account. Does not write."""
    blocked = _require_accounts(accounts)
    if blocked is not None:
        return blocked
    month_start = parse_month(month)
    month_text = month_start.strftime("%Y-%m")
    ready: list[dict[str, Any]] = []
    found: list[dict[str, Any]] = []
    wanted = category.casefold() if category else None
    for account in accounts:
        account_id = int(account["id"])
        month_row = _get_month_row(db, account_id, month_start)
        envelopes, _overspend = _category_activity(
            db,
            account_id,
            month_start,
            month_row=month_row,
            synthesize_legacy_imprints=True,
        )
        ready_to_assign = left_to_assign_breakdown(
            db, account_id, month_start, persist=False
        )["left_to_assign"]
        ready.append(
            {
                "account_id": account_id,
                "account_name": account["name"],
                "ready_to_assign": str(ready_to_assign),
            }
        )
        for envelope in envelopes:
            name = str(envelope["category"])
            if wanted is not None and name.casefold() != wanted:
                continue
            available = Decimal(str(envelope["available"])).quantize(_CENTS)
            found.append(
                {
                    "account_id": account_id,
                    "account_name": account["name"],
                    "category": name,
                    "assigned": _money(Decimal(str(envelope["assigned"]))),
                    "spent": _money(Decimal(str(envelope["spent"]))),
                    "available": _money(available),
                    "over": available < 0,
                }
            )
    found.sort(key=lambda row: (int(row["account_id"]), str(row["category"])))
    missing = wanted is not None and not found
    return {
        "month": month_text,
        "category": category,
        "accounts": _names(accounts),
        "no_envelope": missing,
        "envelopes": found,
        "ready_to_assign": ready,
        "note": f"no {category} envelope" if missing else "",
    }
