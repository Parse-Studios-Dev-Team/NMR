"""Safe to assign after the next rent payment. NMR-529.

The low is the minimum end-of-day projected balance from today through the
next rent date, including that date. An earlier dip inside that window wins
over the balance on the rent date when it is lower. A point after the rent
date is outside the window.

The series itself is the cash-flow projection (projected(), plus scheduled
occurrences that are not planned rows yet). This module does not walk the
ledger a second way.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.domain.balance import business_today
from app.domain.egress_mask import ai_amount, scrub_text
from app.domain.floor_line import chart_floor_line
from app.domain.projection import MAX_HORIZON_DAYS, baseline_projection_points
from app.domain.scheduled import _upcoming_next_date
from app.utils.account_access import require_owned_account

CENTS = Decimal("0.01")
ZERO = Decimal("0.00")
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _cents(value: object) -> Decimal:
    return Decimal(str(value)).quantize(CENTS)


def _money(value: Decimal) -> str:
    return f"{_cents(value):.2f}"


def _display_money(value: Decimal) -> str:
    amount = _cents(value)
    sign = "-" if amount < 0 else ""
    return f"{sign}${abs(amount):,.2f}"


def mon_d(day: date) -> str:
    return f"{_MONTHS[day.month - 1]} {day.day}"


def is_housing_rent(category: str | None, payee: str | None) -> bool:
    """Scheduled Housing, or a category or payee the books already call rent.

    A Housing payee does not have to say rent. The demo template's payee is
    Rent. An inflow is not rent; the caller drops non-negative amounts.
    """
    folded_category = (category or "").strip().casefold()
    folded_payee = (payee or "").strip().casefold()
    if folded_category in {"housing", "rent"} or "rent" in folded_category:
        return True
    return "rent" in folded_payee


def earliest_rent_on_or_after(rows: list[dict[str, Any]], today: date) -> date | None:
    dates: list[date] = []
    for row in rows:
        if row.get("active") is False or row.get("archived") is True:
            continue
        amount = _cents(row.get("amount") or 0)
        if amount >= ZERO:
            continue
        if not is_housing_rent(row.get("category"), row.get("payee")):
            continue
        next_on = row.get("next_on")
        if not isinstance(next_on, date) or next_on < today:
            continue
        dates.append(next_on)
    if not dates:
        return None
    return min(dates)


def end_of_next_month(today: date) -> date:
    year = today.year + (1 if today.month == 12 else 0)
    month = 1 if today.month == 12 else today.month + 1
    if month == 12:
        following = date(year + 1, 1, 1)
    else:
        following = date(year, month + 1, 1)
    return following - timedelta(days=1)


def _positive_available(envelopes: list[dict[str, Any]]) -> Decimal:
    total = ZERO
    for row in envelopes:
        if "available" in row and row["available"] is not None:
            raw = row["available"]
        else:
            raw = row.get("remaining") or 0
        amount = _cents(raw)
        if amount > ZERO:
            total += amount
    return total


def _label(basis: str, through: date) -> str:
    if basis == "rent":
        return f"Safe to assign (after rent {mon_d(through)})"
    if basis == "end_of_next_month":
        return "Safe to assign (through end of next month)"
    raise ValueError(f"unknown safe-to-assign basis: {basis}")


def held_for_next_rent(ready_to_assign: Decimal, safe_amount: Decimal) -> str:
    """Hold = ready to assign − safe to assign, floored at 0.

    Safe to assign already subtracts the cash floor, so that floor sits on
    top of this hold. NMR-533.
    """
    raw = _cents(ready_to_assign) - _cents(safe_amount)
    return _money(raw if raw > ZERO else ZERO)


def agent_hold_view(figure: dict[str, Any], hold: str) -> dict[str, Any]:
    """Safe-to-assign figure and hold for an agent.

    Customer deployments send dollar ranges. Personal NMR sends exact cents.
    """
    ranged = dict(figure)
    for key in ("amount", "envelopes", "floor", "next_rent"):
        if ranged.get(key) is not None:
            ranged[key] = ai_amount(ranged[key])
    low = ranged.get("low_point")
    if isinstance(low, dict):
        low = dict(low)
        if low.get("projected") is not None:
            low["projected"] = ai_amount(low["projected"])
        ranged["low_point"] = low
    if ranged.get("breakdown"):
        ranged["breakdown"] = scrub_text(ranged["breakdown"])
    ranged["held_for_next_rent"] = ai_amount(hold)
    return ranged


def safe_to_assign_figure(
    *,
    points: list[dict[str, Any]],
    through: date,
    basis: str,
    envelopes: list[dict[str, Any]],
    floor: Decimal,
    next_rent: Decimal | None = None,
) -> dict[str, Any]:
    """max(0, min(projected through ``through``) − positive envelopes − floor)."""
    through_iso = through.isoformat()
    window = [point for point in points if str(point.get("date") or "") <= through_iso]
    envelope_total = _positive_available(envelopes)
    floor_amount = _cents(floor)
    low_point: dict[str, str] | None = None
    if window:
        low = min(window, key=lambda point: (_cents(point["projected"]), str(point["date"])))
        low_amount = _cents(low["projected"])
        low_point = {"date": str(low["date"]), "projected": _money(low_amount)}
        raw = low_amount - envelope_total - floor_amount
    else:
        raw = ZERO
    amount = raw if raw > ZERO else ZERO
    if low_point is None:
        low_text = "Low point unavailable"
    else:
        low_text = (
            f"Low point {_display_money(_cents(low_point['projected']))} "
            f"on {mon_d(date.fromisoformat(low_point['date']))}"
        )
    breakdown = (
        f"{low_text}, minus envelopes {_display_money(envelope_total)}, "
        f"minus floor {_display_money(floor_amount)}"
    )
    figure = {
        "amount": _money(amount),
        "basis": basis,
        "through": through_iso,
        "label": _label(basis, through),
        "low_point": low_point,
        "envelopes": _money(envelope_total),
        "floor": _money(floor_amount),
        "breakdown": breakdown,
    }
    if next_rent is not None:
        figure["next_rent"] = _money(next_rent)
    return figure


def _as_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if value is None:
        return None
    return date.fromisoformat(str(value)[:10])


def _names_mark_rent(names: list[str | None], payee: str | None) -> bool:
    if any(is_housing_rent(name, None) for name in names if name):
        return True
    return is_housing_rent(None, payee)


def _planned_rent_rows(db: Connection, account_id: int, today: date) -> list[dict[str, Any]]:
    """Future planned rent outflows already on the ledger.

    A Housing row can sit inside the 30-day projection with no
    scheduled template of its own. The template's next occurrence may be a
    month later. The earlier ledger date is still the next rent. scheduled_id
    is not required.
    """
    rows = db.execute(
        text(
            """
            SELECT e.occurred_on, e.amount, e.payee,
                   string_agg(DISTINCT c.name, :sep) AS split_categories,
                   MAX(sc.name) AS scheduled_category
            FROM ledger_entries e
            LEFT JOIN ledger_splits s ON s.entry_id = e.id
            LEFT JOIN categories c ON c.id = s.category_id
            LEFT JOIN scheduled sch ON sch.id = e.scheduled_id
            LEFT JOIN categories sc ON sc.id = sch.category_id
            WHERE e.account_id = :account_id
              AND e.status = 'planned'
              AND e.amount < 0
              AND e.occurred_on >= :today
            GROUP BY e.id, e.occurred_on, e.amount, e.payee
            """
        ),
        {"account_id": account_id, "today": today, "sep": "\x1f"},
    ).mappings().all()
    found: list[dict[str, Any]] = []
    for row in rows:
        names = [row["scheduled_category"]]
        if row["split_categories"]:
            names.extend(str(row["split_categories"]).split("\x1f"))
        if not _names_mark_rent(names, row["payee"]):
            continue
        occurred = _as_date(row["occurred_on"])
        if occurred is None:
            continue
        found.append(
            {
                "category": next((name for name in names if name), None),
                "payee": row["payee"],
                "amount": row["amount"],
                "next_on": occurred,
                "active": True,
            }
        )
    return found


def _rent_rows(db: Connection, account_id: int, today: date) -> list[dict[str, Any]]:
    templates = db.execute(
        text(
            """
            SELECT s.id, s.account_id, s.payee, s.amount, s.cadence, s.day_of_month,
                   s.next_date, s.active, s.is_estimate, s.bank_payee_alias,
                   c.name AS category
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
    rows: list[dict[str, Any]] = []
    for template in templates:
        if not is_housing_rent(template["category"], template["payee"]):
            continue
        rows.append(
            {
                "category": template["category"],
                "payee": template["payee"],
                "amount": template["amount"],
                "next_on": _upcoming_next_date(db, template, today),
                "active": True,
            }
        )
    return rows


def _cash_floor(db: Connection, user_id: int, account_id: int, today: date) -> Decimal:
    line = chart_floor_line(db, user_id, account_id, today, today, today=today)
    points = line.get("points") or []
    if not points:
        return ZERO
    return _cents(points[0]["floor"])


def _viewed_rent_from(today: date, month: str | None) -> date:
    """Current month keeps today's next rent. A later month uses that month's rent."""
    if not month or len(str(month)) < 7:
        return today
    try:
        start = date(int(str(month)[:4]), int(str(month)[5:7]), 1)
    except ValueError:
        return today
    if start > today:
        return start
    return today


def account_safe_to_assign(
    db: Connection,
    user_id: int,
    account_id: int,
    envelopes: list[dict[str, Any]],
    today: date | None = None,
    month: str | None = None,
) -> dict[str, Any]:
    """Safe to assign for the budget screen. Reads the cash-flow series. Writes nothing."""
    require_owned_account(db, user_id, account_id)
    today = today or business_today()
    rent_from = _viewed_rent_from(today, month)
    rent_rows = _planned_rent_rows(db, account_id, rent_from) + _rent_rows(db, account_id, rent_from)
    rent_on = earliest_rent_on_or_after(rent_rows, rent_from)
    next_rent = _rent_due(rent_rows, rent_on)
    if rent_on is None:
        through = end_of_next_month(today)
        basis = "end_of_next_month"
    else:
        through = rent_on
        basis = "rent"
    horizon_end = today + timedelta(days=MAX_HORIZON_DAYS)
    series_end = through if through <= horizon_end else horizon_end
    if series_end < today:
        series_end = today
    points = baseline_projection_points(db, account_id, today, series_end, today)
    return safe_to_assign_figure(
        points=points,
        through=through if through <= horizon_end else series_end,
        basis=basis,
        envelopes=envelopes,
        floor=_cash_floor(db, user_id, account_id, today),
        next_rent=next_rent,
    )


def _rent_due(rows: list[dict[str, Any]], rent_on: date | None) -> Decimal | None:
    """One amount for the next rent date.

    A planned ledger row and the template that created it share a payee and a
    date. Counting both would double the rent. Two different payees on that
    date still add.
    """
    if rent_on is None:
        return None
    seen: set[str] = set()
    total = ZERO
    for row in rows:
        if row.get("next_on") != rent_on:
            continue
        payee = " ".join(str(row.get("payee") or "").split()).casefold()
        category = " ".join(str(row.get("category") or "").split()).casefold()
        key = payee or category or "rent"
        if key in seen:
            continue
        seen.add(key)
        total += abs(_cents(row["amount"]))
    if total <= ZERO:
        return None
    return total
