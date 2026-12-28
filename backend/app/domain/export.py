"""NMR-281 signed export. One books payload, two artifacts, no live share.

Mechanism (locked): the owner generates a JSON or PDF snapshot and sends the
file. There is no share link, no extra viewer login, and no public registration.
Revocation is "do not send another export."

Numbers come from `available` / `projected` / `month_budget` — the same domain
functions as GET /api/snapshot and GET /api/envelopes. This module does not
compute a second balance.

Verify a later copy (unmodified):
1. Drop `checksum` and `signature` from the JSON object.
2. Canonicalize with `json.dumps(..., sort_keys=True, separators=(',', ':'))`.
3. SHA-256 hex of those UTF-8 bytes must equal `checksum`.
4. HMAC-SHA256 hex of those bytes, keyed with this instance's SECRET_KEY,
   must equal `signature`.

The outsider cannot write: the artifact is a file. There is no outsider HTTP.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.config import get_settings
from app.domain.balance import business_today, snapshot
from app.domain.budget_math import month_budget
from app.domain.export_layout import cashflow_window
from app.domain.floor_line import chart_floor_line
from app.domain.payday import build_payday
from app.domain.export_pdf import render_pdf as render_pdf
from app.domain.projection import account_projection, next_dip_of
from app.utils.account_access import apply_household_account_limit, require_owned_account

SIGNATURE_FIELDS = frozenset({"checksum", "signature"})


def _money(value: object) -> str:
    return str(Decimal(str(value)).quantize(Decimal("0.01")))


def _iso(value: date | datetime | None) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    return value.isoformat()


def _load_accounts(
    db: Connection, user_id: int, account_ids: list[int]
) -> list[dict[str, Any]]:
    if not account_ids:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="account_ids is required")
    seen: set[int] = set()
    ordered: list[int] = []
    for account_id in account_ids:
        if account_id in seen:
            continue
        seen.add(account_id)
        ordered.append(account_id)
    rows: list[dict[str, Any]] = []
    for account_id in ordered:
        require_owned_account(db, user_id, account_id)
        row = db.execute(
            text("SELECT id, name, type, active FROM accounts WHERE id = :account_id"),
            {"account_id": account_id},
        ).mappings().one()
        rows.append(dict(row))
    return rows


def build_books(
    db: Connection,
    user_id: int,
    account_ids: list[int],
    as_of: date,
) -> dict[str, Any]:
    """Household books for selected accounts. Same math as GET /api/snapshot."""
    accounts = []
    month = as_of.strftime("%Y-%m")
    for row in _load_accounts(db, user_id, account_ids):
        snap = snapshot(db, row["id"], as_of)
        budget = month_budget(db, user_id, row["id"], month, persist=False)
        accounts.append(
            {
                "id": int(row["id"]),
                "name": row["name"],
                "type": row["type"],
                "available": _money(snap.available),
                "projected": _money(snap.projected),
                "statement_period_end": _iso(snap.period_end),
                "statement_ending_balance": _money(snap.ending_balance),
                "ready_to_assign": budget["ready_to_assign"],
                "envelopes": budget["envelopes"],
            }
        )
    return {
        "as_of": as_of.isoformat(),
        "month": month,
        "account_ids": [row["id"] for row in accounts],
        "accounts": accounts,
    }


def household_snapshot(
    db: Connection,
    user_id: int,
    account_ids: list[int] | None,
    as_of: date | None,
) -> dict[str, Any]:
    day = as_of or business_today()
    if account_ids:
        ids = account_ids
    else:
        clauses = ["ua.user_id = :user_id"]
        params: dict[str, Any] = {"user_id": user_id}
        apply_household_account_limit(clauses, params, "a.id")
        rows = db.execute(
            text(
                f"""
                SELECT a.id
                FROM accounts a
                INNER JOIN user_accounts ua ON ua.account_id = a.id
                WHERE {' AND '.join(clauses)}
                ORDER BY a.id
                """
            ),
            params,
        ).scalars().all()
        ids = [int(item) for item in rows]
        if not ids:
            return {"as_of": day.isoformat(), "month": day.strftime("%Y-%m"), "account_ids": [], "accounts": []}
    return build_books(db, user_id, ids, day)


def _ledger_window(
    db: Connection,
    user_id: int,
    account_ids: list[int],
    date_from: date,
    date_to: date,
) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            """
            SELECT e.id, e.account_id, e.amount, e.occurred_on, e.posted_on,
                   e.payee, e.status
            FROM ledger_entries e
            INNER JOIN user_accounts ua ON ua.account_id = e.account_id
            WHERE ua.user_id = :user_id
              AND e.account_id = ANY(:account_ids)
              AND e.occurred_on >= :date_from
              AND e.occurred_on <= :date_to
              AND e.status <> 'skipped'
              AND e.superseded_by IS NULL
            ORDER BY e.occurred_on, e.id
            """
        ),
        {
            "user_id": user_id,
            "account_ids": account_ids,
            "date_from": date_from,
            "date_to": date_to,
        },
    ).mappings().all()
    return [
        {
            "id": int(row["id"]),
            "account_id": int(row["account_id"]),
            "amount": _money(row["amount"]),
            "occurred_on": row["occurred_on"].isoformat(),
            "posted_on": row["posted_on"].isoformat() if row["posted_on"] else None,
            "payee": row["payee"] or "",
            "status": row["status"],
        }
        for row in rows
    ]


def unsigned_payload(document: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in document.items() if key not in SIGNATURE_FIELDS}


def canonical_bytes(document: dict[str, Any]) -> bytes:
    return json.dumps(
        unsigned_payload(document),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")


def sign_export(document: dict[str, Any], secret: str | None = None) -> dict[str, Any]:
    raw = canonical_bytes(document)
    key = (secret or get_settings().secret_key).encode("utf-8")
    signed = dict(unsigned_payload(document))
    signed["checksum"] = hashlib.sha256(raw).hexdigest()
    signed["signature"] = hmac.new(key, raw, hashlib.sha256).hexdigest()
    return signed


def verify_signed_export(document: dict[str, Any], secret: str | None = None) -> bool:
    checksum = document.get("checksum")
    signature = document.get("signature")
    if not isinstance(checksum, str) or not isinstance(signature, str):
        return False
    expected = sign_export(document, secret=secret)
    return hmac.compare_digest(checksum, expected["checksum"]) and hmac.compare_digest(
        signature, expected["signature"]
    )


def build_signed_export(
    db: Connection,
    current_user: dict[str, Any],
    account_ids: list[int],
    as_of: date | None,
    date_from: date | None = None,
    date_to: date | None = None,
    generated_at: datetime | None = None,
) -> dict[str, Any]:
    day = as_of or business_today()
    if (date_from is None) ^ (date_to is None):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="date_from and date_to must be provided together",
        )
    if date_from is not None and date_to is not None and date_from > date_to:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="date_from must be on or before date_to")
    books = build_books(db, current_user["id"], account_ids, day)
    stamp = generated_at or datetime.now(UTC)
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=UTC)
    payload: dict[str, Any] = {
        "schema": "nmr.export.v1",
        "generated_at": stamp.isoformat(),
        "generated_by": {
            "id": int(current_user["id"]),
            "username": current_user["username"],
            "role": current_user["role"],
        },
        "account_ids": books["account_ids"],
        "as_of": books["as_of"],
        "month": books["month"],
        "date_from": date_from.isoformat() if date_from else None,
        "date_to": date_to.isoformat() if date_to else None,
        "accounts": books["accounts"],
        "ledger": (
            _ledger_window(db, current_user["id"], books["account_ids"], date_from, date_to)
            if date_from is not None and date_to is not None
            else []
        ),
        "cashflow": _export_cashflow(
            db,
            current_user["id"],
            books["account_ids"],
            day,
            date_from,
            date_to,
        )
        if books["account_ids"]
        else None,
    }
    if books["account_ids"]:
        _flow_start, flow_end = cashflow_window(day, date_from, date_to)
        payday = build_payday(
            db, int(current_user["id"]), int(books["account_ids"][0]), day, through=flow_end
        )
        dip = next_dip_of((payload.get("cashflow") or {}).get("points") or [])
        if dip is not None:
            payday = {**payday, "next_dip": dip}
        payload["payday"] = payday
    else:
        payload["payday"] = None
    return sign_export(payload)


def _merge_cashflow_series(bodies: list[dict[str, Any]]) -> dict[str, Any]:
    """Sum same-day projected points across selected books. One household path."""
    if len(bodies) == 1:
        return bodies[0]
    by_date: dict[str, Decimal] = {}
    upcoming: list[dict[str, Any]] = []
    first_negative: dict[str, Any] | None = None
    for body in bodies:
        for point in body.get("points") or []:
            day = str(point["date"])
            by_date[day] = by_date.get(day, Decimal("0.00")) + Decimal(str(point["projected"]))
        upcoming.extend(body.get("upcoming") or [])
    points = [{"date": day, "projected": _money(by_date[day])} for day in sorted(by_date)]
    upcoming.sort(key=lambda row: (str(row.get("date") or ""), str(row.get("payee") or "")))
    low = next_dip_of(points)
    for point in points:
        if Decimal(str(point["projected"])) < Decimal("0.00"):
            first_negative = point
            break
    return {
        "from": bodies[0]["from"],
        "to": bodies[0]["to"],
        "points": points,
        "upcoming": upcoming,
        "summary": {
            "low_point": low,
            "first_negative": first_negative,
        },
    }


def _export_cashflow(
    db: Connection,
    user_id: int,
    account_ids: list[int],
    as_of: date,
    date_from: date | None,
    date_to: date | None,
) -> dict[str, Any]:
    """Home Style E series for the PDF window. Same `account_projection` as GET /api/projection."""
    start, end = cashflow_window(as_of, date_from, date_to)
    bodies = [
        account_projection(db, user_id, account_id, start=start, to=end, today=as_of)
        for account_id in account_ids
    ]
    merged = _merge_cashflow_series(bodies)
    summary = merged.get("summary") or {}
    floor_line = None
    if len(account_ids) == 1:
        floor_line = chart_floor_line(db, user_id, account_ids[0], start, end, today=as_of)
    return {
        "account_id": account_ids[0] if len(account_ids) == 1 else None,
        "account_ids": account_ids,
        "from": merged["from"],
        "to": merged["to"],
        "points": merged["points"],
        "upcoming": merged.get("upcoming") or [],
        "summary": {
            "low_point": summary.get("low_point"),
            "first_negative": summary.get("first_negative"),
            "safe_to_spend_floor": None if floor_line is None else floor_line["safe_to_spend_floor"],
        },
        "floor_line": floor_line,
    }
