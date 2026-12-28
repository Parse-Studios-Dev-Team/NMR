"""The only balance math in V2. HTTP, MCP, and UI must call these functions.

No statement: unanchored opening of zero. `period_end` is null in the snapshot;
the lower bound is unbounded-past so later cleared rows still count. An opening
statement (NMR-269) is the documented way to seed a real number.

`available` is bank-like: the latest statement with `period_end <= as_of`, plus
cleared after that document through `as_of`, plus unposted rows that still
count. With a statement, a cleared row counts when its post date
(`posted_on`, or `occurred_on` when that is empty) is after `period_end` and
on or before `as_of`. A debit already posted has left the account even when
`occurred_on` is still later. Every unposted outflow dated on or before today
counts, whether it was imported or typed in. A credit counts while it is still
Processing and has hit the account: `processing` true at any age, or a fresh
imported Processing row (`source=import`, real import_key, no `posted_on`,
not older than `STALE_PROCESSING_DAYS`, default 7). Hand-entered or scheduled
planned income counts once `occurred_on` is today or earlier (NMR-UI-040).
A future planned credit that is not processing stays out until it posts. An
old import whose `processing` flag is off stays out too, so a stuck deposit
does not inflate available. The stale
flag is display-only. When that credit posts, it leaves this unposted sum and
is counted once with the cleared rows. When the row is removed or the flag is
cleared and it is not a fresh import, it drops out.

`projected` is the forecast: available(today) plus every planned row that is
not yet posted (`posted_on` NULL or after today) and that available(today)
has not already counted, through `as_of`. That is any source and either sign,
so a typed-in paycheck dated tomorrow moves the forecast. A planned row with a
future `posted_on` is still planned. A past credit that is not processing stays
out of both numbers until it posts (see `forecast_counts`). Rows on or before
a statement's `period_end` stay inside that ending; they are not added again.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.config import get_settings

ZERO = Decimal("0.00")


def processing_sql(alias: str = "") -> str:
    """In-flight at the bank: planned, not posted, flagged or a real import.

    A hand-entered row qualifies when ``processing`` is true. An import with a
    real ``import_key`` qualifies without that flag. ``v1-`` copies do not.
    """
    prefix = f"{alias}." if alias else ""
    return f"""
    {prefix}status = 'planned'
    AND {prefix}posted_on IS NULL
    AND (
      {prefix}processing_flag IS TRUE
      OR (
        {prefix}source = 'import'
        AND {prefix}import_key IS NOT NULL
        AND {prefix}import_key NOT LIKE 'v1-%'
      )
    )
    """


PROCESSING_SQL = processing_sql()


def stale_processing_days() -> int:
    return get_settings().stale_processing_days


def fresh_processing_since(today: date, stale_days: int | None = None) -> date:
    """First occurred_on that is still young enough to count in available."""
    days = stale_processing_days() if stale_days is None else stale_days
    return today - timedelta(days=days)


def _occurred_on(row: Any) -> date | None:
    occurred = row.get("occurred_on")
    if occurred is None:
        return None
    if isinstance(occurred, datetime):
        return occurred.date()
    if isinstance(occurred, date):
        return occurred
    return date.fromisoformat(str(occurred)[:10])


def is_stale_processing(row: Any, today: date, stale_days: int | None = None) -> bool:
    """Processing strictly older than the stale window. Age equal to the window still counts."""
    if not is_processing_row(row, today):
        return False
    occurred = _occurred_on(row)
    if occurred is None:
        return False
    return occurred < fresh_processing_since(today, stale_days)


def is_import_processing_row(row: Any) -> bool:
    """Imported in-flight row. The processing flag is not part of this check."""
    key = str(row.get("import_key") or "")
    return (
        row.get("status", "planned") == "planned"
        and row.get("source") == "import"
        and bool(key)
        and not key.startswith("v1-")
        and row.get("posted_on") is None
    )


def due_planned_income(row: Any, today: date) -> bool:
    """Hand-entered or scheduled inflow whose due date has arrived.

    Bank imports keep the Processing / stale-window rule. A stuck imported
    deposit with the flag off must not start counting just because its date
    is in the past.
    """
    raw_amount = row.get("amount")
    if raw_amount is None:
        return False
    amount = _as_decimal(raw_amount)
    if amount <= 0:
        return False
    if row.get("status", "planned") != "planned" or row.get("posted_on") is not None:
        return False
    if row.get("source") == "import":
        return False
    occurred = _occurred_on(row)
    return occurred is not None and occurred <= today


def unposted_counts(row: Any, today: date, stale_days: int | None = None) -> bool:
    """Outflows count. Due planned income counts. A processing credit counts.

    ``processing`` true counts at any age (NMR-549). An imported Processing
    credit with the flag off counts only while it is inside the stale window.
    Any planned income dated today or earlier counts (NMR-UI-040).
    """
    amount = _as_decimal(row.get("amount"))
    if amount < 0:
        return row.get("status", "planned") == "planned" and row.get("posted_on") is None
    if row.get("status", "planned") != "planned" or row.get("posted_on") is not None:
        return False
    if due_planned_income(row, today):
        return True
    if not is_processing_row(row, today):
        return False
    if _processing_flag(row):
        return True
    return not is_stale_processing(row, today, stale_days)


def _posted_on(row: Any) -> date | None:
    posted = row.get("posted_on")
    if posted is None:
        return None
    if isinstance(posted, datetime):
        return posted.date()
    if isinstance(posted, date):
        return posted
    return date.fromisoformat(str(posted)[:10])


def forecast_counts(row: Any, today: date, stale_days: int | None = None) -> bool:
    """A planned row the forecast adds on top of available(today).

    Not yet posted (no ``posted_on``, or one after today), any source, either
    sign. Rows dated after today always count. A row dated today counts only
    when available(today) has not already counted it. Past-dated rows do not:
    unposted outflows and processing credits are already in available, and a
    past credit that is not processing waits until it posts. Mirrors
    ``_planned_not_in_available``.
    """
    if row.get("status", "planned") != "planned":
        return False
    posted = _posted_on(row)
    if posted is not None and posted <= today:
        return False
    occurred = _occurred_on(row)
    if occurred is None or occurred < today:
        return False
    if occurred > today:
        return True
    return not unposted_counts(row, today, stale_days)


def _processing_flag(row: Any) -> bool:
    """Stored flag. DB rows use ``processing_flag``; API-shaped dicts use ``processing``."""
    if "processing_flag" in row:
        return row["processing_flag"] is True
    return row.get("processing") is True


def is_processing_row(row: Any, today: date | None = None) -> bool:
    """In-flight at the bank: planned, no posted_on, flag or a real import key.

    Cleared rows and rows with ``posted_on`` are not Processing. A false flag
    does not remove an import-key row. A v1-migrate copy stays out unless the
    flag is set on a still-planned, unposted row. Hand-entered or scheduled
    planned income is Processing once ``occurred_on`` is on or before ``today``.
    """
    if row.get("status", "planned") != "planned" or row.get("posted_on") is not None:
        return False
    if _processing_flag(row):
        return True
    as_of = business_today() if today is None else today
    if due_planned_income(row, as_of):
        return True
    return is_import_processing_row(row)


@dataclass(frozen=True)
class BalanceSnapshot:
    available: Decimal
    projected: Decimal
    statement_id: int | None
    period_end: date | None
    ending_balance: Decimal
    as_of: date
    posted: Decimal | None = None


def business_today() -> date:
    return datetime.now(ZoneInfo(get_settings().app_timezone)).date()


def _as_decimal(value: object) -> Decimal:
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def latest_statement(
    db: Connection, account_id: int
) -> tuple[int | None, date | None, Decimal]:
    row = db.execute(
        text(
            """
            SELECT id, period_end, ending_balance
            FROM statements
            WHERE account_id = :account_id
            ORDER BY period_end DESC, id DESC
            LIMIT 1
            """
        ),
        {"account_id": account_id},
    ).mappings().fetchone()
    if row is None:
        return None, None, ZERO
    return int(row["id"]), row["period_end"], _as_decimal(row["ending_balance"])


def statement_as_of(
    db: Connection, account_id: int, as_of: date
) -> tuple[int | None, date | None, Decimal]:
    row = db.execute(
        text(
            """
            SELECT id, period_end, ending_balance
            FROM statements
            WHERE account_id = :account_id
              AND period_end <= :as_of
            ORDER BY period_end DESC, id DESC
            LIMIT 1
            """
        ),
        {"account_id": account_id, "as_of": as_of},
    ).mappings().fetchone()
    if row is None:
        return None, None, ZERO
    return int(row["id"]), row["period_end"], _as_decimal(row["ending_balance"])


def _unposted_counted(
    db: Connection, account_id: int, as_of: date, today: date
) -> Decimal:
    """Unposted outflows through the cutoff, plus processing credits.

    A credit with ``processing_flag`` counts at any age. An imported credit
    with the flag off counts only inside the stale window. Planned income
    dated on or before the cutoff counts. Same rule as ``unposted_counts``.
    """
    cutoff = min(as_of, today)
    total = db.execute(
        text(
            """
            SELECT COALESCE(SUM(amount), 0) AS total
            FROM ledger_entries
            WHERE account_id = :account_id
              AND status = 'planned'
              AND posted_on IS NULL
              AND occurred_on <= :cutoff
              AND (
                amount < 0
                OR (
                  amount > 0
                  AND (
                    (
                      COALESCE(source, 'manual') <> 'import'
                      AND occurred_on <= :cutoff
                    )
                    OR processing_flag IS TRUE
                    OR (
                      occurred_on >= :fresh_since
                      AND source = 'import'
                      AND import_key IS NOT NULL
                      AND import_key NOT LIKE 'v1-%'
                    )
                  )
                )
              )
            """
        ),
        {
            "account_id": account_id,
            "cutoff": cutoff,
            "fresh_since": fresh_processing_since(today),
        },
    ).scalar_one()
    return _as_decimal(total)


def _planned_not_in_available(
    db: Connection, account_id: int, as_of: date, today: date
) -> Decimal:
    """Planned, not-yet-posted rows that available(today) has not counted.

    Any source, either sign, dated after today through ``as_of``, plus rows
    dated today that available leaves out (a credit that is not processing,
    or a future ``posted_on``). Same rule as ``forecast_counts``.
    """
    if as_of < today:
        return ZERO
    total = db.execute(
        text(
            """
            SELECT COALESCE(SUM(amount), 0) AS total
            FROM ledger_entries
            WHERE account_id = :account_id
              AND status = 'planned'
              AND (posted_on IS NULL OR posted_on > :today)
              AND occurred_on >= :today
              AND occurred_on <= :as_of
              AND (
                occurred_on > :today
                OR posted_on IS NOT NULL
                OR (
                  amount > 0
                  AND occurred_on > :today
                  AND processing_flag IS NOT TRUE
                  AND NOT (
                    source = 'import'
                    AND import_key IS NOT NULL
                    AND import_key NOT LIKE 'v1-%'
                  )
                )
              )
            """
        ),
        {"account_id": account_id, "as_of": as_of, "today": today},
    ).scalar_one()
    return _as_decimal(total)


def available(
    db: Connection,
    account_id: int,
    as_of: date,
    today: date | None = None,
) -> Decimal:
    today = today or business_today()
    _statement_id, period_end, ending_balance = statement_as_of(db, account_id, as_of)
    if period_end is None:
        later_cleared = db.execute(
            text(
                """
                SELECT COALESCE(SUM(amount), 0) AS total
                FROM ledger_entries
                WHERE account_id = :account_id
                  AND status = 'cleared'
                  AND occurred_on <= :as_of
                """
            ),
            {"account_id": account_id, "as_of": as_of},
        ).scalar_one()
    else:
        later_cleared = db.execute(
            text(
                """
                SELECT COALESCE(SUM(amount), 0) AS total
                FROM ledger_entries
                WHERE account_id = :account_id
                  AND status = 'cleared'
                  AND COALESCE(posted_on, occurred_on) > :period_end
                  AND COALESCE(posted_on, occurred_on) <= :as_of
                """
            ),
            {"account_id": account_id, "period_end": period_end, "as_of": as_of},
        ).scalar_one()
    return (
        ending_balance
        + _as_decimal(later_cleared)
        + _unposted_counted(db, account_id, as_of, today)
    )


def projected(
    db: Connection,
    account_id: int,
    as_of: date,
    today: date | None = None,
) -> Decimal:
    today = today or business_today()
    return available(db, account_id, today, today=today) + _planned_not_in_available(
        db, account_id, as_of, today
    )


def balance_before(
    db: Connection,
    account_id: int,
    day: date,
    today: date | None = None,
) -> Decimal:
    """Balance on the day before `day`.

    Cash flow's month-start and Budget's cash carried in both read this.
    A day already behind today is available(); today and later are projected().
    """
    today = today or business_today()
    open_on = day - timedelta(days=1)
    if open_on < today:
        return available(db, account_id, open_on, today=today)
    return projected(db, account_id, open_on, today=today)


def snapshot(
    db: Connection,
    account_id: int,
    as_of: date,
    today: date | None = None,
) -> BalanceSnapshot:
    today = today or business_today()
    statement_id, period_end, ending_balance = statement_as_of(db, account_id, as_of)
    avail = available(db, account_id, as_of, today=today)
    unposted = _unposted_counted(db, account_id, as_of, today)
    return BalanceSnapshot(
        available=avail,
        projected=projected(db, account_id, as_of, today=today),
        statement_id=statement_id,
        period_end=period_end,
        ending_balance=ending_balance,
        as_of=as_of,
        posted=avail - unposted,
    )


def snapshot_payload(snap: BalanceSnapshot) -> dict[str, object]:
    return {
        "available": str(snap.available),
        "projected": str(snap.projected),
        "statement_id": snap.statement_id,
        "period_end": snap.period_end.isoformat() if snap.period_end else None,
        "ending_balance": str(snap.ending_balance),
        "as_of": snap.as_of.isoformat(),
        "posted": str(snap.posted if snap.posted is not None else snap.available),
    }
