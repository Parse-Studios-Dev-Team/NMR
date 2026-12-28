"""Match statement lines to ledger rows and store the run.

A line matches one ledger row when the signed amount is exact, the payees
agree, and a date on the row is inside the -3/+8 day window. Ties stay
unmatched. Opening and closing are checked with available(). The ledger rows
are not changed. The run is stored so an owner can open it in the app.
"""

from __future__ import annotations

import csv
import io
import json
import re
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.domain.balance import available
from app.domain.scheduled import payees_agree
from app.models.statements import MAX_RECONCILE_MONEY
from app.utils.account_access import require_owned_account, user_owns_account

MAX_STATEMENT_LINES = 1000

CENTS = Decimal("0.01")
DAYS_BEFORE = 3
DAYS_AFTER = 8
_DATE = r"\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{2,4}"
_AMOUNT = r"\(?-?\$?-?\d[\d,]*\.\d{2}\)?"
_LINE = re.compile(rf"^(?P<date>{_DATE})\s+(?P<body>.*?)\s+(?P<amount>{_AMOUNT})\s*$")
_DATE_HEADERS = {"date", "posted", "posted date", "trans date", "transaction date"}
_AMOUNT_HEADERS = {"amount", "amt"}
_PAYEE_HEADERS = {"payee", "description", "name", "memo", "merchant"}


def _money(value: Decimal) -> str:
    return f"{value.quantize(CENTS):.2f}"


def _cents(value: object) -> Decimal:
    try:
        amount = Decimal(str(value))
    except InvalidOperation as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="amount is out of range") from exc
    if not amount.is_finite() or abs(amount) > MAX_RECONCILE_MONEY:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="amount is out of range")
    try:
        return amount.quantize(CENTS)
    except InvalidOperation as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="amount is out of range") from exc


def _as_date(value: object) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text_value = str(value).strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text_value):
        return date.fromisoformat(text_value)
    match = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{2,4})", text_value)
    if match is None:
        return None
    month, day, year = (int(part) for part in match.groups())
    if year < 100:
        year += 2000
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _parse_amount(raw: str) -> Decimal | None:
    text_value = raw.strip().replace("$", "").replace(",", "")
    negative = text_value.startswith("(") and text_value.endswith(")")
    if negative:
        text_value = text_value[1:-1]
    try:
        amount = Decimal(text_value)
    except InvalidOperation:
        return None
    if negative:
        amount = -amount
    if not amount.is_finite():
        return None
    return _cents(amount)


def _in_window(row_on: date, line_on: date) -> bool:
    return line_on - timedelta(days=DAYS_BEFORE) <= row_on <= line_on + timedelta(days=DAYS_AFTER)


def _parse_csv(statement: str) -> list[dict[str, Any]]:
    reader = csv.DictReader(io.StringIO(statement))
    if reader.fieldnames is None:
        return []
    fields = {name.strip().lower(): name for name in reader.fieldnames if name}
    date_key = next((fields[name] for name in _DATE_HEADERS if name in fields), None)
    amount_key = next((fields[name] for name in _AMOUNT_HEADERS if name in fields), None)
    payee_key = next((fields[name] for name in _PAYEE_HEADERS if name in fields), None)
    if date_key is None or amount_key is None or payee_key is None:
        return []
    found: list[dict[str, Any]] = []
    for row in reader:
        occurred = _as_date(row.get(date_key))
        amount = _parse_amount(str(row.get(amount_key) or ""))
        payee = str(row.get(payee_key) or "").strip()
        if occurred is None or amount is None or not payee:
            continue
        found.append({"date": occurred, "amount": amount, "payee": payee})
    return found


def _parse_text(statement: str) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for raw in statement.splitlines():
        line = raw.strip()
        if not line:
            continue
        match = _LINE.match(line)
        if match is None:
            continue
        occurred = _as_date(match.group("date"))
        amount = _parse_amount(match.group("amount"))
        payee = match.group("body").strip()
        if occurred is None or amount is None or not payee:
            continue
        found.append({"date": occurred, "amount": amount, "payee": payee})
    return found


def parse_statement(statement: str) -> list[dict[str, Any]]:
    stripped = statement.strip()
    if not stripped:
        return []
    first = stripped.splitlines()[0]
    header = first.lower()
    if "," in first and ("date" in header or "amount" in header):
        parsed = _parse_csv(statement)
        if parsed:
            return parsed
    return _parse_text(statement)


def _ledger_rows(db: Connection, account_id: int, period_start: date, period_end: date) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            """
            SELECT id, amount, occurred_on, posted_on, payee, status
            FROM ledger_entries
            WHERE account_id = :account_id
              AND status <> 'skipped'
              AND superseded_by IS NULL
              AND (
                (occurred_on >= :period_start AND occurred_on <= :period_end)
                OR (posted_on >= :period_start AND posted_on <= :period_end)
              )
            ORDER BY occurred_on, id
            """
        ),
        {"account_id": account_id, "period_start": period_start, "period_end": period_end},
    ).mappings().all()
    return [dict(row) for row in rows]


def _row_dates(row: dict[str, Any]) -> list[date]:
    found: list[date] = []
    for key in ("occurred_on", "posted_on"):
        value = _as_date(row.get(key))
        if value is not None:
            found.append(value)
    return found


def _distance(row: dict[str, Any], line_on: date) -> int | None:
    distances = [abs((item - line_on).days) for item in _row_dates(row) if _in_window(item, line_on)]
    if not distances:
        return None
    return min(distances)


def _check(statement_amount: Decimal, ledger_amount: Decimal) -> dict[str, Any]:
    return {
        "statement": _money(statement_amount),
        "ledger": _money(ledger_amount),
        "ok": statement_amount == ledger_amount,
    }


def reconcile_statement(
    db: Connection,
    user_id: int,
    account_id: int,
    *,
    period_start: date,
    period_end: date,
    opening_balance: Decimal,
    closing_balance: Decimal,
    statement: str,
) -> dict[str, Any]:
    require_owned_account(db, user_id, account_id)
    if period_start < date(1990, 1, 1) or period_end < period_start:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="date is out of range")
    lines = parse_statement(statement)
    if len(lines) > MAX_STATEMENT_LINES:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Too many statement lines")
    rows = _ledger_rows(db, account_id, period_start, period_end)
    used: set[int] = set()
    matched: list[dict[str, Any]] = []
    unmatched_statement: list[dict[str, str]] = []
    for line in lines:
        candidates: list[tuple[int, dict[str, Any]]] = []
        for row in rows:
            entry_id = int(row["id"])
            if entry_id in used:
                continue
            if _cents(row["amount"]) != _cents(line["amount"]):
                continue
            if not payees_agree(line["payee"], row.get("payee")):
                continue
            distance = _distance(row, line["date"])
            if distance is None:
                continue
            candidates.append((distance, row))
        candidates.sort(key=lambda item: (item[0], int(item[1]["id"])))
        chosen: dict[str, Any] | None = None
        if len(candidates) == 1:
            chosen = candidates[0][1]
        elif len(candidates) > 1 and candidates[0][0] < candidates[1][0]:
            chosen = candidates[0][1]
        if chosen is None:
            unmatched_statement.append(
                {
                    "handle": f"Line-{len(unmatched_statement) + 1}",
                    "date": line["date"].isoformat(),
                    "amount": _money(line["amount"]),
                    "payee": line["payee"],
                }
            )
            continue
        entry_id = int(chosen["id"])
        used.add(entry_id)
        matched.append({"entry_id": entry_id, "date": line["date"].isoformat(), "amount": _money(line["amount"])})
    unmatched_ledger = [
        {
            "handle": f"Ledger-{index}",
            "id": int(row["id"]),
            "date": _as_date(row["occurred_on"]).isoformat(),
            "amount": _money(_cents(row["amount"])),
            "payee": row["payee"],
            "status": row["status"],
        }
        for index, row in enumerate((item for item in rows if int(item["id"]) not in used), start=1)
    ]
    opening = _cents(opening_balance)
    closing = _cents(closing_balance)
    try:
        opening_as_of = period_start - timedelta(days=1)
    except OverflowError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="date is out of range") from exc
    ledger_open = available(db, account_id, opening_as_of).quantize(CENTS)
    ledger_close = available(db, account_id, period_end).quantize(CENTS)
    opening_check = _check(opening, ledger_open)
    closing_check = _check(closing, ledger_close)
    stored_lines = [
        {
            "handle": item["handle"],
            "side": "statement",
            "date": item["date"],
            "amount": item["amount"],
            "payee": item["payee"],
        }
        for item in unmatched_statement
    ] + [
        {
            "handle": item["handle"],
            "side": "ledger",
            "date": item["date"],
            "amount": item["amount"],
            "payee": item["payee"],
            "entry_id": item["id"],
        }
        for item in unmatched_ledger
    ]
    payload = {
        "matched_count": len(matched),
        "opening": opening_check,
        "closing": closing_check,
        "lines": stored_lines,
    }
    run_id = int(
        db.execute(
            text(
                """
                INSERT INTO statement_reconcile_runs (
                    account_id, user_id, period_start, period_end, payload
                )
                VALUES (
                    :account_id, :user_id, :period_start, :period_end, CAST(:payload AS jsonb)
                )
                RETURNING id
                """
            ),
            {
                "account_id": account_id,
                "user_id": user_id,
                "period_start": period_start,
                "period_end": period_end,
                "payload": json.dumps(payload),
            },
        ).scalar_one()
    )
    return {
        "run_id": run_id,
        "account_id": account_id,
        "period_start": period_start.isoformat(),
        "period_end": period_end.isoformat(),
        "matched_count": len(matched),
        "unmatched_statement": unmatched_statement,
        "unmatched_ledger": unmatched_ledger,
        "opening": opening_check,
        "closing": closing_check,
    }


def _run_body(row: Any) -> dict[str, Any]:
    payload = row["payload"]
    if isinstance(payload, str):
        payload = json.loads(payload)
    created = row["created_at"]
    return {
        "run_id": int(row["id"]),
        "account_id": int(row["account_id"]),
        "period_start": row["period_start"].isoformat(),
        "period_end": row["period_end"].isoformat(),
        "created_at": created.isoformat() if hasattr(created, "isoformat") else str(created),
        **payload,
    }


def latest_reconcile_run(db: Connection, user_id: int, account_id: int) -> dict[str, Any]:
    """Exact lines for the newest stored run. For the app, not the masked session."""
    require_owned_account(db, user_id, account_id)
    row = db.execute(
        text(
            """
            SELECT id, account_id, period_start, period_end, payload, created_at
            FROM statement_reconcile_runs
            WHERE account_id = :account_id
            ORDER BY id DESC
            LIMIT 1
            """
        ),
        {"account_id": account_id},
    ).mappings().fetchone()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Reconcile run not found")
    return _run_body(row)


def get_reconcile_run(db: Connection, user_id: int, run_id: int) -> dict[str, Any]:
    row = db.execute(
        text(
            """
            SELECT id, account_id, period_start, period_end, payload, created_at
            FROM statement_reconcile_runs
            WHERE id = :id
            """
        ),
        {"id": run_id},
    ).mappings().fetchone()
    if row is None or not user_owns_account(db, user_id, int(row["account_id"])):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Reconcile run not found")
    return _run_body(row)
