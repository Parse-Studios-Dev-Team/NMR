"""Budget Guard envelope moves. Dry-run a proposal, then apply that proposal.

Cuts follow Nicotine, Dining, Entertainment, Personal, Conveniences,
Subscriptions, then Groceries. Each of those keeps a $50 remaining floor
except Groceries, which keeps spent plus $25 per remaining week of the month.
Medication and Utilities are never cut. Moves change envelope assignments on
one account. They do not transfer money between accounts.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.domain.balance import business_today
from app.domain.budget_math import assign_envelope, month_budget, parse_month
from app.utils.account_access import require_owned_account

CENTS = Decimal("0.01")
FLOOR = Decimal("50.00")
GROCERY_PER_WEEK = Decimal("25.00")
CUT_ORDER = (
    "Nicotine",
    "Dining",
    "Entertainment",
    "Personal",
    "Conveniences",
    "Subscriptions",
    "Groceries",
)
NEVER_CUT = frozenset({"medication", "utilities"})
KIND = "budget_guard"
RTA_SOURCE = "Ready to Assign"


def _money(value: Decimal) -> str:
    return f"{value.quantize(CENTS):.2f}"


def _cents(value: object) -> Decimal:
    return Decimal(str(value)).quantize(CENTS)


def _fold(name: str) -> str:
    return name.casefold()


def _month_end(month_start: date) -> date:
    if month_start.month == 12:
        return date(month_start.year + 1, 1, 1) - timedelta(days=1)
    return date(month_start.year, month_start.month + 1, 1) - timedelta(days=1)


def _weeks_left(today: date, month_start: date) -> int:
    month_end = _month_end(month_start)
    if today > month_end:
        return 0
    start = month_start if today < month_start else today
    days = (month_end - start).days + 1
    return (days + 6) // 7


def _floor_remaining(name: str, weeks_left: int) -> Decimal | None:
    folded = _fold(name)
    if folded in NEVER_CUT:
        return None
    if folded == "groceries":
        return GROCERY_PER_WEEK * weeks_left
    if folded in {_fold(item) for item in CUT_ORDER}:
        return FLOOR
    return None


def _books_fingerprint(db: Connection, account_id: int, month_start: date) -> str:
    ledger = db.execute(
        text(
            """
            SELECT id, amount::text, occurred_on::text,
                   COALESCE(posted_on::text, ''), status,
                   processing_flag::text, COALESCE(payee, '')
            FROM ledger_entries
            WHERE account_id = :account_id
            ORDER BY id
            """
        ),
        {"account_id": account_id},
    ).all()
    envelopes = db.execute(
        text(
            """
            SELECT c.name, e.assigned::text
            FROM budget_envelopes e
            INNER JOIN budget_months m ON m.id = e.budget_month_id
            INNER JOIN categories c ON c.id = e.category_id
            WHERE m.account_id = :account_id AND m.month = :month
            ORDER BY c.name
            """
        ),
        {"account_id": account_id, "month": month_start},
    ).all()
    lines = ["|".join(str(part) for part in row) for row in ledger]
    lines.append("#")
    lines.extend("|".join(str(part) for part in row) for row in envelopes)
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()


def _propose_moves(
    envelopes: list[dict[str, Any]],
    *,
    today: date,
    month_start: date,
    ready_to_assign: object = "0.00",
) -> dict[str, Any]:
    weeks = _weeks_left(today, month_start)
    state: dict[str, dict[str, Any]] = {}
    for row in envelopes:
        name = str(row["category"])
        assigned = _cents(row["assigned"])
        remaining = _cents(row["remaining"])
        floor = _floor_remaining(name, weeks)
        slack = Decimal("0.00")
        if floor is not None:
            slack = remaining - floor
            if slack < 0:
                slack = Decimal("0.00")
            if slack > assigned:
                slack = assigned
        state[name] = {"assigned": assigned, "slack": slack}
    by_fold = {_fold(name): name for name in state}
    destinations = sorted(
        (name for name, row in ((item["category"], item) for item in envelopes) if _cents(row["remaining"]) < 0),
        key=_fold,
    )
    moves: list[dict[str, str]] = []
    uncovered: list[dict[str, str]] = []
    rta = _cents(ready_to_assign)
    if rta < 0:
        rta = Decimal("0.00")
    for dest in destinations:
        need = -_cents(next(row["remaining"] for row in envelopes if row["category"] == dest))
        for source_label in CUT_ORDER:
            source = by_fold.get(_fold(source_label))
            if source is None or source == dest:
                continue
            take = state[source]["slack"]
            if take > need:
                take = need
            if take <= 0:
                continue
            state[source]["slack"] -= take
            need -= take
            moves.append(
                {
                    "from_category": source,
                    "to_category": dest,
                    "amount": _money(take),
                }
            )
        if need > 0 and rta > 0:
            take = rta if rta < need else need
            rta -= take
            need -= take
            moves.append(
                {
                    "from_category": RTA_SOURCE,
                    "to_category": dest,
                    "amount": _money(take),
                }
            )
        if need > 0:
            uncovered.append({"category": dest, "amount": _money(need)})
    return {"moves": moves, "uncovered": uncovered, "floor": _money(FLOOR)}


def propose_rebalance(
    db: Connection,
    user_id: int,
    account_id: int,
    month: str | None = None,
) -> dict[str, Any]:
    require_owned_account(db, user_id, account_id)
    today = business_today()
    month_start = parse_month(month or today.strftime("%Y-%m"))
    budget = month_budget(db, user_id, account_id, month_start.strftime("%Y-%m"), persist=False)
    fingerprint = _books_fingerprint(db, account_id, month_start)
    proposal = _propose_moves(
        list(budget["envelopes"]),
        today=today,
        month_start=month_start,
        ready_to_assign=budget.get("ready_to_assign") or "0.00",
    )
    payload = {"month": month_start.strftime("%Y-%m"), **proposal}
    proposal_id = db.execute(
        text(
            """
            INSERT INTO household_proposals (account_id, user_id, kind, fingerprint, payload)
            VALUES (:account_id, :user_id, :kind, :fingerprint, CAST(:payload AS jsonb))
            RETURNING id
            """
        ),
        {
            "account_id": account_id,
            "user_id": user_id,
            "kind": KIND,
            "fingerprint": fingerprint,
            "payload": json.dumps(payload),
        },
    ).scalar_one()
    return {
        "proposal_id": int(proposal_id),
        "account_id": account_id,
        "month": payload["month"],
        "dry_run": True,
        "floor": payload["floor"],
        "moves": payload["moves"],
        "uncovered": payload["uncovered"],
    }


def _load_proposal(db: Connection, user_id: int, proposal_id: int) -> dict[str, Any]:
    row = db.execute(
        text(
            """
            SELECT id, account_id, fingerprint, payload, applied_at
            FROM household_proposals
            WHERE id = :id AND user_id = :user_id AND kind = :kind
            """
        ),
        {"id": proposal_id, "user_id": user_id, "kind": KIND},
    ).mappings().fetchone()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Proposal not found")
    payload = row["payload"]
    if isinstance(payload, str):
        payload = json.loads(payload)
    return {
        "id": int(row["id"]),
        "account_id": int(row["account_id"]),
        "fingerprint": row["fingerprint"],
        "payload": payload,
        "applied_at": row["applied_at"],
    }


def apply_rebalance(db: Connection, user_id: int, proposal_id: int) -> dict[str, Any]:
    proposal = _load_proposal(db, user_id, proposal_id)
    account_id = proposal["account_id"]
    require_owned_account(db, user_id, account_id)
    if proposal["applied_at"] is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="proposal already applied")
    payload = proposal["payload"]
    month = str(payload["month"])
    month_start = parse_month(month)
    month_budget(db, user_id, account_id, month, persist=False)
    current_fingerprint = _books_fingerprint(db, account_id, month_start)
    if current_fingerprint != proposal["fingerprint"]:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="ledger changed since the dry run",
        )
    budget = month_budget(db, user_id, account_id, month, persist=False)
    assigned = {row["category"]: _cents(row["assigned"]) for row in budget["envelopes"]}
    final = dict(assigned)
    for move in payload["moves"]:
        amount = _cents(move["amount"])
        if move["from_category"] != RTA_SOURCE:
            final[move["from_category"]] = final.get(move["from_category"], Decimal("0.00")) - amount
        final[move["to_category"]] = final.get(move["to_category"], Decimal("0.00")) + amount
    for category, amount in final.items():
        if amount != assigned.get(category):
            assign_envelope(
                db,
                user_id,
                {
                    "account_id": account_id,
                    "month": month,
                    "category": category,
                    "assigned": _money(amount),
                },
            )
    db.execute(
        text("UPDATE household_proposals SET applied_at = NOW() WHERE id = :id"),
        {"id": proposal["id"]},
    )
    return {
        "proposal_id": proposal["id"],
        "account_id": account_id,
        "month": month,
        "dry_run": False,
        "applied": True,
        "moves": payload["moves"],
    }
