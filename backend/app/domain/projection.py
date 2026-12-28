"""Daily projection series. Every point is available() or projected().

Days before today are the cleared ledger, available(account, that day).
Today and later are projected(). A plan inside the window cannot move an
earlier day, and the same calendar day is one balance on every range.
Activity on a lookback lists those rows. The last row on a day shows that
day's chart point, which is available() or projected().
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import time
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.config import get_settings
from app.domain.balance import (
    ZERO,
    available,
    balance_before,
    business_today,
    forecast_counts,
    is_processing_row,
    is_stale_processing,
    latest_statement,
    projected,
    unposted_counts,
)
from app.domain.budget_math import (
    envelope_remaining,
    leftover_discretionary,
    unscheduled_leftover,
)
from app.auth.personal_deployment import personal_deployment
from app.domain.egress_mask import ai_amount
from app.domain.income_type import counts_as_payday
from app.domain.ledger import _as_decimal, _iso
from app.domain.scheduled import (
    materialize_account,
    preview_projection_retirements,
    preview_unmaterialized_occurrences,
    what_if_item_occurrences,
)
from app.utils.account_access import require_owned_account

MAX_HORIZON_DAYS = 365
APPLY_WINDOW_DAYS = 90
_SPOKEN_SENTENCES = 2
_NAME_PERIOD = re.compile(r"\b[A-Z][a-z]{0,3}\.")
_CENTS = re.compile(r"\d+\.\d{2}")
_DOT = "\u0001"


def _window(today: date, start: date | None, end: date | None) -> tuple[date, date]:
    horizon_end = today + timedelta(days=MAX_HORIZON_DAYS)
    if start is not None and start > horizon_end:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="from cannot be more than 365 days ahead",
        )
    if start is not None and start < today and (today - start).days > MAX_HORIZON_DAYS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="from cannot be more than 365 days ago",
        )
    from_date = start if start is not None else today
    if end is None:
        to_date = (
            today
            if start is not None and start < today
            else today + timedelta(days=get_settings().projection_horizon_days)
        )
    else:
        to_date = end
    # A year that starts next month runs past the cap. Shorten it instead of 400.
    if to_date > horizon_end:
        to_date = horizon_end
    if to_date < from_date:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="to must be on or after from")
    if end is not None and start is None and end < today:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="to must be on or after today")
    return from_date, to_date


def next_dip_of(points: list[dict[str, Any]]) -> dict[str, str] | None:
    """Lowest end-of-day balance in a window. The only next-dip calculation.

    The window's last day is included. An equal balance keeps the earlier date.
    """
    if not points:
        return None
    low = min(points, key=lambda point: (_as_decimal(point["projected"]), str(point["date"])))
    return {"date": str(low["date"]), "projected": str(low["projected"])}


def _on_or_after(date_iso: str | None, not_before: str | None) -> bool:
    if not date_iso or not not_before:
        return True
    return date_iso >= not_before


def _summary(
    points: list[dict[str, Any]],
    upcoming: list[dict[str, Any]],
    starting_balance: Any | None = None,
    starting_date: str | None = None,
    processing: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    # Inflow / outflow are the rows the series actually moves on. Upcoming
    # rows the forecast leaves out (marked ``_counted: False``) are listed
    # but not totalled, and future processing is totalled, so
    # opening + inflow + outflow lands on the last walked balance.
    inflow = ZERO
    outflow = ZERO
    for row in list(processing or []) + list(upcoming):
        if row.get("_counted") is False:
            continue
        amount = _as_decimal(row["amount"])
        if amount > ZERO:
            inflow += amount
        elif amount < ZERO:
            outflow += amount
    if starting_balance is not None:
        # One chronological walk. Processing and upcoming are separate lists,
        # so concatenating them would let a later processing row win first
        # negative over an earlier upcoming dip. Stable sort keeps same-day order.
        walk = sorted(
            list(processing or []) + list(upcoming),
            key=lambda row: row["date"] or "",
        )
        not_before = starting_date
        candidates: list[tuple[Any, str | None]] = []
        if _on_or_after(starting_date, not_before):
            candidates.append((_as_decimal(starting_balance), starting_date))
        for row in walk:
            if not _on_or_after(row["date"], not_before):
                continue
            candidates.append((_as_decimal(row["projected"]), row["date"]))
        for point in points:
            if not _on_or_after(point["date"], not_before):
                continue
            candidates.append((_as_decimal(point["projected"]), point["date"]))
        # NMR-495: the dip is an end-of-day point on the chart. Past-due
        # charges are already inside available, so this opening is that cash.
        plotted_points = [point for point in points if _on_or_after(point["date"], not_before)]
        dip = next_dip_of(plotted_points)
        if dip is None and candidates:
            low_value, low_date = min(candidates, key=lambda item: (item[0], item[1] or ""))
            dip = {"date": str(low_date), "projected": str(low_value)}
        first_negative = None
        if _as_decimal(starting_balance) < ZERO and _on_or_after(starting_date, not_before):
            first_negative = {
                "date": starting_date or (walk[0]["date"] if walk else points[0]["date"]),
                "projected": str(starting_balance),
            }
        else:
            for row in walk:
                if not _on_or_after(row["date"], not_before):
                    continue
                if _as_decimal(row["projected"]) < ZERO:
                    first_negative = {"date": row["date"], "projected": row["projected"]}
                    break
            if first_negative is None:
                for point in points:
                    if not _on_or_after(point["date"], not_before):
                        continue
                    if _as_decimal(point["projected"]) < ZERO:
                        first_negative = {"date": point["date"], "projected": point["projected"]}
                        break
        return {
            "low_point": dip,
            "first_negative": first_negative,
            "inflow": str(inflow),
            "outflow": str(outflow),
        }
    if not points:
        return {
            "low_point": None,
            "first_negative": None,
            "inflow": str(inflow),
            "outflow": str(outflow),
        }
    low = next_dip_of(points)
    first_negative = next(
        (point for point in points if _as_decimal(point["projected"]) < ZERO),
        None,
    )
    return {
        "low_point": {"date": low["date"], "projected": low["projected"]},
        "first_negative": (
            {"date": first_negative["date"], "projected": first_negative["projected"]}
            if first_negative
            else None
        ),
        "inflow": str(inflow),
        "outflow": str(outflow),
    }


def _is_bank_import(row: Any) -> bool:
    key = str(row.get("import_key") or "")
    return row.get("source") == "import" and bool(key) and not key.startswith("v1-")


def _document_on(row: Any) -> date:
    if _is_bank_import(row) and row.get("posted_on") is not None:
        return row["posted_on"]
    if row.get("activity_on") is not None:
        return row["activity_on"]
    return row["occurred_on"]


def _row_payday_fields(row: Any) -> dict[str, Any]:
    names = [name for name in (row.get("category_names") or []) if name]
    sched_cat = row.get("scheduled_category")
    if sched_cat and sched_cat not in names:
        names.append(sched_cat)
    category = names[0] if names else row.get("category")
    income_type = row.get("income_type")
    amount = _as_decimal(row["amount"])
    is_payday = bool(
        amount > ZERO
        and row.get("linked_entry_id") is None
        and counts_as_payday(income_type, names, row.get("payee"), row.get("memo"))
    )
    return {
        "category": category,
        "income_type": income_type,
        "is_payday": is_payday,
    }


def _activity_anchored_to_chart(rows: list[Any], points: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Walk each day's rows so the last row's after-balance is the chart point."""
    point_by_date = {str(point["date"]): _as_decimal(point["projected"]) for point in points}
    grouped: dict[str, list[Any]] = {}
    for row in rows:
        grouped.setdefault(_iso(_document_on(row)), []).append(row)
    upcoming: list[dict[str, Any]] = []
    for day in sorted(grouped):
        closing = point_by_date.get(day)
        if closing is None:
            continue
        built: list[dict[str, Any]] = []
        running = closing
        for row in reversed(grouped[day]):
            amount = _as_decimal(row["amount"])
            posted = row.get("posted_on")
            built.append(
                {
                    "account_id": row["account_id"],
                    "id": row.get("id"),
                    "date": day,
                    "payee": row["payee"],
                    "amount": str(amount),
                    "projected": _money(running),
                    "status": row.get("status"),
                    "scheduled_id": row.get("scheduled_id"),
                    "posted_on": _iso(posted) if posted else None,
                    **_row_payday_fields(row),
                }
            )
            running -= amount
        built.reverse()
        upcoming.extend(built)
    return upcoming


def _balance_points(
    db: Connection,
    account_id: int,
    from_date: date,
    end: date,
    today: date,
) -> list[dict[str, Any]]:
    """One series: cleared ledger before today, projected() from today on."""
    points: list[dict[str, Any]] = []
    cursor = from_date
    while cursor <= end:
        value = (
            available(db, account_id, cursor, today=today)
            if cursor < today
            else projected(db, account_id, cursor, today=today)
        )
        points.append({"date": cursor.isoformat(), "projected": str(value)})
        cursor += timedelta(days=1)
    return points


def _divide_lookback(
    rows: list[Any],
    walked: list[dict[str, Any]],
    today: date,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Past days are history. Today and later stay upcoming. Processing is its own list."""
    today_iso = today.isoformat()
    consumed: set[int] = set()
    processing: list[dict[str, Any]] = []
    for row in rows:
        if not is_processing_row(row, today):
            continue
        day = _iso(_document_on(row))
        amount = _as_decimal(row["amount"])
        projected: Any = "0.00"
        for index, item in enumerate(walked):
            if index in consumed:
                continue
            if (
                item["date"] == day
                and item["payee"] == row["payee"]
                and _as_decimal(item["amount"]) == amount
            ):
                projected = item["projected"]
                consumed.add(index)
                break
        processing.append(_processing_payload(row, projected, today))
    history: list[dict[str, Any]] = []
    upcoming: list[dict[str, Any]] = []
    for index, item in enumerate(walked):
        if index in consumed:
            continue
        if item["date"] < today_iso:
            history.append(item)
        else:
            upcoming.append(item)
    return history, upcoming, processing


# Long enough to confirm the preview on the page. Short enough that a copied token goes stale.
PREVIEW_TTL_SECONDS = 15 * 60


def accepted_projection_today(client_today: date | None) -> date:
    """History/upcoming uses the browser date when it is next to the business date.

    Screens send ``today`` from the browser calendar (``todayIso``). The server
    uses that date when it is ``business_today`` (``APP_TIMEZONE``, default
    America/Chicago) or one day either side, so midnight does not put the same
    row in ``history`` for one side and ``upcoming`` for the other. Any other
    date is ignored and the business date wins.
    """
    server_today = business_today()
    if client_today is None:
        return server_today
    if abs((client_today - server_today).days) <= 1:
        return client_today
    return server_today


def _preview_content_hash(
    account_id: int, through: date, would_retire: list[dict[str, Any]]
) -> str:
    payload = {
        "account_id": account_id,
        "to": through.isoformat(),
        "would_retire": sorted(
            (
                {
                    "id": int(row["id"]),
                    "payee": row.get("payee"),
                    "amount": row.get("amount"),
                    "occurred_on": row.get("occurred_on"),
                    "reason": row.get("reason"),
                }
                for row in would_retire
            ),
            key=lambda item: item["id"],
        ),
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def projection_preview_token(
    user_id: int,
    account_id: int,
    through: date,
    would_retire: list[dict[str, Any]],
) -> str:
    """HMAC over the user, the window, an expiry, and a hash of the preview."""
    expires = int(time.time()) + PREVIEW_TTL_SECONDS
    content = _preview_content_hash(account_id, through, would_retire)
    message = f"{user_id}:{account_id}:{through.isoformat()}:{expires}:{content}".encode()
    key = get_settings().secret_key.encode()
    signature = hmac.new(key, message, hashlib.sha256).hexdigest()
    return f"{expires}.{content}.{signature}"


def _preview_matches(
    token: str | None,
    user_id: int,
    account_id: int,
    through: date,
    would_retire: list[dict[str, Any]],
) -> bool:
    if not isinstance(token, str):
        return False
    parts = token.split(".")
    if len(parts) != 3:
        return False
    expires_text, content, signature = parts
    try:
        expires = int(expires_text)
    except ValueError:
        return False
    now = int(time.time())
    if expires < now or expires > now + PREVIEW_TTL_SECONDS:
        return False
    expected_content = _preview_content_hash(account_id, through, would_retire)
    if len(content) != len(expected_content) or not hmac.compare_digest(content, expected_content):
        return False
    message = f"{user_id}:{account_id}:{through.isoformat()}:{expires}:{expected_content}".encode()
    expected_signature = hmac.new(
        get_settings().secret_key.encode(), message, hashlib.sha256
    ).hexdigest()
    if len(signature) != len(expected_signature):
        return False
    return hmac.compare_digest(signature, expected_signature)


def _apply_through(today: date, through: date | None) -> date:
    if through is None:
        horizon_days = max(get_settings().projection_horizon_days, 31)
        return today + timedelta(days=horizon_days)
    if through < today:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="to must be today or later",
        )
    if (through - today).days > APPLY_WINDOW_DAYS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"to must be within {APPLY_WINDOW_DAYS} days",
        )
    return through


def _planned_payload(row: Any, projected_value: Any) -> dict[str, Any]:
    posted = row.get("posted_on")
    return {
        "account_id": row["account_id"],
        "id": row.get("id"),
        "date": _iso(row["occurred_on"]),
        "payee": row["payee"],
        "amount": str(_as_decimal(row["amount"])),
        "projected": str(projected_value),
        "status": row.get("status") or "planned",
        "scheduled_id": row.get("scheduled_id"),
        "posted_on": _iso(posted) if posted else None,
        **_row_payday_fields(row),
    }


def _processing_payload(row: Any, projected_value: Any, today: date) -> dict[str, Any]:
    payload = _planned_payload(row, projected_value)
    payload["stale"] = is_stale_processing(row, today)
    return payload


def account_projection(
    db: Connection,
    user_id: int,
    account_id: int,
    to: date | None = None,
    start: date | None = None,
    today: date | None = None,
    month: date | None = None,
) -> dict[str, Any]:
    require_owned_account(db, user_id, account_id)
    today = today or business_today()
    from_date, end = _window(today, start, to)
    lookback = from_date < today
    # Schedules past the 31-day materialize cap still move the year view. This does not write.
    unmaterialized = (
        preview_unmaterialized_occurrences(db, account_id, today, end)
        if end >= today
        else []
    )
    points = _shift_points(_balance_points(db, account_id, from_date, end, today), unmaterialized)
    projected_occurrences = [
        {
            "account_id": account_id,
            "date": row["date"],
            "payee": row["payee"],
            "amount": _money(row["amount"]),
            "scheduled_id": row.get("scheduled_id"),
            "category": row.get("category"),
            "income_type": row.get("income_type"),
            "is_payday": bool(
                _as_decimal(row["amount"]) > ZERO
                and counts_as_payday(
                    row.get("income_type"),
                    [row["category"]] if row.get("category") else [],
                    row.get("payee"),
                    row.get("memo"),
                )
            ),
            "status": "planned",
        }
        for row in unmaterialized
        if row["date"] >= from_date.isoformat()
    ]
    starting_balance = None
    history: list[dict[str, Any]] = []
    if lookback:
        _latest_id, latest_end, _latest_ending = latest_statement(db, account_id)
        rows = db.execute(
            text(
                """
                SELECT e.id, e.account_id, e.amount, e.occurred_on, e.posted_on, e.payee, e.memo, e.status,
                       e.scheduled_id, e.source, e.import_key, e.processing_flag, e.linked_entry_id,
                       s.income_type,
                       sc.name AS scheduled_category,
                       COALESCE(
                           ARRAY_AGG(c.name) FILTER (WHERE c.name IS NOT NULL),
                           ARRAY[]::text[]
                       ) AS category_names,
                       CASE
                         WHEN e.source = 'import'
                          AND e.import_key IS NOT NULL
                          AND e.import_key NOT LIKE 'v1-%'
                         THEN COALESCE(e.posted_on, e.occurred_on)
                         ELSE e.occurred_on
                       END AS activity_on
                FROM ledger_entries e
                LEFT JOIN scheduled s ON s.id = e.scheduled_id
                LEFT JOIN categories sc ON sc.id = s.category_id
                LEFT JOIN ledger_splits ls ON ls.entry_id = e.id
                LEFT JOIN categories c ON c.id = ls.category_id
                WHERE e.account_id = :account_id
                  AND e.status IN ('cleared', 'planned')
                  AND (
                    CAST(:latest_end AS date) IS NULL
                    OR (
                      e.source = 'import'
                      AND e.import_key IS NOT NULL
                      AND e.import_key NOT LIKE 'v1-%'
                    )
                    OR e.occurred_on > :latest_end
                  )
                  AND CASE
                    WHEN e.source = 'import'
                     AND e.import_key IS NOT NULL
                     AND e.import_key NOT LIKE 'v1-%'
                    THEN COALESCE(e.posted_on, e.occurred_on)
                    ELSE e.occurred_on
                  END BETWEEN :date_from AND :date_to
                GROUP BY e.id, e.account_id, e.amount, e.occurred_on, e.posted_on, e.payee, e.memo, e.status,
                         e.scheduled_id, e.source, e.import_key, e.processing_flag, e.linked_entry_id,
                         s.income_type, sc.name
                ORDER BY activity_on, e.amount DESC, e.id
                """
            ),
            {"account_id": account_id, "date_from": from_date, "date_to": end, "latest_end": latest_end},
        ).mappings().all()
        if end < today:
            window_total = sum((_as_decimal(row["amount"]) for row in rows), ZERO)
            starting = available(db, account_id, end, today=today) - window_total
        else:
            # The chart is available() / projected(), so a plan cannot shift history.
            # The list still includes later days in this window; they are upcoming.
            historical_rows = [row for row in rows if _document_on(row) <= today]
            window_total = sum((_as_decimal(row["amount"]) for row in historical_rows), ZERO)
            starting = available(db, account_id, today, today=today) - window_total
        walked = _activity_anchored_to_chart(rows, points)
        history, upcoming, processing = _divide_lookback(rows, walked, today)
        overdue = [item for item in history if item.get("status") == "planned"]
    else:
        planned_rows = db.execute(
            text(
                """
                SELECT e.id, e.account_id, e.amount, e.occurred_on, e.posted_on, e.payee, e.memo, e.status,
                       e.scheduled_id, e.source, e.import_key, e.processing_flag, e.linked_entry_id,
                       s.income_type,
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
                  AND e.occurred_on <= :upcoming_end
                GROUP BY e.id, e.account_id, e.amount, e.occurred_on, e.posted_on, e.payee, e.memo, e.status,
                         e.scheduled_id, e.source, e.import_key, e.processing_flag, e.linked_entry_id,
                         s.income_type, sc.name
                ORDER BY e.occurred_on, e.amount DESC, e.id
                """
            ),
            {"account_id": account_id, "upcoming_end": end},
        ).mappings().all()
        processing_rows: list[Any] = []
        overdue_rows: list[Any] = []
        upcoming_rows: list[Any] = []
        for row in planned_rows:
            if is_processing_row(row, today):
                processing_rows.append(row)
            elif row["occurred_on"] < today:
                overdue_rows.append(row)
            else:
                upcoming_rows.append(row)
        cash_now = available(db, account_id, today, today=today)
        # Later processing keeps its own date. Walking it before earlier
        # upcoming rows pulls that cash onto today.
        present_processing = [row for row in processing_rows if row["occurred_on"] <= today]
        future_processing = [row for row in processing_rows if row["occurred_on"] > today]
        # Stale inflows are listed and flagged. available() leaves an unflagged
        # stale import out. A credit with processing true still counts.
        # Stale outflows still count, so the replay includes them.
        present_counted = [
            row for row in present_processing if unposted_counts(row, today)
        ]
        present_omitted = [
            row for row in present_processing if not unposted_counts(row, today)
        ]
        overdue_counted_total = sum(
            (
                _as_decimal(row["amount"])
                for row in overdue_rows
                if unposted_counts(row, today)
            ),
            ZERO,
        )
        # Unposted charges through today are already inside available.
        # Do not open the chart below that cash (NMR-489 / NMR-495).
        starting_balance = cash_now
        present_processing_total = sum(
            (_as_decimal(row["amount"]) for row in present_counted),
            ZERO,
        )
        # Past due replays charges that available already holds, so the
        # sequence ends on available. Manual inflows are listed and do not
        # move it. Processing stays on its own list (NMR-482).
        overdue_running = cash_now - overdue_counted_total
        overdue = []
        for row in overdue_rows:
            if unposted_counts(row, today):
                overdue_running += _as_decimal(row["amount"])
            overdue.append(_planned_payload(row, overdue_running))
        # Processing is already inside available. Replay it from the cash
        # before those rows so the list's last after-balance is available.
        processing_running = cash_now - present_processing_total
        processing = []
        for row in present_counted:
            processing_running += _as_decimal(row["amount"])
            processing.append(_processing_payload(row, processing_running, today))
        for row in present_omitted:
            processing.append(_processing_payload(row, processing_running, today))
        running = cash_now
        future_ids = {row["id"] for row in future_processing}
        upcoming_ids = {row["id"] for row in upcoming_rows}
        upcoming = []
        for row in planned_rows:
            if row["id"] not in future_ids and row["id"] not in upcoming_ids:
                continue
            # Same rule as projected(): any planned row not yet posted and
            # not already inside available, either sign, any source.
            counted = forecast_counts(row, today)
            if counted:
                running += _as_decimal(row["amount"])
            if row["id"] in future_ids:
                processing.append(_processing_payload(row, running, today))
                continue
            payload = _planned_payload(row, running)
            payload["_counted"] = counted
            upcoming.append(payload)
        if from_date > today:
            upcoming = [row for row in upcoming if row["date"] >= from_date.isoformat()]
            starting_balance = None
            processing = []
            overdue = []
    # Rows already inside available stay on the Processing list. They must
    # not compete as the next dip. Future processing is not in available yet.
    dip_processing = [row for row in processing if row["date"] > today.isoformat()]
    summary = _summary(
        points,
        upcoming,
        starting_balance=starting_balance,
        starting_date=from_date.isoformat() if starting_balance is not None else None,
        processing=dip_processing,
    )
    for row in upcoming:
        row.pop("_counted", None)
    honesty_month = month or date(today.year, today.month, 1)
    leftover, highlight = unscheduled_leftover(db, account_id, honesty_month)
    summary["leftover_discretionary"] = str(
        leftover_discretionary(db, account_id, honesty_month)
    )
    summary["envelope_remaining"] = str(
        envelope_remaining(db, account_id, honesty_month)
    )
    summary["unscheduled_remaining"] = str(leftover)
    summary["unscheduled_highlight"] = highlight
    # The balance at the start of the window. Cash flow's Start and Budget's
    # Cash carried in both read balance_before on that first day.
    open_on = from_date - timedelta(days=1)
    opening = balance_before(db, account_id, from_date, today=today)
    summary["opening"] = str(opening)
    summary["opening_on"] = open_on.isoformat()
    return {
        "account_id": account_id,
        "today": today.isoformat(),
        "from": from_date.isoformat(),
        "to": end.isoformat(),
        "points": points,
        "processing": processing,
        "history": history,
        "upcoming": upcoming,
        "projected_occurrences": projected_occurrences,
        "overdue": overdue,
        "summary": summary,
    }


def apply_account_projection(
    db: Connection,
    user_id: int,
    account_id: int,
    dry_run: bool = True,
    through: date | None = None,
    preview_token: str | None = None,
) -> dict[str, Any]:
    """Retire fulfilled or inactive planned rows. dry_run reports them and writes nothing.

    A write names the same window the dry run previewed, and that window cannot
    run past APPLY_WINDOW_DAYS. The default (no ``through``) stays on the
    materialize horizon, which is already inside that cap.
    """
    require_owned_account(db, user_id, account_id)
    today = business_today()
    resolved = _apply_through(today, through)
    would_retire = preview_projection_retirements(db, account_id)
    if dry_run:
        return {
            "account_id": account_id,
            "dry_run": True,
            "to": resolved.isoformat(),
            "preview_token": projection_preview_token(
                user_id, account_id, resolved, would_retire
            ),
            "would_retire": would_retire,
        }
    if not _preview_matches(preview_token, user_id, account_id, resolved, would_retire):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Preview this apply before writing",
        )
    materialize_account(db, account_id, through=resolved, user_id=user_id)
    still = {
        int(row)
        for row in db.execute(
            text("SELECT id FROM ledger_entries WHERE account_id = :account_id"),
            {"account_id": account_id},
        ).scalars().all()
    }
    return {
        "account_id": account_id,
        "dry_run": False,
        "would_retire": [],
        "retired": [row for row in would_retire if row["id"] not in still],
    }


def _money(value: Any) -> str:
    return f"{_as_decimal(value).quantize(Decimal('0.01')):.2f}"


def baseline_projection_points(
    db: Connection,
    account_id: int,
    start: date,
    end: date,
    today: date,
) -> list[dict[str, Any]]:
    """Cash-flow series from ``start`` through ``end``, including schedules not yet planned.

    Daily balances are ``projected()`` (``available()`` before today). Occurrences
    ``preview_unmaterialized_occurrences`` would still insert are shifted on top,
    the same way ``forecast_what_if`` builds its baseline. This does not write.
    """
    points = _balance_points(db, account_id, start, end, today)
    scheduled = preview_unmaterialized_occurrences(db, account_id, today, end)
    return _shift_points(points, scheduled)


def _shift_points(
    points: list[dict[str, Any]],
    occurrences: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Add in-memory amounts onto an existing projected series. Writes nothing."""
    extra: dict[str, Any] = {}
    for row in occurrences:
        day = str(row["date"])
        extra[day] = extra.get(day, ZERO) + _as_decimal(row["amount"])
    running = ZERO
    shifted: list[dict[str, Any]] = []
    for point in points:
        running += extra.get(point["date"], ZERO)
        shifted.append(
            {
                "date": point["date"],
                "projected": _money(_as_decimal(point["projected"]) + running),
            }
        )
    return shifted


def spoken_sentences(text: str) -> list[str]:
    """Sentences in a spoken answer. A period in a name or in cents is not a break."""
    protected = _CENTS.sub(lambda match: match.group(0).replace(".", _DOT), text)
    protected = _NAME_PERIOD.sub(lambda match: match.group(0).replace(".", _DOT), protected)
    parts: list[str] = []
    for part in protected.split("."):
        cleaned = part.replace(_DOT, ".").strip()
        if cleaned:
            parts.append(cleaned)
    return parts


def _cap_sentences(text: str, limit: int = _SPOKEN_SENTENCES) -> str:
    """Keep at most ``limit`` sentences. Anything after that is dropped."""
    parts = spoken_sentences(text)
    if len(parts) <= limit:
        return text.strip()
    kept = [part if part.endswith(".") else f"{part}." for part in parts[:limit]]
    return " ".join(kept)


def _what_if_answer(
    horizon: date,
    baseline: str,
    what_if: str,
    low: dict[str, Any] | None,
    items: list[dict[str, Any]],
) -> str:
    """Two sentences for the AI. Payee names stay off this text.

    A customer deployment speaks dollar ranges. Personal NMR speaks exact cents.
    Exact cents remain on the structured fields the app shows either way.
    """
    pieces: list[str] = []
    for item in items:
        start = item.get("start")
        start_text = start.isoformat() if hasattr(start, "isoformat") else str(start)
        band = ai_amount(item["amount"])
        cadence = item.get("cadence") or "once"
        if cadence == "once":
            pieces.append(f"a one-time change of {band} on {start_text}")
        else:
            spoken = str(cadence).replace("_", " ")
            pieces.append(f"a {spoken} change of {band} starting {start_text}")
    listed = ", ".join(pieces) if pieces else "no change"
    low_date = low["date"] if low else horizon.isoformat()
    low_value = low["projected"] if low else what_if
    balance = ai_amount(baseline)
    changed = ai_amount(what_if)
    low_shown = ai_amount(low_value)
    if personal_deployment():
        spoken = (
            f"On {horizon.isoformat()} the projected balance is {balance}; "
            f"with {listed}, it is {changed}. "
            f"The lowest point is {low_shown} on {low_date}."
        )
    else:
        spoken = (
            f"On {horizon.isoformat()} the projected balance is in the {balance} range; "
            f"with {listed}, it is in the {changed} range. "
            f"The lowest point is in the {low_shown} range on {low_date}."
        )
    return _cap_sentences(spoken)


def forecast_what_if(
    db: Connection,
    user_id: int,
    account_id: int,
    horizon: date,
    items: list[dict[str, Any]],
    today: date | None = None,
) -> dict[str, Any]:
    """Baseline and what-if projected balances through horizon. Does not write.

    Saved schedules and the hypothetical items are expanded in memory with the
    same occurrence rules as scheduled templates, through horizon rather than
    the 31-day materialization cap. Balances still come from projected().
    """
    require_owned_account(db, user_id, account_id)
    today = today or business_today()
    if horizon < today:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="horizon_date must be on or after today",
        )
    if (horizon - today).days > MAX_HORIZON_DAYS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="horizon_date cannot be more than 365 days ahead",
        )
    baseline_points = baseline_projection_points(db, account_id, today, horizon, today)
    hypothetical = what_if_item_occurrences(items, today, horizon)
    what_if_points = _shift_points(baseline_points, hypothetical)
    low = _summary(what_if_points, [])["low_point"]
    baseline = baseline_points[-1]["projected"]
    what_if = what_if_points[-1]["projected"]
    return {
        "account_id": account_id,
        "horizon_date": horizon.isoformat(),
        "baseline_projected": baseline,
        "what_if_projected": what_if,
        "low_point": low,
        "answer": _what_if_answer(horizon, baseline, what_if, low, items),
    }
