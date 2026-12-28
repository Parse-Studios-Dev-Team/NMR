"""NMR-354 SIMPLE-cf presentation for the signed snapshot PDF.

Numbers come from the signed payload (available + optional cashflow/ledger).
This module does not compute a second balance.
"""

from __future__ import annotations

from calendar import monthrange
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

SAFETY_FLOOR = Decimal("50.00")
ZERO = Decimal("0.00")
CENTS = Decimal("0.01")
FLOOR_HOME = "NMR Home"
TRANSFER_CATEGORY = "transfer"
WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _as_decimal(value: object) -> Decimal:
    return Decimal(str(value)).quantize(CENTS)


def money(value: object) -> str:
    return str(_as_decimal(value))


def _parse_day(value: object) -> date | None:
    if value in (None, ""):
        return None
    if isinstance(value, date):
        return date(value.year, value.month, value.day)
    return date.fromisoformat(str(value)[:10])


def friendly_date(iso: object) -> str:
    day = _parse_day(iso)
    if day is None:
        return ""
    return f"{WEEKDAYS[day.weekday()]} {MONTHS[day.month - 1]} {day.day}"


def axis_date(iso: object) -> str:
    day = _parse_day(iso)
    if day is None:
        return ""
    return f"{MONTHS[day.month - 1]} {day.day}"


def month_end(day: date) -> date:
    return date(day.year, day.month, monthrange(day.year, day.month)[1])


def cashflow_window(
    as_of: date,
    date_from: date | None,
    date_to: date | None,
) -> tuple[date, date]:
    if date_from is not None and date_to is not None:
        start = date_from if date_from <= as_of else as_of
        end = date_to if date_to >= start else start
        return start, end
    return as_of, month_end(as_of)


def window_label(start: date, end: date) -> str:
    return f"{axis_date(start)}–{end.day if start.month == end.month else axis_date(end)}"


def range_chip(as_of: date, start: date, end: date) -> str:
    if start == as_of and end == month_end(as_of):
        return "Month"
    span = (end - start).days
    if span <= 3:
        return "3 days"
    if span <= 7:
        return "Week"
    if span <= 14:
        return "2 weeks"
    if span <= 31:
        return "Month"
    if span <= 92:
        return "Quarter"
    return "Year"


def safe_to_spend(lowest: object, floor: Decimal = SAFETY_FLOOR) -> Decimal:
    dip = _as_decimal(lowest)
    room = dip - floor
    return room if room > ZERO else ZERO


def path_dips_below_floor(lowest: object, floor: Decimal = SAFETY_FLOOR) -> bool:
    return _as_decimal(lowest) < floor


def _is_transfer_envelope(envelope: dict[str, Any]) -> bool:
    return str(envelope.get("category") or "").strip().casefold() == TRANSFER_CATEGORY


def remaining_envelopes(envelopes: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for envelope in envelopes or []:
        if _is_transfer_envelope(envelope):
            continue
        if _as_decimal(envelope.get("remaining", "0")) != ZERO:
            rows.append(envelope)
    return rows


def snapshot_envelopes(accounts: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for account in accounts or []:
        rows.extend(account.get("envelopes") or [])
    return remaining_envelopes(rows)


def household_available(accounts: list[dict[str, Any]] | None) -> Decimal:
    return sum((_as_decimal(account.get("available", ZERO)) for account in accounts or []), ZERO)


def next_dip_after_payee(upcoming: list[dict[str, Any]] | None, low_date: str | None) -> str | None:
    if not upcoming or not low_date:
        return None
    matches = [row for row in upcoming if str(row.get("date")) == low_date and row.get("payee")]
    if not matches:
        return None
    payee = str(matches[-1]["payee"]).strip()
    return payee.split()[0] if payee else None


def _low_point(points: list[dict[str, Any]], summary: dict[str, Any] | None) -> dict[str, Any] | None:
    if summary and summary.get("low_point"):
        return summary["low_point"]
    if not points:
        return None
    return min(points, key=lambda point: (_as_decimal(point["projected"]), point["date"]))


def reconstruct_cashflow(payload: dict[str, Any]) -> dict[str, Any]:
    accounts = list(payload.get("accounts") or [])
    account_ids = [row.get("id") for row in accounts if row.get("id") is not None]
    as_of = _parse_day(payload.get("as_of")) or date.today()
    start, end = cashflow_window(
        as_of,
        _parse_day(payload.get("date_from")),
        _parse_day(payload.get("date_to")),
    )
    opening = household_available(accounts)
    selected = set(account_ids)
    by_day: dict[date, Decimal] = {}
    upcoming: list[dict[str, Any]] = []
    for row in payload.get("ledger") or []:
        if selected and row.get("account_id") not in selected and row.get("account_id") is not None:
            continue
        day = _parse_day(row.get("occurred_on"))
        if day is None or day < start or day > end:
            continue
        amount = _as_decimal(row.get("amount", ZERO))
        by_day[day] = by_day.get(day, ZERO) + amount
        if day > as_of or (day == as_of and str(row.get("status") or "") == "planned"):
            upcoming.append(
                {
                    "account_id": row.get("account_id"),
                    "date": day.isoformat(),
                    "payee": row.get("payee") or "",
                    "amount": money(amount),
                    "projected": money(opening),
                }
            )
    points: list[dict[str, Any]] = []
    running = opening
    cursor = start
    while cursor <= end:
        if cursor == as_of:
            running = opening
        elif cursor > as_of:
            running += by_day.get(cursor, ZERO)
        points.append({"date": cursor.isoformat(), "projected": money(running)})
        cursor += timedelta(days=1)
    running = opening
    for row in upcoming:
        day = _parse_day(row["date"])
        if day is None or day < as_of:
            continue
        running += _as_decimal(row["amount"])
        row["projected"] = money(running)
    low = _low_point(points, None)
    return {
        "account_id": account_ids[0] if len(account_ids) == 1 else None,
        "account_ids": account_ids,
        "from": start.isoformat(),
        "to": end.isoformat(),
        "points": points,
        "upcoming": upcoming,
        "summary": {"low_point": low, "first_negative": None},
    }


def _cashflow_cover_ids(cashflow: dict[str, Any]) -> set[Any]:
    ids = cashflow.get("account_ids")
    if isinstance(ids, list) and ids:
        return {item for item in ids}
    account_id = cashflow.get("account_id")
    if account_id is not None:
        return {account_id}
    return set()


def _lift_cashflow(cashflow: dict[str, Any], extra: Decimal) -> dict[str, Any]:
    if extra == ZERO:
        return cashflow

    def lift_point(point: dict[str, Any] | None) -> dict[str, Any] | None:
        if not point:
            return point
        lifted = dict(point)
        if "projected" in lifted:
            lifted["projected"] = money(_as_decimal(lifted["projected"]) + extra)
        return lifted

    summary = cashflow.get("summary") if isinstance(cashflow.get("summary"), dict) else {}
    return {
        **cashflow,
        "points": [lift_point(point) or point for point in cashflow.get("points") or []],
        "upcoming": [lift_point(row) or row for row in cashflow.get("upcoming") or []],
        "summary": {
            **summary,
            "low_point": lift_point(summary.get("low_point")) if summary else None,
            "first_negative": lift_point(summary.get("first_negative")) if summary else None,
        },
    }


def _cashflow_from_payload(payload: dict[str, Any]) -> dict[str, Any]:
    accounts = list(payload.get("accounts") or [])
    stored = payload.get("cashflow")
    if isinstance(stored, dict) and stored.get("points"):
        selected_ids = {row.get("id") for row in accounts if row.get("id") is not None}
        covered = _cashflow_cover_ids(stored)
        if selected_ids and covered and not selected_ids <= covered:
            extra = sum(
                (
                    _as_decimal(row.get("available", ZERO))
                    for row in accounts
                    if row.get("id") not in covered
                ),
                ZERO,
            )
            return _lift_cashflow(stored, extra)
        return stored
    return reconstruct_cashflow(payload)


@dataclass(frozen=True)
class StoryChip:
    id: str
    label: str
    value: str
    detail: str
    accent: str


@dataclass(frozen=True)
class ExportPresentation:
    generated_at: str
    generated_by: str
    account_count: int
    as_of: str
    account_names: list[str]
    hero_account_name: str
    hero_account_type: str
    current_balance: Decimal
    safe_to_spend: Decimal
    dips_below_floor: bool
    direction: str
    range_chip: str
    window_label: str
    points: list[dict[str, Any]]
    start_point: dict[str, Any] | None
    low_point: dict[str, Any] | None
    chips: list[StoryChip]
    envelopes: list[dict[str, Any]]
    next_dip_callout: str
    checksum: str
    floor_line: dict[str, Any] | None = None


def presentation(payload: dict[str, Any]) -> ExportPresentation:
    accounts = list(payload.get("accounts") or [])
    account_names = [str(row.get("name") or "") for row in accounts if row.get("name")]
    as_of = _parse_day(payload.get("as_of")) or date.today()
    cashflow = _cashflow_from_payload(payload)
    points = list(cashflow.get("points") or [])
    start_iso = cashflow.get("from") or (points[0]["date"] if points else as_of.isoformat())
    end_iso = cashflow.get("to") or (points[-1]["date"] if points else as_of.isoformat())
    start = _parse_day(start_iso) or as_of
    end = _parse_day(end_iso) or as_of
    opening = household_available(accounts)
    low = _low_point(points, cashflow.get("summary") if isinstance(cashflow.get("summary"), dict) else None)
    payday = payload.get("payday") if isinstance(payload.get("payday"), dict) else None
    shared_dip = payday.get("next_dip") if isinstance(payday, dict) else None
    if isinstance(shared_dip, dict) and shared_dip.get("date") and shared_dip.get("projected") is not None:
        low = {"date": str(shared_dip["date"]), "projected": shared_dip["projected"]}
    lowest = _as_decimal(low["projected"]) if low else opening
    start_point = points[0] if points else {"date": as_of.isoformat(), "projected": money(opening)}
    after = next_dip_after_payee(cashflow.get("upcoming"), low["date"] if low else None)
    dip_detail = friendly_date(low["date"]) if low else ""
    if after and dip_detail:
        dip_detail = f"{dip_detail} · after {after}"
    floor_line = cashflow.get("floor_line") if isinstance(cashflow.get("floor_line"), dict) else None
    spend_floor = SAFETY_FLOOR
    if isinstance(floor_line, dict) and floor_line.get("safe_to_spend_floor") is not None:
        spend_floor = _as_decimal(floor_line["safe_to_spend_floor"])
    if isinstance(payday, dict) and payday.get("cash_floor") is not None:
        spend_floor = _as_decimal(payday["cash_floor"])
    chips = [
        StoryChip(
            id="start",
            label="START",
            value=money(start_point["projected"]),
            detail=friendly_date(start_point["date"]),
            accent="yellow",
        ),
        StoryChip(
            id="next-dip",
            label="NEXT DIP",
            value=money(low["projected"]) if low else "—",
            detail=dip_detail,
            accent="coral",
        ),
        StoryChip(
            id="floor",
            label="FLOOR",
            value=money(spend_floor),
            detail=FLOOR_HOME,
            accent="teal",
        ),
    ]
    generated_by = payload.get("generated_by") or {}
    single = accounts[0] if len(accounts) == 1 else {}
    return ExportPresentation(
        generated_at=str(payload.get("generated_at") or ""),
        generated_by=str(generated_by.get("username") or ""),
        account_count=len(payload.get("account_ids") or accounts),
        as_of=as_of.isoformat(),
        account_names=account_names,
        hero_account_name=str(single.get("name") or ""),
        hero_account_type=str(single.get("type") or ""),
        current_balance=opening,
        safe_to_spend=safe_to_spend(lowest, spend_floor),
        dips_below_floor=path_dips_below_floor(lowest, spend_floor),
        direction="Backward" if start < as_of else "Forward",
        range_chip=range_chip(as_of, start, end),
        window_label=window_label(start, end),
        points=points,
        start_point=start_point,
        low_point=low,
        chips=chips,
        envelopes=snapshot_envelopes(accounts),
        next_dip_callout=(
            f"{money(low['projected'])} · {friendly_date(low['date'])}" if low else "—"
        ),
        checksum=str(payload.get("checksum") or ""),
        floor_line=floor_line,
    )
