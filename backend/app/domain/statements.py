"""Statements are documents. They do not invent ledger rows or force available().

Reconciliation `available` walks forward from the statement document:

    available = ending_balance + sum(cleared rows with period date > period_end)

A cleared row's period date is `posted_on`, or `occurred_on` when `posted_on`
is null. Rows on or before `period_end` are already inside `ending_balance`.
They are returned as `in_period_cleared` and are not added again. Planned rows,
including Processing, are not part of this figure. `available()` in
`balance.py` still adds Processing through `as_of`, so a snapshot can be lower
than reconciliation `available` by those in-flight amounts.

`gap` is the statement ending minus the prior ending minus cleared rows whose
period date falls in this statement. Rows that post after `period_end` are
already on both the bank and the ledger, so they are not part of the gap.
With no prior statement, the recorded ending is the opening. Cleared rows
on or before that date sit inside the ending. They are not a gap and they
do not write a correction.
An opening balance is itself a statement (`import_key` ``opening``). It is
the prior document for the first real statement, and `available()` already
anchors on it. Expected is that ending plus cleared rows dated after the
as-of date through `period_end`. The gap is the statement ending minus that
expected figure. A non-zero gap writes one correction, the same way a later
statement does. A later statement still uses the prior statement. A non-zero
gap means an in-period cleared row is missing or entered twice. Fix the
rows; do not overwrite the statement number.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.domain.ledger import (
    CORRECTION_PAYEE,
    _as_decimal,
    _iso,
    create_entry,
    possible_duplicates,
    undo_correction,
)
from app.domain.money import MONEY_ABS_MAX, OVER_CAP
from app.utils.account_access import require_owned_account

ZERO = Decimal("0.00")
OPENING_IMPORT_KEY = "opening"
GAP_NOTE = "Gap is not zero. Fix ledger rows; do not overwrite the statement ending_balance."
# Period membership is the posting date. Rows with no posted_on stay on occurred_on.
_PERIOD_ON = "COALESCE(posted_on, occurred_on)"


def _serialize_statement(row: Any) -> dict[str, Any]:
    return {
        "id": row["id"],
        "account_id": row["account_id"],
        "period_end": _iso(row["period_end"]),
        "ending_balance": str(_as_decimal(row["ending_balance"])),
        "import_key": row["import_key"],
    }


def _serialize_entry(row: Any) -> dict[str, Any]:
    return {
        "id": row["id"],
        "amount": str(_as_decimal(row["amount"])),
        "occurred_on": _iso(row["occurred_on"]),
        "payee": row["payee"],
        "status": row["status"],
    }


def _serialize_preview_entry(row: Any) -> dict[str, Any]:
    payload = _serialize_entry(row)
    keys = row.keys() if hasattr(row, "keys") else ()
    payload["processing"] = bool(row["processing_flag"]) if "processing_flag" in keys else False
    return payload


def _prior_statement(
    db: Connection, account_id: int, period_end: date
) -> tuple[date, Decimal] | None:
    row = db.execute(
        text(
            """
            SELECT period_end, ending_balance
            FROM statements
            WHERE account_id = :account_id AND period_end < :period_end
            ORDER BY period_end DESC, id DESC
            LIMIT 1
            """
        ),
        {"account_id": account_id, "period_end": period_end},
    ).mappings().fetchone()
    if row is None:
        return None
    return row["period_end"], _as_decimal(row["ending_balance"])


def _in_period_sum(rows: list[Any]) -> Decimal:
    return sum((_as_decimal(row["amount"]) for row in rows), ZERO)


def _opening_row(db: Connection, account_id: int) -> Any:
    return db.execute(
        text(
            """
            SELECT id, period_end, ending_balance, import_key
            FROM statements
            WHERE account_id = :account_id AND import_key = :import_key
            """
        ),
        {"account_id": account_id, "import_key": OPENING_IMPORT_KEY},
    ).mappings().fetchone()


def _first_real_statement(db: Connection, account_id: int) -> Any:
    """Earliest statement that is not the opening document."""
    return db.execute(
        text(
            """
            SELECT id, period_end, ending_balance
            FROM statements
            WHERE account_id = :account_id
              AND import_key IS DISTINCT FROM :import_key
            ORDER BY period_end ASC, id ASC
            LIMIT 1
            """
        ),
        {"account_id": account_id, "import_key": OPENING_IMPORT_KEY},
    ).mappings().fetchone()


def _reject_opening_on_or_after_first_statement(db: Connection, account_id: int, as_of: date) -> None:
    first = _first_real_statement(db, account_id)
    if first is not None and as_of >= first["period_end"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Opening date must be before the first statement ({_iso(first['period_end'])}).",
        )


def _reject_statement_on_or_before_opening(
    db: Connection, account_id: int, period_end: date, import_key: str | None
) -> None:
    if import_key == OPENING_IMPORT_KEY:
        return
    opening = _opening_row(db, account_id)
    if opening is not None and period_end <= opening["period_end"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Statement date must be after the opening date ({_iso(opening['period_end'])}).",
        )


def _statement_gap(ending: Decimal, prior: tuple[date, Decimal] | None, in_period: list[Any]) -> Decimal:
    """Ending minus prior ending minus this period's cleared rows.

    A later cleared row is outside the statement, so it cannot widen the gap.
    With no prior statement, rows inside the first statement are already in
    the ending. They do not open a gap from an assumed balance of zero. An
    opening statement is that prior for the first real statement.
    """
    if prior is None:
        return ZERO
    return ending - prior[1] - _in_period_sum(in_period)


def record_statement(db: Connection, user_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    account_id = payload["account_id"]
    require_owned_account(db, user_id, account_id)
    period_end = payload["period_end"]
    ending_balance = _as_decimal(payload["ending_balance"])
    import_key = payload.get("import_key")
    _reject_statement_on_or_before_opening(db, account_id, period_end, import_key)
    existing = None
    if import_key:
        existing = db.execute(
            text(
                """
                SELECT id, account_id, period_end, ending_balance, import_key
                FROM statements
                WHERE account_id = :account_id AND import_key = :import_key
                """
            ),
            {"account_id": account_id, "import_key": import_key},
        ).mappings().fetchone()
    if existing is None:
        existing = db.execute(
            text(
                """
                SELECT id, account_id, period_end, ending_balance, import_key
                FROM statements
                WHERE account_id = :account_id AND period_end = :period_end
                """
            ),
            {"account_id": account_id, "period_end": period_end},
        ).mappings().fetchone()
    if existing:
        row = db.execute(
            text(
                """
                UPDATE statements
                SET period_end = :period_end,
                    ending_balance = :ending_balance,
                    import_key = :import_key
                WHERE id = :id
                RETURNING id, account_id, period_end, ending_balance, import_key
                """
            ),
            {
                "id": existing["id"],
                "period_end": period_end,
                "ending_balance": ending_balance,
                "import_key": existing["import_key"] if import_key is None else import_key,
            },
        ).mappings().one()
    else:
        row = db.execute(
            text(
                """
                INSERT INTO statements (account_id, period_end, ending_balance, import_key)
                VALUES (:account_id, :period_end, :ending_balance, :import_key)
                RETURNING id, account_id, period_end, ending_balance, import_key
                """
            ),
            {
                "account_id": account_id,
                "period_end": period_end,
                "ending_balance": ending_balance,
                "import_key": import_key,
            },
        ).mappings().one()
    _ensure_balance_correction(db, user_id, account_id, period_end, ending_balance)
    return _serialize_statement(row)


def _ensure_balance_correction(
    db: Connection,
    user_id: int,
    account_id: int,
    period_end: date,
    ending_balance: Decimal,
    *,
    replace: bool = False,
) -> None:
    """One cleared correction when the statement and the books differ.

    Re-recording a statement skips when a live correction for this period
    already holds this gap, so the same ending adds nothing and a changed
    ending still writes the delta. ``replace`` is the opening-edit path: the
    old rows were already voided by statement period, and the new gap is
    written even when it equals one of those amounts.
    """
    prior = _prior_statement(db, account_id, period_end)
    in_period = _period_rows(db, account_id, period_end, prior[0] if prior else None, "cleared", False)
    gap = _statement_gap(ending_balance, prior, in_period)
    if gap == ZERO:
        return
    if abs(gap) > MONEY_ABS_MAX:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=OVER_CAP)
    if not replace and _live_correction_holds_gap(db, account_id, period_end, gap):
        return
    create_entry(
        db,
        user_id,
        {
            "account_id": account_id,
            "amount": gap,
            "occurred_on": period_end,
            "posted_on": period_end,
            "payee": CORRECTION_PAYEE,
            "memo": CORRECTION_PAYEE,
            "status": "cleared",
        },
    )


def _live_correction_holds_gap(db: Connection, account_id: int, period_end: date, gap: Decimal) -> bool:
    """True when re-recording this statement would repeat a live correction.

    The rows considered are the live corrections for this statement period.
    A skipped row is not one of them. A different gap is still written, which
    is how a changed ending adds its delta. Opening edits do not use this:
    they void every live correction on the period, then write the new gap.
    """
    rows = db.execute(
        text(
            """
            SELECT amount
            FROM ledger_entries
            WHERE account_id = :account_id
              AND payee = :payee
              AND occurred_on = :period_end
              AND status = 'cleared'
              AND superseded_by IS NULL
            """
        ),
        {
            "account_id": account_id,
            "payee": CORRECTION_PAYEE,
            "period_end": period_end,
        },
    ).mappings().all()
    return any(_as_decimal(row["amount"]) == gap for row in rows)


def _void_statement_corrections(db: Connection, user_id: int, account_id: int, period_end: date) -> None:
    """Void every live correction on this statement period, whatever the amount."""
    rows = db.execute(
        text(
            """
            SELECT id
            FROM ledger_entries
            WHERE account_id = :account_id
              AND payee = :payee
              AND occurred_on = :period_end
              AND status = 'cleared'
              AND superseded_by IS NULL
            ORDER BY id
            """
        ),
        {
            "account_id": account_id,
            "payee": CORRECTION_PAYEE,
            "period_end": period_end,
        },
    ).mappings().all()
    for row in rows:
        undo_correction(db, user_id, int(row["id"]))


def _replace_first_statement_correction(db: Connection, user_id: int, account_id: int) -> None:
    """Drop the first real statement's corrections and write the gap from the opening."""
    first = _first_real_statement(db, account_id)
    if first is None:
        return
    _void_statement_corrections(db, user_id, account_id, first["period_end"])
    _ensure_balance_correction(
        db,
        user_id,
        account_id,
        first["period_end"],
        _as_decimal(first["ending_balance"]),
        replace=True,
    )


def _delete_opening_statement(db: Connection, account_id: int) -> None:
    db.execute(
        text(
            """
            UPDATE ledger_entries
            SET statement_id = NULL
            WHERE statement_id IN (
                SELECT id FROM statements
                WHERE account_id = :account_id AND import_key = :import_key
            )
            """
        ),
        {"account_id": account_id, "import_key": OPENING_IMPORT_KEY},
    )
    db.execute(
        text(
            """
            DELETE FROM statements
            WHERE account_id = :account_id AND import_key = :import_key
            """
        ),
        {"account_id": account_id, "import_key": OPENING_IMPORT_KEY},
    )


def save_opening_balance(
    db: Connection,
    user_id: int,
    account_id: int,
    amount: Decimal | None,
    as_of: date | None,
) -> None:
    """Write, replace, or remove the opening statement, then its first correction."""
    current = _opening_row(db, account_id)
    if amount is None and as_of is None:
        if current is None:
            return
        _delete_opening_statement(db, account_id)
        _replace_first_statement_correction(db, user_id, account_id)
        return
    if amount is None or as_of is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="opening_balance and opening_as_of must be sent together",
        )
    if (
        current is not None
        and current["period_end"] == as_of
        and _as_decimal(current["ending_balance"]) == amount
    ):
        return
    _reject_opening_on_or_after_first_statement(db, account_id, as_of)
    record_statement(
        db,
        user_id,
        {
            "account_id": account_id,
            "period_end": as_of,
            "ending_balance": amount,
            "import_key": OPENING_IMPORT_KEY,
        },
    )
    _replace_first_statement_correction(db, user_id, account_id)


def _period_rows(
    db: Connection,
    account_id: int,
    period_end: date,
    prior_end: date | None,
    status_value: str,
    after_statement: bool,
) -> list[Any]:
    clauses = ["account_id = :account_id", "status = :status", "superseded_by IS NULL"]
    params: dict[str, Any] = {
        "account_id": account_id,
        "status": status_value,
        "period_end": period_end,
    }
    if after_statement:
        clauses.append(f"{_PERIOD_ON} > :period_end")
    else:
        clauses.append(f"{_PERIOD_ON} <= :period_end")
        if prior_end is not None:
            clauses.append(f"{_PERIOD_ON} > :prior_end")
            params["prior_end"] = prior_end
    return db.execute(
        text(
            f"""
            SELECT id, amount, occurred_on, payee, status, processing_flag
            FROM ledger_entries
            WHERE {' AND '.join(clauses)}
            ORDER BY occurred_on, id
            """
        ),
        params,
    ).mappings().all()


def get_reconciliation(
    db: Connection,
    user_id: int,
    account_id: int,
    period_end: date,
) -> dict[str, Any]:
    require_owned_account(db, user_id, account_id)
    statement = db.execute(
        text(
            """
            SELECT id, account_id, period_end, ending_balance, import_key
            FROM statements
            WHERE account_id = :account_id AND period_end = :period_end
            """
        ),
        {"account_id": account_id, "period_end": period_end},
    ).mappings().fetchone()
    if statement is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Statement not found")
    prior = _prior_statement(db, account_id, period_end)
    prior_end = prior[0] if prior else None
    in_period = _period_rows(db, account_id, period_end, prior_end, "cleared", after_statement=False)
    planned = _period_rows(db, account_id, period_end, prior_end, "planned", after_statement=False)
    post = _period_rows(db, account_id, period_end, prior_end, "cleared", after_statement=True)
    post_sum = sum((_as_decimal(row["amount"]) for row in post), ZERO)
    ending = _as_decimal(statement["ending_balance"])
    recon_available = ending + post_sum
    gap = _statement_gap(ending, prior, in_period)
    payload = {
        "statement_id": statement["id"],
        "account_id": account_id,
        "period_end": _iso(period_end),
        "ending_balance": str(ending),
        "available": str(recon_available),
        "gap": str(gap),
        "in_period_cleared": [_serialize_entry(row) for row in in_period],
        "unmatched_planned": [_serialize_entry(row) for row in planned],
        "post_statement_cleared": [_serialize_entry(row) for row in post],
        "note": GAP_NOTE if gap != ZERO else None,
    }
    from app.domain.rag import suggest_uncategorized

    payload["category_suggestions"] = suggest_uncategorized(db, user_id, list(in_period) + list(post))
    return payload


def preview_reconciliation(
    db: Connection,
    user_id: int,
    account_id: int,
    period_end: date,
    ending_balance: Decimal,
) -> dict[str, Any]:
    """Same gap math as get_reconciliation, without writing the statement document."""
    require_owned_account(db, user_id, account_id)
    _reject_statement_on_or_before_opening(db, account_id, period_end, None)
    ending = _as_decimal(ending_balance)
    prior = _prior_statement(db, account_id, period_end)
    prior_end = prior[0] if prior else None
    in_period = _period_rows(db, account_id, period_end, prior_end, "cleared", after_statement=False)
    planned = _period_rows(db, account_id, period_end, prior_end, "planned", after_statement=False)
    post = _period_rows(db, account_id, period_end, prior_end, "cleared", after_statement=True)
    post_sum = sum((_as_decimal(row["amount"]) for row in post), ZERO)
    recon_available = ending + post_sum
    gap = _statement_gap(ending, prior, in_period)
    focus_ids = [int(row["id"]) for row in list(planned) + list(in_period)]
    return {
        "account_id": account_id,
        "period_end": _iso(period_end),
        "ending_balance": str(ending),
        "available": str(recon_available),
        "gap": str(gap),
        "unmatched_planned": [_serialize_preview_entry(row) for row in planned],
        "in_period_cleared": [_serialize_entry(row) for row in in_period],
        "likely_duplicates": possible_duplicates(db, account_id, focus_ids),
        "note": GAP_NOTE if gap != ZERO else None,
    }
