"""Forward cash runway. Published balances are the projection series.

Nothing here writes. Trailing variable spend is reported. It does not shift
the low point, the period balances, or the shared payday dip.
"""

from __future__ import annotations

from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.domain.balance import business_today
from app.domain.budget_math import BILL_CATEGORY_NAMES, _category_activity, _month_start, ready_to_assign
from app.domain.debts import list_debts
from app.domain.floor import cash_floor_amount
from app.domain.income_type import counts_as_payday
from app.domain.ledger import _as_decimal
from app.domain.payday import build_payday
from app.domain.projection import (
    _money,
    _summary,
    baseline_projection_points,
)
from app.domain.scheduled import _occurrence_dates, preview_unmaterialized_occurrences
from app.utils.account_access import require_owned_account

CASH_FLOOR = Decimal("50.00")
DEFAULT_HORIZON_DAYS = 90
MAX_HORIZON_DAYS = 365
LOOKBACK_DAYS = 90
VARIABLE_CATEGORY_NAMES = frozenset({"groceries", "gas", "vehicle"})
OPTIONAL_SUBSCRIPTION_CATEGORIES = frozenset(
    {"entertainment", "subscriptions", "dining", "hobbies", "gym", "streaming"}
)
HARDSHIP_DEBT_TYPES = frozenset({"credit_card", "student"})


def label_period(
    low: Decimal,
    *,
    floor: Decimal = CASH_FLOOR,
    weekly_variable: Decimal = Decimal("0"),
) -> str:
    """SHORT is under the floor. TIGHT still clears it but not by a week of essentials."""
    low = _as_decimal(low)
    floor = _as_decimal(floor)
    weekly = _as_decimal(weekly_variable)
    if low < floor:
        return "SHORT"
    if weekly > 0 and low < floor + weekly:
        return "TIGHT"
    return "CALM"


def period_bounds(start: date, end: date, step_days: int) -> list[tuple[date, date]]:
    """Inclusive buckets of ``step_days`` from ``start``. The last bucket may be short."""
    if step_days < 1:
        raise ValueError("step_days must be at least 1")
    if end < start:
        return []
    bounds: list[tuple[date, date]] = []
    cursor = start
    while cursor <= end:
        period_end = min(end, cursor + timedelta(days=step_days - 1))
        bounds.append((cursor, period_end))
        cursor = period_end + timedelta(days=1)
    return bounds


def residual_occurrences(
    periods: list[tuple[date, date]],
    weekly_total: Decimal,
    planned_by_date: dict[date, Decimal] | None = None,
) -> list[dict[str, str]]:
    """Uncovered variable spend for each period, on that period's last day.

    ``planned_by_date`` is money already on the projection (positive magnitudes).
    A period whose plan covers the trailing average adds nothing.
    """
    planned_by_date = planned_by_date or {}
    weekly = _as_decimal(weekly_total)
    occurrences: list[dict[str, str]] = []
    for start, end in periods:
        days = (end - start).days + 1
        expected = (weekly * Decimal(days) / Decimal(7)).quantize(Decimal("0.01"))
        covered = sum(
            (
                _as_decimal(amount)
                for day, amount in planned_by_date.items()
                if start <= day <= end
            ),
            Decimal("0"),
        )
        residual = expected - covered
        if residual > 0:
            occurrences.append({"date": end.isoformat(), "amount": _money(-residual)})
    return occurrences


def is_variable_category(name: str) -> bool:
    key = " ".join(str(name or "").strip().lower().split())
    return key in VARIABLE_CATEGORY_NAMES or key.startswith("grocer")


def pay_period_bounds(
    start: date,
    end: date,
    paycheck_dates: list[date],
) -> list[tuple[date, date]] | None:
    """Buckets split on paycheck dates. None when this horizon has no paycheck."""
    marks = sorted({day for day in paycheck_dates if start < day <= end})
    if not marks:
        return None
    bounds: list[tuple[date, date]] = []
    cursor = start
    for mark in marks:
        if cursor < mark:
            bounds.append((cursor, mark - timedelta(days=1)))
        cursor = mark
    if cursor <= end:
        bounds.append((cursor, end))
    return bounds


def walk_periods(
    points: list[dict[str, Any]],
    *,
    floor: Decimal = CASH_FLOOR,
    step_days: int = 7,
    weekly_variable: Decimal = Decimal("0"),
    periods: list[tuple[date, date]] | None = None,
) -> dict[str, Any]:
    """Label each bucket against the floor. ``low_point`` is projection._summary."""
    if not points:
        return {"periods": [], "first_below_floor": None, "low_point": None}
    by_date = {point["date"]: point for point in points}
    start = date.fromisoformat(points[0]["date"])
    end = date.fromisoformat(points[-1]["date"])
    floor_amount = _as_decimal(floor)
    bounds = periods if periods is not None else period_bounds(start, end, step_days)
    periods_out: list[dict[str, Any]] = []
    for period_start, period_end in bounds:
        in_period = [
            by_date[day]
            for offset in range((period_end - period_start).days + 1)
            if (day := (period_start + timedelta(days=offset)).isoformat()) in by_date
        ]
        if not in_period:
            continue
        low = min(in_period, key=lambda point: (_as_decimal(point["projected"]), point["date"]))
        ending = by_date.get(period_end.isoformat(), in_period[-1])
        periods_out.append(
            {
                "start": period_start.isoformat(),
                "end": ending["date"],
                "projected": _money(ending["projected"]),
                "low": _money(low["projected"]),
                "label": label_period(
                    _as_decimal(low["projected"]),
                    floor=floor_amount,
                    weekly_variable=weekly_variable,
                ),
            }
        )
    first_below = next(
        (
            {"date": point["date"], "projected": _money(point["projected"])}
            for point in points
            if _as_decimal(point["projected"]) < floor_amount
        ),
        None,
    )
    return {
        "periods": periods_out,
        "first_below_floor": first_below,
        "low_point": _summary(points, [])["low_point"],
    }


def _horizon_end(today: date, horizon_days: int) -> date:
    if horizon_days < 1 or horizon_days > MAX_HORIZON_DAYS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="horizon_days must be from 1 through 365",
        )
    return today + timedelta(days=horizon_days)


def _weekly_average(total: Decimal) -> Decimal:
    return (_as_decimal(total) * Decimal(7) / Decimal(LOOKBACK_DAYS)).quantize(Decimal("0.01"))


def _trailing_variable(
    db: Connection, account_id: int, today: date
) -> list[dict[str, Any]]:
    lookback_start = today - timedelta(days=LOOKBACK_DAYS)
    rows = db.execute(
        text(
            """
            SELECT c.name AS category, COALESCE(SUM(s.amount), 0) AS spent
            FROM ledger_splits s
            INNER JOIN ledger_entries e ON e.id = s.entry_id
            INNER JOIN categories c ON c.id = s.category_id
            WHERE e.account_id = :account_id
              AND e.status = 'cleared'
              AND e.scheduled_id IS NULL
              AND e.occurred_on >= :lookback_start
              AND e.occurred_on < :today
              AND s.amount > 0
            GROUP BY c.name
            ORDER BY c.name
            """
        ),
        {"account_id": account_id, "lookback_start": lookback_start, "today": today},
    ).mappings().all()
    found: list[dict[str, Any]] = []
    for row in rows:
        if not is_variable_category(row["category"]):
            continue
        weekly = _weekly_average(_as_decimal(row["spent"]))
        if weekly <= 0:
            continue
        found.append(
            {
                "category": row["category"],
                "weekly_average": _money(weekly),
                "lookback_days": LOOKBACK_DAYS,
            }
        )
    return found


def next_payday_date(db: Connection, account_id: int, today: date) -> date | None:
    """The next payroll or bonus date on or after today, within a year."""
    upcoming = [day for day in _paycheck_dates(db, account_id, today, today + timedelta(days=366)) if day >= today]
    return upcoming[0] if upcoming else None


def _paycheck_dates(db: Connection, account_id: int, today: date, end: date) -> list[date]:
    """Payroll and bonus dates from real planned ledger inflows plus unmaterialized payroll schedules.

    Non-payroll inflows (refunds, roommate shares, transfers) still raise the
    projected balance, without anchoring payday.
    """
    found: list[date] = []
    planned_rows = db.execute(
        text(
            """
            SELECT e.id, e.occurred_on, e.payee, e.memo, s.income_type,
                   sc.name AS scheduled_category,
                   COALESCE(
                       ARRAY_AGG(c.name) FILTER (WHERE c.name IS NOT NULL),
                       ARRAY[]::text[]
                   ) AS category_names
            FROM ledger_entries e
            LEFT JOIN scheduled s ON s.id = e.scheduled_id
            LEFT JOIN categories sc ON sc.id = s.category_id
            LEFT JOIN ledger_splits ls ON ls.entry_id = e.id
            LEFT JOIN categories c ON c.id = ls.category_id
            WHERE e.account_id = :account_id
              AND e.status = 'planned'
              AND e.amount > 0
              AND e.linked_entry_id IS NULL
              AND e.occurred_on BETWEEN :today AND :end
            GROUP BY e.id, e.occurred_on, e.payee, e.memo, s.income_type, sc.name
            """
        ),
        {"account_id": account_id, "today": today, "end": end},
    ).mappings().all()
    for row in planned_rows:
        names = [name for name in (row["category_names"] or []) if name]
        if row["scheduled_category"] and row["scheduled_category"] not in names:
            names.append(row["scheduled_category"])
        if counts_as_payday(row["income_type"], names, row["payee"], row.get("memo")):
            occurred = row["occurred_on"]
            found.append(occurred if isinstance(occurred, date) else date.fromisoformat(str(occurred)[:10]))

    for occ in preview_unmaterialized_occurrences(db, account_id, today, end):
        if _as_decimal(occ["amount"]) <= 0:
            continue
        names = [occ["category"]] if occ.get("category") else []
        if counts_as_payday(occ.get("income_type"), names, occ.get("payee"), occ.get("memo")):
            found.append(date.fromisoformat(str(occ["date"])))

    return sorted(set(found))


def _envelope_rows(db: Connection, account_id: int, today: date) -> list[dict[str, str]]:
    envelopes, _overspend = _category_activity(db, account_id, _month_start(today))
    rows = [
        {
            "category": envelope["category"],
            "assigned": envelope["assigned"],
            "remaining": envelope["remaining"],
            "spent": envelope["spent"],
        }
        for envelope in envelopes
    ]
    rows.sort(key=lambda row: row["category"])
    return rows


def _spent_envelope(envelope: dict[str, Any]) -> bool:
    assigned = _as_decimal(envelope["assigned"])
    if assigned <= 0:
        return True
    return _as_decimal(envelope["remaining"]) <= assigned * Decimal("0.10")


def _month_lows(points: list[dict[str, Any]]) -> list[dict[str, str]]:
    lows: dict[str, Decimal] = {}
    for point in points:
        month = str(point["date"])[:7]
        value = _as_decimal(point["projected"])
        if month not in lows or value < lows[month]:
            lows[month] = value
    return [{"month": month, "low": _money(lows[month])} for month in sorted(lows)]


def pattern_alerts(
    *,
    envelopes: list[dict[str, Any]],
    days_left: int,
    paychecks_left: int,
    ready_to_assign: Decimal,
    next_rent: Decimal | None,
    variable_spend: list[dict[str, Any]],
    month_lows: list[dict[str, Any]],
    floor: Decimal = CASH_FLOOR,
) -> list[dict[str, Any]]:
    """Cards that apply. Absent patterns are omitted. Nothing here is applied."""
    alerts: list[dict[str, Any]] = []
    funded = [row for row in envelopes if _as_decimal(row.get("assigned")) > 0]
    if funded and days_left > 0 and paychecks_left > 0 and all(_spent_envelope(row) for row in funded):
        alerts.append(
            {
                "id": "envelopes_spent",
                "days_left": days_left,
                "paychecks_left": paychecks_left,
            }
        )

    remaining_by_category = {
        str(row["category"]): _as_decimal(row.get("remaining")) for row in envelopes
    }
    weeks_left = Decimal(days_left) / Decimal(7)
    short_essentials: list[dict[str, str]] = []
    if weeks_left > 0:
        for row in variable_spend:
            weekly = _as_decimal(row["weekly_average"])
            if weekly <= 0:
                continue
            need = (weekly * weeks_left).quantize(Decimal("0.01"))
            funded_amount = max(Decimal("0"), remaining_by_category.get(str(row["category"]), Decimal("0")))
            gap = (need - funded_amount).quantize(Decimal("0.01"))
            if gap > 0:
                short_essentials.append(
                    {
                        "category": row["category"],
                        "weekly_average": _money(weekly),
                        "funded": _money(funded_amount),
                        "need": _money(need),
                        "gap": _money(gap),
                    }
                )
    if short_essentials:
        alerts.append({"id": "essentials_underfunded", "categories": short_essentials})

    assignable = _as_decimal(ready_to_assign)
    rent = _as_decimal(next_rent) if next_rent is not None else Decimal("0")
    if assignable > floor and rent > 0 and assignable <= rent:
        alerts.append(
            {
                "id": "rta_held_for_rent",
                "ready_to_assign": _money(assignable),
                "next_rent": _money(rent),
            }
        )

    short_months = [row for row in month_lows if _as_decimal(row["low"]) < floor]
    if short_months:
        first = short_months[0]
        alerts.append(
            {
                "id": "shortfall_month",
                "month": first["month"],
                "low": _money(first["low"]),
                "short_months": len(short_months),
            }
        )
    return alerts


def monthly_shortfalls(
    month_lows: list[dict[str, Any]],
    *,
    floor: Decimal = CASH_FLOOR,
) -> list[dict[str, str]]:
    """Shortfall is what it would take to put that month's low back on the floor."""
    rows: list[dict[str, str]] = []
    for row in month_lows:
        low = _as_decimal(row["low"])
        gap = max(Decimal("0"), _as_decimal(floor) - low).quantize(Decimal("0.01"))
        rows.append({"month": row["month"], "low": _money(low), "shortfall": _money(gap)})
    return rows


def _monthly_amount(amount: Decimal, cadence: str) -> Decimal:
    magnitude = abs(_as_decimal(amount))
    if cadence == "weekly":
        return (magnitude * Decimal(52) / Decimal(12)).quantize(Decimal("0.01"))
    if cadence == "every_2_weeks":
        return (magnitude * Decimal(26) / Decimal(12)).quantize(Decimal("0.01"))
    return magnitude.quantize(Decimal("0.01"))


def _category_key(name: str) -> str:
    return " ".join(str(name or "").strip().lower().split())


def rank_levers(levers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Largest monthly impact first. Every lever stays a suggestion."""
    ranked = sorted(
        levers,
        key=lambda row: (-_as_decimal(row["impact"]), str(row.get("payee") or row.get("category") or "")),
    )
    for row in ranked:
        row["applied"] = False
    return ranked


def _subscription_levers(db: Connection, account_id: int) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            """
            SELECT s.payee, s.amount, s.cadence, c.name AS category
            FROM scheduled s
            LEFT JOIN categories c ON c.id = s.category_id
            WHERE s.account_id = :account_id
              AND s.active = true
              AND s.archived_at IS NULL
              AND s.amount < 0
            """
        ),
        {"account_id": account_id},
    ).mappings().all()
    levers: list[dict[str, Any]] = []
    for row in rows:
        category = row["category"] or ""
        if _category_key(category) not in OPTIONAL_SUBSCRIPTION_CATEGORIES:
            continue
        levers.append(
            {
                "kind": "subscription",
                "category": category,
                "payee": row["payee"],
                "impact": _money(_monthly_amount(_as_decimal(row["amount"]), row["cadence"] or "monthly")),
                "note": "Optional. Not applied.",
                "applied": False,
            }
        )
    return levers


def _discretionary_levers(envelopes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    levers: list[dict[str, Any]] = []
    for row in envelopes:
        category = str(row["category"])
        key = _category_key(category)
        if key in BILL_CATEGORY_NAMES or key in VARIABLE_CATEGORY_NAMES or is_variable_category(category):
            continue
        remaining = _as_decimal(row.get("remaining"))
        if remaining <= 0:
            continue
        levers.append(
            {
                "kind": "discretionary",
                "category": category,
                "payee": category,
                "impact": _money(remaining),
                "note": "Envelope dollars you could release. Not applied.",
                "applied": False,
            }
        )
    return levers


def _hardship_levers(db: Connection, user_id: int, account_id: int) -> list[dict[str, Any]]:
    levers: list[dict[str, Any]] = []
    for debt in list_debts(db, user_id):
        if str(debt.get("type") or "") not in HARDSHIP_DEBT_TYPES:
            continue
        if debt.get("funding_account_id") not in (None, account_id):
            continue
        payment = _as_decimal(debt.get("minimum_payment"))
        if payment <= 0:
            continue
        levers.append(
            {
                "kind": "hardship",
                "category": "Debt",
                "payee": debt["name"],
                "impact": _money(payment),
                "note": "May qualify for hardship. Not applied.",
                "applied": False,
            }
        )
    return levers


def _days_left(today: date) -> int:
    last = monthrange(today.year, today.month)[1]
    return (date(today.year, today.month, last) - today).days


def _is_rent_category(name: str) -> bool:
    key = " ".join(str(name or "").strip().lower().split())
    return key in {"housing", "rent"} or key.startswith("rent")


def _next_rent(db: Connection, account_id: int, today: date) -> Decimal | None:
    rows = db.execute(
        text(
            """
            SELECT s.amount, s.cadence, s.day_of_month, s.next_date, c.name AS category
            FROM scheduled s
            LEFT JOIN categories c ON c.id = s.category_id
            WHERE s.account_id = :account_id
              AND s.active = true
              AND s.archived_at IS NULL
              AND s.amount < 0
            """
        ),
        {"account_id": account_id},
    ).mappings().all()
    horizon = today + timedelta(days=366)
    soonest: date | None = None
    amount: Decimal | None = None
    for row in rows:
        if not _is_rent_category(row["category"] or ""):
            continue
        coming = [day for day in _occurrence_dates(row, today, horizon) if day > today]
        if not coming:
            continue
        first = coming[0]
        if soonest is None or first < soonest:
            soonest = first
            amount = abs(_as_decimal(row["amount"]))
    return amount


def goal_gap(points: list[dict[str, Any]], *, floor: Decimal = CASH_FLOOR) -> dict[str, Any]:
    """Peak amount required to put every day back on the floor, and that date."""
    peak = Decimal("0")
    when: str | None = None
    for point in points:
        gap = _as_decimal(floor) - _as_decimal(point["projected"])
        if gap < peak:
            continue
        if gap == peak and (when is None or point["date"] >= when):
            continue
        if gap <= 0:
            continue
        peak = gap
        when = point["date"]
    return {
        "total_gap": _money(peak),
        "peak_gap": _money(peak),
        "peak_gap_date": when,
    }


def account_runway(
    db: Connection,
    user_id: int,
    account_id: int,
    *,
    horizon_days: int = DEFAULT_HORIZON_DAYS,
    step: str = "week",
    today: date | None = None,
    goal_date: date | None = None,
) -> dict[str, Any]:
    """Read-only cash walk. Does not insert, update, or delete."""
    require_owned_account(db, user_id, account_id)
    if step not in {"week", "pay_period"}:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="step must be week or pay_period",
        )
    today = today or business_today()
    if goal_date is not None:
        if goal_date < today:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="goal_date must be on or after today",
            )
        if (goal_date - today).days > MAX_HORIZON_DAYS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="goal_date cannot be more than 365 days ahead",
            )
        end = goal_date
        horizon_days = (goal_date - today).days
    else:
        end = _horizon_end(today, horizon_days)
    baseline = baseline_projection_points(db, account_id, today, end, today)
    variable = _trailing_variable(db, account_id, today)
    weekly_total = sum((_as_decimal(row["weekly_average"]) for row in variable), Decimal("0"))
    paydays = _paycheck_dates(db, account_id, today, end)
    used_step = step
    bounds: list[tuple[date, date]] | None
    if step == "pay_period":
        bounds = pay_period_bounds(today, end, paydays)
        if bounds is None:
            used_step = "week"
            bounds = period_bounds(today, end, 7)
    else:
        bounds = period_bounds(today, end, 7)
    floor = cash_floor_amount(db)
    walked = walk_periods(
        baseline,
        floor=floor,
        periods=bounds,
        weekly_variable=weekly_total,
    )
    starting = baseline[0]["projected"] if baseline else _money(0)
    days_left = _days_left(today)
    month_end = date(today.year, today.month, monthrange(today.year, today.month)[1])
    paychecks_left = sum(1 for day in paydays if today < day <= month_end)
    envelopes = _envelope_rows(db, account_id, today)
    payday = build_payday(db, user_id, account_id, today, through=end)
    alerts = pattern_alerts(
        envelopes=envelopes,
        days_left=days_left,
        paychecks_left=paychecks_left,
        ready_to_assign=ready_to_assign(db, account_id, _month_start(today), persist=False),
        next_rent=_next_rent(db, account_id, today),
        variable_spend=variable,
        month_lows=_month_lows(baseline),
        floor=floor,
    )
    return {
        "account_id": account_id,
        "as_of": today.isoformat(),
        "horizon_days": horizon_days,
        "through": end.isoformat(),
        "step": used_step,
        "cash_floor": _money(floor),
        "starting_balance": starting,
        "first_below_floor": walked["first_below_floor"],
        "low_point": walked["low_point"],
        "periods": walked["periods"],
        "variable_spend": variable,
        "envelopes": envelopes,
        "alerts": alerts,
        "months": monthly_shortfalls(_month_lows(baseline), floor=floor),
        "levers": rank_levers(
            _subscription_levers(db, account_id)
            + _discretionary_levers(envelopes)
            + _hardship_levers(db, user_id, account_id)
        ),
        "auto_apply": False,
        "goal": (
            {"date": goal_date.isoformat(), **goal_gap(baseline)}
            if goal_date is not None
            else None
        ),
        "payday": payday,
        "payday_dates": [day.isoformat() for day in paydays],
    }
