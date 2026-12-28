"""Chart floor is the flat Cash Floor. Selects only. Never writes.

Scheduled floor transfers are transfers out of checking. They are not floor
raises, so they do not move the Home Projected Cash Flow line or Safe to Spend.
chart_floor_line draws every point at the Cash Floor (the higher of the
opening and the emergency floor) and returns no steps. A checking sweep is a
ledger outflow. It is not a floor transfer, so it never appears here.

Pay period: payroll and bonus dates. A stored income_type is read first.
Null still falls back to a category named Income, or paycheck or payroll in
the category or payee, including "Acme Payroll". Other inflows are money
in and are not a payday. A paycheck is posted only when that ledger row is cleared.
The period ends on the earliest paycheck date after the latest paycheck that
has already posted on or before today. Posting a paycheck moves that end date.
It does not change the flat opening. With no paycheck on the books, the period
end is omitted.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.domain.balance import business_today
from app.domain.export_layout import SAFETY_FLOOR
from app.domain.income_type import counts_as_payday
from app.domain.payroll_marks import (
    category_marks_payroll,
    is_paycheck_mark,
    text_marks_payroll,
)
from app.domain.floor import (
    DEFAULT_CHECKING_THRESHOLD,
    DEFAULT_OPENING,
    DEFAULT_OPENING_ON,
    cash_floor_amount,
)
from app.domain.scheduled import (
    interval_occurrences,
    monthly_from_next,
    monthly_occurrences,
)
from app.domain.transfers import PERSONAL_NAME
from app.utils.account_access import require_owned_account

ZERO = Decimal("0.00")
CENTS = Decimal("0.01")
MAX_LINE_DAYS = 400


@dataclass(frozen=True)
class FloorTransfer:
    id: int
    day: date
    amount: Decimal
    status: str


@dataclass(frozen=True)
class Paycheck:
    day: date
    posted: bool


@dataclass(frozen=True)
class FloorStep:
    transfer_id: int
    day: date
    scheduled_amount: Decimal
    applied: Decimal
    floor: Decimal
    status: str


@dataclass(frozen=True)
class _Event:
    day: date
    kind: str
    amount: Decimal
    transfer: FloorTransfer | None


def _cents(value: object) -> Decimal:
    return Decimal(str(value)).quantize(CENTS)


def _text_money(value: object) -> str:
    return f"{_cents(value):.2f}"


def _as_date(value: Any) -> date:
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def _events(
    opening: Decimal,
    opening_on: date,
    transfers: list[FloorTransfer],
) -> list[_Event]:
    events: list[_Event] = []
    opening_amount = _cents(opening)
    if opening_amount > ZERO:
        events.append(_Event(opening_on, "opening", opening_amount, None))
    for transfer in transfers:
        events.append(_Event(transfer.day, "transfer", _cents(transfer.amount), transfer))
    events.sort(
        key=lambda event: (
            event.day,
            0 if event.kind == "opening" else 1,
            event.transfer.id if event.transfer is not None else 0,
        )
    )
    return events


def _apply(running: Decimal, amount: Decimal, cap: Decimal) -> tuple[Decimal, Decimal]:
    room = cap - running
    if room <= ZERO or amount <= ZERO:
        return running, ZERO
    applied = amount if amount <= room else room
    return _cents(running + applied), applied


def applied_floor_steps(
    opening: Decimal,
    opening_on: date,
    transfers: list[FloorTransfer],
    cap: Decimal,
) -> list[FloorStep]:
    """Transfers that actually raise the floor, in date order. Overflow is omitted."""
    steps: list[FloorStep] = []
    running = ZERO
    for event in _events(opening, opening_on, transfers):
        running, applied = _apply(running, event.amount, _cents(cap))
        if event.kind != "transfer" or event.transfer is None or applied <= ZERO:
            continue
        steps.append(
            FloorStep(
                transfer_id=event.transfer.id,
                day=event.day,
                scheduled_amount=event.amount,
                applied=applied,
                floor=running,
                status=event.transfer.status,
            )
        )
    return steps


def floor_on(
    day: date,
    opening: Decimal,
    opening_on: date,
    transfers: list[FloorTransfer],
    cap: Decimal,
) -> Decimal:
    running = ZERO
    capped = _cents(cap)
    for event in _events(opening, opening_on, transfers):
        if event.day > day:
            break
        running, _applied = _apply(running, event.amount, capped)
    return running


def floor_is_solid(
    day: date,
    opening: Decimal,
    opening_on: date,
    transfers: list[FloorTransfer],
    cap: Decimal,
) -> bool:
    """Solid only after the latest applied step on or before this day is imported."""
    latest: FloorStep | None = None
    for step in applied_floor_steps(opening, opening_on, transfers, cap):
        if step.day <= day:
            latest = step
        else:
            break
    return latest is not None and latest.status == "done"


def current_pay_period_end(today: date, paychecks: list[Paycheck]) -> date | None:
    """End date of the pay period that contains today.

    Posted means the paycheck ledger row is cleared. A posted paycheck on or
    before today closes that date. The period then ends on the next paycheck,
    which is what lets the floor step funded by the paycheck that just posted
    count before that next paycheck arrives.
    """
    posted_by_day: dict[date, bool] = {}
    for paycheck in paychecks:
        posted_by_day[paycheck.day] = posted_by_day.get(paycheck.day, False) or paycheck.posted
    if not posted_by_day:
        return None
    last_posted: date | None = None
    for day in sorted(posted_by_day):
        if day <= today and posted_by_day[day]:
            last_posted = day
    upcoming = [day for day in sorted(posted_by_day) if last_posted is None or day > last_posted]
    if not upcoming:
        return None
    return upcoming[0]


def safe_to_spend_floor_amount(
    today: date,
    opening: Decimal,
    opening_on: date,
    transfers: list[FloorTransfer],
    cap: Decimal,
    paychecks: list[Paycheck],
) -> Decimal:
    end = current_pay_period_end(today, paychecks)
    as_of = today if end is None else end
    return floor_on(as_of, opening, opening_on, transfers, cap)


def category_marks_paycheck(name: str | None) -> bool:
    """True for Income, or a name that says paycheck, payroll, salary, or direct deposit."""
    return category_marks_payroll(name)


def payee_marks_paycheck(payee: str | None) -> bool:
    """Last resort. Paycheck, payroll, salary, and direct deposit count, any case."""
    return text_marks_payroll(payee)


def is_paycheck(category_names: list[str] | None, payee: str | None) -> bool:
    """Category mark first, excluding non-payroll payees under generic Income.

    There is no paycheck flag on the ledger. Splits and scheduled rows point
    at categories. Explicit payroll marks (paycheck, payroll, salary, direct
    deposit) win; generic Income counts only when the payee/category does not
    mark a non-payroll inflow (rent split, roommate share, reimbursement,
    refund, transfer).
    """
    return is_paycheck_mark(category_names, payee)


def _category_names(*parts: str | None) -> list[str]:
    names: list[str] = []
    for part in parts:
        if not part:
            continue
        names.extend(piece for piece in str(part).split("\x1f") if piece)
    return names


def _document_day(row: Any) -> date:
    if row["source"] == "import" and row["posted_on"] is not None:
        return _as_date(row["posted_on"])
    return _as_date(row["occurred_on"])


def _paycheck_dates(template: Any, today: date, horizon: date) -> list[date]:
    cadence = str(template["cadence"] or "")
    stored = _as_date(template["next_date"]) if template["next_date"] is not None else None
    if cadence == "weekly" and stored is not None:
        return interval_occurrences(stored, 7, today, horizon)
    if cadence == "every_2_weeks" and stored is not None:
        return interval_occurrences(stored, 14, today, horizon)
    if cadence == "monthly" and stored is not None:
        return monthly_from_next(stored, today, horizon)
    if cadence == "monthly" and template["day_of_month"] is not None:
        return [
            day
            for day in monthly_occurrences(int(template["day_of_month"]), today - timedelta(days=1), horizon)
            if day >= today
        ]
    return []


def _load_paychecks(db: Connection, account_id: int, today: date, horizon: date) -> list[Paycheck]:
    rows = db.execute(
        text(
            """
            SELECT
                e.occurred_on,
                e.posted_on,
                e.payee,
                e.memo,
                e.status,
                e.source,
                string_agg(DISTINCT c.name, :sep) AS split_categories,
                MAX(sc.name) AS scheduled_category,
                MAX(sch.income_type) AS income_type
            FROM ledger_entries e
            LEFT JOIN ledger_splits s ON s.entry_id = e.id
            LEFT JOIN categories c ON c.id = s.category_id
            LEFT JOIN scheduled sch ON sch.id = e.scheduled_id
            LEFT JOIN categories sc ON sc.id = sch.category_id
            WHERE e.account_id = :account_id
              AND e.amount > 0
              AND e.status IN ('cleared', 'planned')
            GROUP BY e.id
            """
        ),
        {"account_id": account_id, "sep": "\x1f"},
    ).mappings().all()
    posted_by_day: dict[date, bool] = {}
    for row in rows:
        names = _category_names(row["split_categories"], row["scheduled_category"])
        if not counts_as_payday(row["income_type"], names, row["payee"], row.get("memo")):
            continue
        day = _document_day(row)
        posted_by_day[day] = posted_by_day.get(day, False) or row["status"] == "cleared"
    templates = db.execute(
        text(
            """
            SELECT s.payee, s.cadence, s.day_of_month, s.next_date, s.income_type,
                   c.name AS category_name
            FROM scheduled s
            LEFT JOIN categories c ON c.id = s.category_id
            WHERE s.account_id = :account_id
              AND s.active = true
              AND s.archived_at IS NULL
              AND s.amount > 0
            """
        ),
        {"account_id": account_id},
    ).mappings().all()
    for template in templates:
        names = _category_names(template["category_name"])
        if not counts_as_payday(template["income_type"], names, template["payee"]):
            continue
        for day in _paycheck_dates(template, today, horizon):
            posted_by_day.setdefault(day, False)
    return [Paycheck(day, posted) for day, posted in posted_by_day.items()]


def _load_opening(db: Connection) -> tuple[Decimal, date]:
    row = db.execute(
        text("SELECT amount, effective_on FROM floor_opening WHERE id = 1")
    ).mappings().one_or_none()
    if row is None:
        return DEFAULT_OPENING, DEFAULT_OPENING_ON
    return _cents(row["amount"]), _as_date(row["effective_on"])


def _load_cap(db: Connection) -> Decimal:
    row = db.execute(
        text("SELECT checking_threshold FROM floor_policy WHERE id = 1")
    ).mappings().one_or_none()
    if row is None:
        return DEFAULT_CHECKING_THRESHOLD
    return _cents(row["checking_threshold"])


def _flat_line(account_id: int, start: date, end: date, floor: Decimal = SAFETY_FLOOR) -> dict[str, Any]:
    points: list[dict[str, Any]] = []
    cursor = start
    while cursor <= end:
        points.append({"date": cursor.isoformat(), "floor": _text_money(floor), "solid": False})
        cursor += timedelta(days=1)
    shown = _text_money(floor)
    return {
        "account_id": account_id,
        "cap": _text_money(DEFAULT_CHECKING_THRESHOLD),
        "opening": shown,
        "opening_on": None,
        "safe_to_spend_floor": shown,
        "pay_period_end": None,
        "steps": [],
        "points": points,
    }


def _account_name(db: Connection, account_id: int) -> str | None:
    name = db.execute(
        text("SELECT name FROM accounts WHERE id = :account_id"),
        {"account_id": account_id},
    ).scalar_one_or_none()
    return str(name) if name is not None else None


def chart_floor_line(
    db: Connection,
    user_id: int,
    account_id: int,
    start: date,
    end: date,
    today: date | None = None,
) -> dict[str, Any]:
    """Read-only floor series for the chart window. Does not insert or match."""
    require_owned_account(db, user_id, account_id)
    if end < start:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="to must be on or after from")
    if (end - start).days > MAX_LINE_DAYS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="floor line window cannot be more than 400 days",
        )
    resolved = cash_floor_amount(db)
    if _account_name(db, account_id) != PERSONAL_NAME:
        return _flat_line(account_id, start, end, resolved)
    today = today or business_today()
    opening, opening_on = _load_opening(db)
    cap = _load_cap(db)
    transfers: list[FloorTransfer] = []
    paychecks = _load_paychecks(db, account_id, today, today + timedelta(days=400))
    steps = [step for step in applied_floor_steps(opening, opening_on, transfers, cap) if step.day <= end]
    points: list[dict[str, Any]] = []
    cursor = start
    while cursor <= end:
        points.append(
            {
                "date": cursor.isoformat(),
                "floor": _text_money(resolved),
                "solid": floor_is_solid(cursor, opening, opening_on, transfers, cap),
            }
        )
        cursor += timedelta(days=1)
    period_end = current_pay_period_end(today, paychecks)
    return {
        "account_id": account_id,
        "cap": _text_money(cap),
        "opening": _text_money(opening),
        "opening_on": opening_on.isoformat(),
        "safe_to_spend_floor": _text_money(resolved),
        "pay_period_end": period_end.isoformat() if period_end is not None else None,
        "steps": [
            {
                "transfer_id": step.transfer_id,
                "date": step.day.isoformat(),
                "scheduled_amount": _text_money(step.scheduled_amount),
                "applied": _text_money(step.applied),
                "floor": _text_money(step.floor),
                "status": step.status,
                "solid": step.status == "done",
            }
            for step in steps
        ],
        "points": points,
    }
