"""Processing reconcile. Dry-run unless apply=True.

Apply writes an audit row for each non-protected stale Processing row.
It does not clear, delete, or otherwise update ledger rows. Protected ids
are never written.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.domain.balance import PROCESSING_SQL, business_today, stale_processing_days
from app.domain.ledger import _write_audit

PROTECTED_PROCESSING_IDS = frozenset({15751, 4711, 4712, 4629, 15837, 15838})


def _as_decimal(value: object) -> Decimal:
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def _occurred(value: object) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def propose_processing_row(row: Any, *, today: date, stale_days: int) -> dict[str, Any]:
    occurred = _occurred(row["occurred_on"])
    age_days = (today - occurred).days
    protected = int(row["id"]) in PROTECTED_PROCESSING_IDS
    stale = age_days > stale_days
    if protected:
        action = "skip"
        proposed_status = "unchanged"
    elif stale:
        action = "flag_stale"
        proposed_status = "stale"
    else:
        action = "none"
        proposed_status = "processing"
    return {
        "id": int(row["id"]),
        "amount": str(_as_decimal(row["amount"])),
        "occurred_on": occurred.isoformat(),
        "payee": row.get("payee"),
        "age_days": age_days,
        "current_status": "processing",
        "proposed_status": proposed_status,
        "action": action,
        "protected": protected,
        "stale": stale,
    }


def reconcile_processing(
    db: Connection,
    account_id: int,
    *,
    apply: bool,
    today: date | None = None,
) -> dict[str, Any]:
    """List Processing rows and the status change each one would get.

    apply=False is the dry run and writes nothing. apply=True writes an audit
    row for each non-protected stale row and still does not update the ledger.
    """
    today = today or business_today()
    stale_days = stale_processing_days()
    rows = db.execute(
        text(
            f"""
            SELECT id, amount, occurred_on, payee, status, source, import_key, posted_on
            FROM ledger_entries
            WHERE account_id = :account_id
              AND {PROCESSING_SQL}
            ORDER BY occurred_on, id
            """
        ),
        {"account_id": account_id},
    ).mappings().all()
    proposals = [
        propose_processing_row(row, today=today, stale_days=stale_days) for row in rows
    ]
    applied: list[int] = []
    if apply:
        for proposal in proposals:
            if proposal["action"] != "flag_stale":
                continue
            if proposal["protected"] or proposal["id"] in PROTECTED_PROCESSING_IDS:
                continue
            _write_audit(
                db,
                None,
                "flag_stale_processing",
                int(proposal["id"]),
                {
                    "account_id": account_id,
                    "age_days": proposal["age_days"],
                    "proposed_status": proposal["proposed_status"],
                    "amount": proposal["amount"],
                    "occurred_on": proposal["occurred_on"],
                },
            )
            applied.append(int(proposal["id"]))
    return {
        "account_id": account_id,
        "dry_run": not apply,
        "stale_processing_days": stale_days,
        "as_of": today.isoformat(),
        "rows": proposals,
        "applied": applied,
        "skipped_protected": [row["id"] for row in proposals if row["protected"]],
    }
