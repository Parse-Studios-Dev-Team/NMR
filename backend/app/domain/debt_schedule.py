"""Min-payment schedule for debts. Planned ledger rows reuse scheduled templates."""

from __future__ import annotations

from calendar import monthrange
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.auth.deps import raise_if_ledger_delete_denied
from app.domain.balance import business_today
from app.domain.ledger import _get_or_create_category
from app.domain.scheduled import (
    DEBT_PAYMENT_CATEGORY,
    _as_decimal,
    _cleared_fulfills,
    _delete_planned_and_linked,
    _guard_editor_planned_cleanup,
    create_scheduled,
    materialize_account,
    payees_agree,
)

ZERO = Decimal("0.00")
CENTS = Decimal("0.01")


def due_on_in_month(due_day: int, as_of: date) -> date:
    last = monthrange(as_of.year, as_of.month)[1]
    return date(as_of.year, as_of.month, min(max(int(due_day), 1), last))


def _shift_month(anchor: date, months: int) -> date:
    index = anchor.month - 1 + months
    year = anchor.year + index // 12
    month = index % 12 + 1
    return date(year, month, 1)


def next_due_on(
    due_day: int,
    today: date,
    *,
    first_due: date | None = None,
    minimum_covered: bool = False,
    on_track: bool = False,
) -> date:
    """Upcoming due date. A covered cycle, or an on-track date already past, rolls one month."""
    if first_due is not None and today <= first_due:
        same_month = (today.year, today.month) == (first_due.year, first_due.month)
        if minimum_covered and same_month:
            return due_on_in_month(due_day, _shift_month(first_due, 1))
        return first_due
    cycle = due_on_in_month(due_day, today)
    if minimum_covered or (on_track and today > cycle):
        return due_on_in_month(due_day, _shift_month(cycle, 1))
    return cycle


def _first_due_date(debt: dict[str, Any]) -> date | None:
    raw = debt.get("first_due_on")
    if raw is None or raw == "":
        return None
    if isinstance(raw, date):
        as_of = raw
    else:
        as_of = date.fromisoformat(str(raw)[:10])
    return due_on_in_month(int(debt["due_day"]), as_of)


def _schedule_for_debt(db: Connection, debt_id: int) -> Any | None:
    return db.execute(
        text(
            """
            SELECT id, account_id, payee, amount, cadence, day_of_month, next_date,
                   active, archived_at, debt_id
            FROM scheduled
            WHERE debt_id = :debt_id AND archived_at IS NULL
            ORDER BY id
            LIMIT 1
            """
        ),
        {"debt_id": debt_id},
    ).mappings().fetchone()


def _reusable_schedule(
    db: Connection,
    user_id: int,
    account_id: int,
    payee: str,
    minimum: Decimal,
) -> Any | None:
    rows = db.execute(
        text(
            """
            SELECT s.id, s.account_id, s.payee, s.amount, s.cadence, s.day_of_month,
                   s.next_date, s.active, s.archived_at, s.debt_id
            FROM scheduled s
            INNER JOIN user_accounts ua ON ua.account_id = s.account_id
            WHERE ua.user_id = :user_id
              AND s.account_id = :account_id
              AND s.archived_at IS NULL
              AND s.debt_id IS NULL
              AND s.cadence = 'monthly'
              AND ABS(s.amount) = :minimum
            ORDER BY s.id
            """
        ),
        {"user_id": user_id, "account_id": account_id, "minimum": minimum},
    ).mappings().all()
    for row in rows:
        if payees_agree(row["payee"], payee) or (row["payee"] or "").strip().lower() == payee.lower():
            return row
    return None


def _link_planned_to_debt(db: Connection, scheduled_id: int, debt_id: int) -> None:
    db.execute(
        text(
            """
            UPDATE ledger_entries
            SET debt_id = :debt_id
            WHERE scheduled_id = :scheduled_id
              AND (debt_id IS NULL OR debt_id <> :debt_id)
            """
        ),
        {"scheduled_id": scheduled_id, "debt_id": debt_id},
    )


def _deactivate(db: Connection, scheduled_id: int, user_id: int) -> None:
    _delete_planned_and_linked(db, scheduled_id, user_id, refuse_off_limits=True)
    db.execute(
        text("UPDATE scheduled SET active = false WHERE id = :scheduled_id"),
        {"scheduled_id": scheduled_id},
    )


def ensure_min_schedule(db: Connection, user_id: int, debt: dict[str, Any]) -> dict[str, Any] | None:
    debt_id = int(debt["id"])
    existing = _schedule_for_debt(db, debt_id)
    funding_id = debt.get("funding_account_id")
    status_value = str(debt.get("status") or "active")
    minimum = _as_decimal(debt["minimum_payment"]).quantize(CENTS)
    if funding_id is None or status_value in {"paid_off", "paused"} or minimum <= ZERO:
        if existing is not None and existing["active"]:
            _deactivate(db, int(existing["id"]), user_id)
        return None if existing is None else dict(existing)

    today = business_today()
    due_day = int(debt["due_day"])
    first_due = _first_due_date(debt)
    payee = str(debt["name"]).strip()
    amount = -minimum
    match = existing or _reusable_schedule(db, user_id, int(funding_id), payee, minimum)
    if match is not None:
        db.execute(
            text(
                """
                UPDATE scheduled
                SET account_id = :account_id,
                    payee = :payee,
                    amount = :amount,
                    cadence = 'monthly',
                    day_of_month = :day_of_month,
                    next_date = :next_date,
                    active = true,
                    category_id = :category_id,
                    debt_id = :debt_id
                WHERE id = :scheduled_id
                """
            ),
            {
                "scheduled_id": match["id"],
                "account_id": int(funding_id),
                "payee": payee,
                "amount": amount,
                "day_of_month": due_day,
                "next_date": first_due,
                "category_id": _get_or_create_category(db, DEBT_PAYMENT_CATEGORY),
                "debt_id": debt_id,
            },
        )
        _guard_editor_planned_cleanup(db, user_id, int(match["id"]))
        planned = db.execute(
            text(
                """
                SELECT COUNT(*)
                FROM ledger_entries
                WHERE scheduled_id = :scheduled_id AND status = 'planned'
                """
            ),
            {"scheduled_id": match["id"]},
        ).scalar_one()
        if int(planned) > 0:
            raise_if_ledger_delete_denied(db, user_id)
        db.execute(
            text(
                """
                DELETE FROM ledger_entries
                WHERE scheduled_id = :scheduled_id AND status = 'planned'
                """
            ),
            {"scheduled_id": match["id"]},
        )
        _link_planned_to_debt(db, int(match["id"]), debt_id)
        materialize_account(db, int(funding_id), today=today)
        _link_planned_to_debt(db, int(match["id"]), debt_id)
        return dict(_schedule_for_debt(db, debt_id) or match)

    created = create_scheduled(
        db,
        user_id,
        {
            "account_id": int(funding_id),
            "payee": payee,
            "amount": amount,
            "cadence": "monthly",
            "day_of_month": due_day,
            "next_date": first_due,
            "category": DEBT_PAYMENT_CATEGORY,
            "debt_id": debt_id,
        },
    )
    _link_planned_to_debt(db, int(created["id"]), debt_id)
    return created


def month_minimum_covered(db: Connection, debt: dict[str, Any], today: date) -> bool:
    minimum = _as_decimal(debt["minimum_payment"]).quantize(CENTS)
    if minimum <= ZERO:
        return False
    month_start = date(today.year, today.month, 1)
    paid = _as_decimal(
        db.execute(
            text(
                """
                SELECT COALESCE(SUM(ABS(amount)), 0)
                FROM ledger_entries
                WHERE debt_id = :debt_id
                  AND status = 'cleared'
                  AND amount < 0
                  AND occurred_on >= :month_start
                  AND occurred_on <= :today
                """
            ),
            {"debt_id": int(debt["id"]), "month_start": month_start, "today": today},
        ).scalar_one()
    )
    return paid >= minimum


def min_schedule_status(
    db: Connection,
    debt: dict[str, Any],
    scheduled: Any | None = None,
    today: date | None = None,
) -> str:
    today = today or business_today()
    first_due = _first_due_date(debt)
    if first_due is not None and today <= first_due:
        return "on_track"
    due = due_on_in_month(int(debt["due_day"]), today)
    if today <= due:
        return "on_track"
    minimum = _as_decimal(debt["minimum_payment"]).quantize(CENTS)
    if minimum <= ZERO:
        return "on_track"
    if month_minimum_covered(db, debt, today):
        return "on_track"
    if scheduled is not None:
        if _cleared_fulfills(
            db,
            int(scheduled["account_id"]),
            _as_decimal(scheduled["amount"]),
            due,
            scheduled["payee"],
        ):
            return "on_track"
    return "behind"


def decorate_debt(db: Connection, debt: dict[str, Any]) -> dict[str, Any]:
    scheduled = _schedule_for_debt(db, int(debt["id"]))
    today = business_today()
    decorated = dict(debt)
    decorated["scheduled_id"] = int(scheduled["id"]) if scheduled is not None else None
    if scheduled is not None:
        decorated["schedule_note"] = (
            "Creating this debt already created a monthly payment schedule. "
            "Do not add a second payment schedule for the same minimum."
        )
    decorated["schedule_status"] = min_schedule_status(db, decorated, scheduled, today)
    covered = month_minimum_covered(db, decorated, today)
    decorated["minimum_covered"] = covered
    decorated["next_due_on"] = next_due_on(
        int(decorated["due_day"]),
        today,
        first_due=_first_due_date(decorated),
        minimum_covered=covered,
        on_track=decorated["schedule_status"] == "on_track",
    ).isoformat()
    return decorated


def decorate_debts(db: Connection, debts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [decorate_debt(db, row) for row in debts]
