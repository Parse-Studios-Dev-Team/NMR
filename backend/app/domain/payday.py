"""One payday for Home, Runway, Budget, and Export.

left_to_assign, cash_floor, next_dip, and ok_until_payday are computed here.
Next dip is the lowest projected balance from today through the next
``FORWARD_DIP_DAYS`` days, including both ends. Home, Scheduled, and Cash
flow read this one value. ``through`` still bounds ok-until-payday. A second
variable-spend shift is not applied.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy.engine import Connection

from app.config import get_settings
from app.domain.balance import business_today
from app.domain.egress_mask import ai_amount
from app.domain.budget_math import _month_start, ready_to_assign
from app.domain.floor import cash_floor_amount
from app.domain.projection import MAX_HORIZON_DAYS, baseline_projection_points, _money, next_dip_of
from app.utils.account_access import require_owned_account

# Home, Scheduled, and Cash flow share this window. It does not follow the month stepper.
FORWARD_DIP_DAYS = 45


def _lowest(points: list[dict[str, Any]]) -> dict[str, Any] | None:
    return next_dip_of(points)


def mask_payday(payday: dict[str, Any]) -> dict[str, Any]:
    """Customer ranges for an agent. Same money keys the runway mask already bands."""
    masked = dict(payday)
    for key in ("left_to_assign", "cash_floor"):
        if masked.get(key) is not None:
            masked[key] = ai_amount(masked[key])
    dip = masked.get("next_dip")
    if isinstance(dip, dict):
        dip = dict(dip)
        if dip.get("projected") is not None:
            dip["projected"] = ai_amount(dip["projected"])
        masked["next_dip"] = dip
    return masked


def build_payday(
    db: Connection,
    user_id: int,
    account_id: int,
    today: date | None = None,
    through: date | None = None,
) -> dict[str, Any]:
    require_owned_account(db, user_id, account_id)
    today = today or business_today()
    floor = cash_floor_amount(db)
    left = ready_to_assign(db, account_id, _month_start(today), persist=False)
    horizon = through or (today + timedelta(days=get_settings().projection_horizon_days))
    cap = today + timedelta(days=MAX_HORIZON_DAYS)
    if horizon > cap:
        horizon = cap
    if horizon < today:
        horizon = today
    # Include schedules that are not yet planned rows, same series as projection.
    points = baseline_projection_points(db, account_id, today, horizon, today)
    dip_end = today + timedelta(days=FORWARD_DIP_DAYS)
    if dip_end > cap:
        dip_end = cap
    dip_points = (
        points if dip_end == horizon else baseline_projection_points(db, account_id, today, dip_end, today)
    )
    # account_runway calls build_payday, and paycheck dates live on runway.
    from app.domain.runway import _paycheck_dates

    upcoming = [day for day in _paycheck_dates(db, account_id, today, horizon) if day > today]
    next_pay = upcoming[0] if upcoming else None
    until = (next_pay - timedelta(days=1)) if next_pay is not None else horizon
    scoped = [point for point in points if str(point["date"]) <= until.isoformat()]
    ok_low = _lowest(scoped)
    dip = next_dip_of(dip_points)
    ok = True if ok_low is None else Decimal(str(ok_low["projected"])) >= floor
    return {
        "left_to_assign": _money(left),
        "cash_floor": _money(floor),
        "next_dip": (
            {"date": str(dip["date"]), "projected": _money(dip["projected"])} if dip is not None else None
        ),
        "ok_until_payday": ok,
        "next_payday": next_pay.isoformat() if next_pay is not None else None,
    }
