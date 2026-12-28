"""Match or skip one scheduled occurrence. Neither path deletes a ledger row.

A match copies the bank amount and date onto the planned occurrence and marks
that occurrence cleared. The bank row stays, with status ``skipped`` and
``superseded_by`` pointing at the occurrence, so it no longer counts and the
ledger list shows one row. A skip marks that one planned row ``skipped``.
The resolution row keeps the original date, so materialize and the daily
sweep do not insert it again. Unskip restores a skip. A matched date stays
matched.
"""

from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.domain.balance import snapshot, snapshot_payload
from app.domain.ledger import _as_decimal, _owned_entry, _write_audit
from app.utils.account_access import user_owns_account

OTHER_SIDE = "The other side of this transfer is on an account you cannot change."
UNRECONCILE_FIRST = "Unreconcile this statement before matching the row."
TRANSFER_LEG = "A transfer leg cannot be matched."
POSTED_ON_REQUIRED = "The bank row needs a posted_on date."
OUTSIDE_TOLERANCE = "That bank row is outside the amount and date tolerance."
OVERRIDE_HINT = " Pass override to match it anyway."
# A confirmed match may move a few days and a quarter of the planned amount.
# Under $100 the gap must also be at most $10 and the actual at least half the plan.
# Boundaries are inclusive. Anything wider needs an explicit override, and a
# no-delete caller cannot override. That caller is measured against the
# template amount, not an edited occurrence.
MATCH_DATE_DAYS = 7
MATCH_AMOUNT_RATIO = Decimal("0.25")
MATCH_SMALL_CEILING = Decimal("100.00")
MATCH_SMALL_ABS = Decimal("10.00")
MATCH_SMALL_FLOOR = Decimal("0.50")


def occurrence_resolved(db: Connection, scheduled_id: int, occurred_on: date) -> bool:
    """True when this planned date was skipped or matched and must not be reinserted."""
    found = db.execute(
        text(
            """
            SELECT 1
            FROM scheduled_occurrence_resolutions
            WHERE scheduled_id = :scheduled_id AND occurred_on = :occurred_on
            """
        ),
        {"scheduled_id": scheduled_id, "occurred_on": occurred_on},
    ).first()
    return found is not None


def match_occurrence(
    db: Connection,
    user_id: int,
    entry_id: int,
    bank_entry_id: int,
    *,
    override: bool = False,
) -> dict[str, Any]:
    """The occurrence becomes the cleared bank item. The bank row is kept and stops counting."""
    if entry_id == bank_entry_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Pick the occurrence and the bank row")
    occurrence = _owned_entry(db, user_id, entry_id)
    bank = _owned_entry(db, user_id, bank_entry_id)
    if int(occurrence["account_id"]) != int(bank["account_id"]):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The bank row has to be on the same account",
        )
    template = _live_template(db, user_id, occurrence)
    bank_flags = _entry_flags(db, int(bank["id"]))
    if bank_flags["superseded_by"] == int(occurrence["id"]) and occurrence["status"] == "cleared":
        return _result(db, "matched", occurrence, template["id"], bank_entry_id=int(bank["id"]))
    if occurrence["status"] != "planned":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only a planned occurrence can be matched",
        )
    if bank["scheduled_id"] is not None or bank["status"] not in {"planned", "cleared"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Match a bank row that is not itself a scheduled occurrence",
        )
    if _statement_locked(db, int(bank["id"])) or _statement_locked(db, int(occurrence["id"])):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=UNRECONCILE_FIRST)
    if occurrence["linked_entry_id"] is not None or bank["linked_entry_id"] is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=TRANSFER_LEG)
    amount = _as_decimal(bank["amount"])
    planned_amount = _as_decimal(occurrence["amount"])
    if not _same_sign(planned_amount, amount):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Amount signs have to match")
    if _as_date(bank["posted_on"]) is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=POSTED_ON_REQUIRED,
        )
    occurred_on = _dated(bank["occurred_on"], "The bank row needs an occurred_on date.")
    posted_on = _dated(bank["posted_on"], POSTED_ON_REQUIRED)
    original = _dated(occurrence["occurred_on"], "The occurrence needs an occurred_on date.")
    tolerance_amount = planned_amount
    if _deletes_denied(db, user_id):
        if template["anchor_amount"] is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This schedule has no owner-set amount, so it cannot be matched.",
            )
        tolerance_amount = _as_decimal(template["anchor_amount"])
    if not _within_match_tolerance(tolerance_amount, original, amount, occurred_on):
        _refuse_outside_tolerance(db, user_id, override)
    _require_counterpart_owned(db, user_id, occurrence)
    clash = db.execute(
        text(
            """
            SELECT id
            FROM ledger_entries
            WHERE scheduled_id = :scheduled_id
              AND occurred_on = :occurred_on
              AND id <> :entry_id
            """
        ),
        {
            "scheduled_id": int(template["id"]),
            "occurred_on": occurred_on,
            "entry_id": int(occurrence["id"]),
        },
    ).scalar()
    if clash is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="That date already has an occurrence for this schedule",
        )
    prior = {
        "occurrence": _capture(db, int(occurrence["id"])),
        "bank": _capture(db, int(bank["id"])),
    }
    db.execute(
        text(
            """
            UPDATE ledger_entries
            SET amount = :amount,
                occurred_on = :occurred_on,
                posted_on = :posted_on,
                status = 'cleared',
                processing_flag = false
            WHERE id = :entry_id
            """
        ),
        {
            "amount": amount,
            "occurred_on": occurred_on,
            "posted_on": posted_on,
            "entry_id": int(occurrence["id"]),
        },
    )
    _retarget_splits(db, int(occurrence["id"]), amount)
    _retarget_counterpart(db, occurrence, amount, occurred_on, posted_on)
    db.execute(
        text(
            """
            UPDATE ledger_entries
            SET status = 'skipped', superseded_by = :occurrence_id
            WHERE id = :bank_id
            """
        ),
        {"occurrence_id": int(occurrence["id"]), "bank_id": int(bank["id"])},
    )
    _remember(
        db,
        scheduled_id=int(template["id"]),
        occurred_on=original,
        action="matched",
        entry_id=int(occurrence["id"]),
        bank_entry_id=int(bank["id"]),
        user_id=user_id,
        prior_state=prior,
    )
    _write_audit(
        db,
        user_id,
        "occurrence_matched",
        int(occurrence["id"]),
        {
            "scheduled_id": int(template["id"]),
            "occurred_on": original.isoformat(),
            "entry_id": int(occurrence["id"]),
            "bank_entry_id": int(bank["id"]),
            "actor": user_id,
        },
    )
    updated = _owned_entry(db, user_id, int(occurrence["id"]))
    return _result(db, "matched", updated, int(template["id"]), bank_entry_id=int(bank["id"]))


def skip_occurrence(db: Connection, user_id: int, entry_id: int) -> dict[str, Any]:
    """Mark one planned occurrence skipped. The row stays, so the sweep cannot recreate it."""
    occurrence = _owned_entry(db, user_id, entry_id)
    template = _live_template(db, user_id, occurrence)
    if occurrence["status"] == "skipped":
        return _result(db, "skipped", occurrence, int(template["id"]))
    if occurrence["status"] != "planned":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only a planned occurrence can be skipped",
        )
    _require_counterpart_owned(db, user_id, occurrence)
    original = _dated(occurrence["occurred_on"], "The occurrence needs an occurred_on date.")
    db.execute(
        text("UPDATE ledger_entries SET status = 'skipped' WHERE id = :entry_id"),
        {"entry_id": int(occurrence["id"])},
    )
    _mark_counterpart_skipped(db, occurrence)
    _remember(
        db,
        scheduled_id=int(template["id"]),
        occurred_on=original,
        action="skipped",
        entry_id=int(occurrence["id"]),
        bank_entry_id=None,
        user_id=user_id,
    )
    _write_audit(
        db,
        user_id,
        "occurrence_skipped",
        int(occurrence["id"]),
        {
            "scheduled_id": int(template["id"]),
            "occurred_on": original.isoformat(),
            "entry_id": int(occurrence["id"]),
            "actor": user_id,
        },
    )
    updated = _owned_entry(db, user_id, int(occurrence["id"]))
    return _result(db, "skipped", updated, int(template["id"]))


def unskip_occurrence(db: Connection, user_id: int, entry_id: int) -> dict[str, Any]:
    """Put a skipped occurrence back on the forecast. A matched date stays matched."""
    occurrence = _owned_entry(db, user_id, entry_id)
    template = _live_template(db, user_id, occurrence)
    original = _dated(occurrence["occurred_on"], "The occurrence needs an occurred_on date.")
    action = _resolution_action(db, int(template["id"]), original)
    if action == "matched" or occurrence["status"] == "cleared":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A matched occurrence stays matched",
        )
    if occurrence["status"] != "skipped" and action != "skipped":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This occurrence is not skipped",
        )
    _require_counterpart_owned(db, user_id, occurrence)
    db.execute(
        text(
            """
            UPDATE ledger_entries
            SET status = 'planned'
            WHERE id = :entry_id AND status = 'skipped'
            """
        ),
        {"entry_id": int(occurrence["id"])},
    )
    linked_id = occurrence["linked_entry_id"]
    if linked_id is not None:
        db.execute(
            text(
                """
                UPDATE ledger_entries
                SET status = 'planned'
                WHERE id = :entry_id AND status = 'skipped'
                """
            ),
            {"entry_id": int(linked_id)},
        )
    db.execute(
        text(
            """
            DELETE FROM scheduled_occurrence_resolutions
            WHERE scheduled_id = :scheduled_id
              AND occurred_on = :occurred_on
              AND action = 'skipped'
            """
        ),
        {"scheduled_id": int(template["id"]), "occurred_on": original},
    )
    _write_audit(
        db,
        user_id,
        "occurrence_unskipped",
        int(occurrence["id"]),
        {
            "scheduled_id": int(template["id"]),
            "occurred_on": original.isoformat(),
            "entry_id": int(occurrence["id"]),
            "actor": user_id,
        },
    )
    updated = _owned_entry(db, user_id, int(occurrence["id"]))
    return _result(db, "unskipped", updated, int(template["id"]))


def unmatch_occurrence(db: Connection, user_id: int, entry_id: int) -> dict[str, Any]:
    """Put both rows back to the values saved when they were matched."""
    occurrence = _owned_entry(db, user_id, entry_id)
    template = _template_row(db, user_id, occurrence, allow_archived=True)
    saved = db.execute(
        text(
            """
            SELECT id, prior_state, bank_entry_id
            FROM scheduled_occurrence_resolutions
            WHERE scheduled_id = :scheduled_id
              AND entry_id = :entry_id
              AND action = 'matched'
            """
        ),
        {"scheduled_id": int(template["id"]), "entry_id": int(occurrence["id"])},
    ).mappings().fetchone()
    if saved is None or saved["prior_state"] is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This occurrence is not matched",
        )
    prior = saved["prior_state"]
    if isinstance(prior, str):
        prior = json.loads(prior)
    bank_state = prior.get("bank") if isinstance(prior, dict) else None
    occurrence_state = prior.get("occurrence") if isinstance(prior, dict) else None
    if not isinstance(bank_state, dict) or not isinstance(occurrence_state, dict):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This occurrence is not matched",
        )
    _owned_entry(db, user_id, int(bank_state["id"]))
    if _statement_locked(db, int(occurrence["id"])) or _statement_locked(db, int(bank_state["id"])):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=UNRECONCILE_FIRST)
    _restore(db, bank_state)
    if template["archived_at"] is not None:
        _restore(db, occurrence_state)
        db.execute(
            text("UPDATE ledger_entries SET status = 'skipped' WHERE id = :id"),
            {"id": int(occurrence["id"])},
        )
        _remember(
            db,
            scheduled_id=int(template["id"]),
            occurred_on=_dated(occurrence_state["occurred_on"], "The occurrence needs an occurred_on date."),
            action="skipped",
            entry_id=int(occurrence["id"]),
            bank_entry_id=int(bank_state["id"]),
            user_id=user_id,
        )
    else:
        _restore(db, occurrence_state)
        db.execute(
            text("DELETE FROM scheduled_occurrence_resolutions WHERE id = :id"),
            {"id": int(saved["id"])},
        )
    _write_audit(
        db,
        user_id,
        "occurrence_unmatched",
        int(occurrence["id"]),
        {
            "scheduled_id": int(template["id"]),
            "entry_id": int(occurrence["id"]),
            "bank_entry_id": int(bank_state["id"]),
            "actor": user_id,
        },
    )
    restored = _owned_entry(db, user_id, int(occurrence["id"]))
    return _result(
        db,
        "unmatched",
        restored,
        int(template["id"]),
        bank_entry_id=int(bank_state["id"]),
    )


def _result(
    db: Connection,
    verdict: str,
    occurrence: Any,
    scheduled_id: int,
    bank_entry_id: int | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "verdict": verdict,
        "entry_id": int(occurrence["id"]),
        "scheduled_id": int(scheduled_id),
        "account_id": int(occurrence["account_id"]),
        "occurred_on": _dated(occurrence["occurred_on"], "The occurrence needs an occurred_on date.").isoformat(),
        "status": occurrence["status"],
        "amount": str(_as_decimal(occurrence["amount"])),
        "payee": occurrence["payee"],
        "snapshot": snapshot_payload(
            snapshot(
                db,
                int(occurrence["account_id"]),
                _dated(occurrence["occurred_on"], "The occurrence needs an occurred_on date."),
            )
        ),
    }
    if bank_entry_id is not None:
        body["bank_entry_id"] = bank_entry_id
    return body


def _live_template(db: Connection, user_id: int, occurrence: Any) -> Any:
    return _template_row(db, user_id, occurrence, allow_archived=False)


def _template_row(db: Connection, user_id: int, occurrence: Any, *, allow_archived: bool) -> Any:
    if occurrence["scheduled_id"] is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="That row is not a scheduled occurrence")
    row = db.execute(
        text(
            """
            SELECT s.id, s.account_id, s.amount, s.anchor_amount, s.archived_at, s.active
            FROM scheduled s
            INNER JOIN user_accounts ua ON ua.account_id = s.account_id
            WHERE s.id = :scheduled_id AND ua.user_id = :user_id
            """
        ),
        {"scheduled_id": int(occurrence["scheduled_id"]), "user_id": user_id},
    ).mappings().fetchone()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Scheduled template not found")
    if row["archived_at"] is not None and not allow_archived:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Archived schedules are read-only")
    if int(row["account_id"]) != int(occurrence["account_id"]):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="That row is not a scheduled occurrence",
        )
    return row


def _entry_flags(db: Connection, entry_id: int) -> Any:
    return db.execute(
        text("SELECT superseded_by, statement_id FROM ledger_entries WHERE id = :id"),
        {"id": entry_id},
    ).mappings().one()


def _statement_locked(db: Connection, entry_id: int) -> bool:
    found = db.execute(
        text(
            """
            SELECT 1
            FROM ledger_entries
            WHERE id = :id AND statement_id IS NOT NULL
            UNION ALL
            SELECT 1
            FROM statement_lines
            WHERE matched_entry_id = :id
            LIMIT 1
            """
        ),
        {"id": entry_id},
    ).first()
    return found is not None


def _require_counterpart_owned(db: Connection, user_id: int, occurrence: Any) -> None:
    linked_id = occurrence["linked_entry_id"]
    if linked_id is None:
        return
    account_id = db.execute(
        text("SELECT account_id FROM ledger_entries WHERE id = :id"),
        {"id": int(linked_id)},
    ).scalar()
    if account_id is None or not user_owns_account(db, user_id, int(account_id)):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=OTHER_SIDE)


def _mark_counterpart_skipped(db: Connection, occurrence: Any) -> None:
    linked_id = occurrence["linked_entry_id"]
    if linked_id is None:
        return
    db.execute(
        text(
            """
            UPDATE ledger_entries
            SET status = 'skipped'
            WHERE id = :entry_id AND status = 'planned'
            """
        ),
        {"entry_id": int(linked_id)},
    )


def _retarget_counterpart(
    db: Connection,
    occurrence: Any,
    amount: Decimal,
    occurred_on: date,
    posted_on: date,
) -> None:
    linked_id = occurrence["linked_entry_id"]
    if linked_id is None:
        return
    db.execute(
        text(
            """
            UPDATE ledger_entries
            SET amount = :amount,
                occurred_on = :occurred_on,
                posted_on = :posted_on,
                status = 'cleared',
                processing_flag = false
            WHERE id = :entry_id
            """
        ),
        {
            "amount": -amount,
            "occurred_on": occurred_on,
            "posted_on": posted_on,
            "entry_id": int(linked_id),
        },
    )
    _retarget_splits(db, int(linked_id), amount)


def _retarget_splits(db: Connection, entry_id: int, amount: Decimal) -> None:
    rows = db.execute(
        text("SELECT id, amount FROM ledger_splits WHERE entry_id = :entry_id ORDER BY id"),
        {"entry_id": entry_id},
    ).mappings().all()
    if not rows:
        return
    target = abs(amount)
    if len(rows) == 1:
        db.execute(
            text("UPDATE ledger_splits SET amount = :amount WHERE id = :id"),
            {"amount": target, "id": int(rows[0]["id"])},
        )
        return
    total = sum((_as_decimal(row["amount"]) for row in rows), Decimal("0.00"))
    running = Decimal("0.00")
    for index, row in enumerate(rows):
        if index == len(rows) - 1:
            share = target - running
        elif total == 0:
            share = (target / len(rows)).quantize(Decimal("0.01"))
        else:
            share = (target * _as_decimal(row["amount"]) / total).quantize(Decimal("0.01"))
        running += share
        db.execute(
            text("UPDATE ledger_splits SET amount = :amount WHERE id = :id"),
            {"amount": share, "id": int(row["id"])},
        )


def _remember(
    db: Connection,
    *,
    scheduled_id: int,
    occurred_on: date,
    action: str,
    entry_id: int,
    bank_entry_id: int | None,
    user_id: int,
    prior_state: dict[str, Any] | None = None,
) -> None:
    db.execute(
        text(
            """
            INSERT INTO scheduled_occurrence_resolutions (
                scheduled_id, occurred_on, action, entry_id, bank_entry_id, user_id, prior_state
            )
            VALUES (
                :scheduled_id, :occurred_on, :action, :entry_id, :bank_entry_id, :user_id,
                CAST(:prior_state AS jsonb)
            )
            ON CONFLICT (scheduled_id, occurred_on) DO UPDATE
            SET action = EXCLUDED.action,
                entry_id = EXCLUDED.entry_id,
                bank_entry_id = EXCLUDED.bank_entry_id,
                user_id = EXCLUDED.user_id,
                prior_state = EXCLUDED.prior_state
            """
        ),
        {
            "scheduled_id": scheduled_id,
            "occurred_on": occurred_on,
            "action": action,
            "entry_id": entry_id,
            "bank_entry_id": bank_entry_id,
            "user_id": user_id,
            "prior_state": None if prior_state is None else json.dumps(prior_state),
        },
    )


def _resolution_action(db: Connection, scheduled_id: int, occurred_on: date) -> str | None:
    action = db.execute(
        text(
            """
            SELECT action
            FROM scheduled_occurrence_resolutions
            WHERE scheduled_id = :scheduled_id AND occurred_on = :occurred_on
            """
        ),
        {"scheduled_id": scheduled_id, "occurred_on": occurred_on},
    ).scalar()
    if action is None:
        return None
    return str(action)


def _same_sign(left: Decimal, right: Decimal) -> bool:
    return (left > 0 and right > 0) or (left < 0 and right < 0)


def _within_match_tolerance(
    planned_amount: Decimal,
    planned_on: date,
    bank_amount: Decimal,
    bank_on: date,
) -> bool:
    if abs((planned_on - bank_on).days) > MATCH_DATE_DAYS:
        return False
    if planned_amount == bank_amount:
        return True
    planned_abs = abs(planned_amount)
    if planned_abs == 0:
        return False
    gap = abs(planned_amount - bank_amount)
    actual_abs = abs(bank_amount)
    if planned_abs < MATCH_SMALL_CEILING:
        half = planned_abs * MATCH_SMALL_FLOOR
        return gap <= MATCH_SMALL_ABS and actual_abs >= half
    return gap / planned_abs <= MATCH_AMOUNT_RATIO


def sets_schedule_anchor(db: Connection, user_id: int) -> bool:
    """Owners and callers who may delete set the amount a no-delete match is judged against.

    A no-delete agent may still create or edit the template. That edit does
    not move the anchor. A schedule they create has no anchor.
    """
    row = db.execute(
        text("SELECT role, deny_ledger_delete FROM users WHERE id = :user_id"),
        {"user_id": user_id},
    ).mappings().one()
    if row["role"] == "owner":
        return True
    return not bool(row["deny_ledger_delete"])


def _deletes_denied(db: Connection, user_id: int) -> bool:
    denied = db.execute(
        text("SELECT deny_ledger_delete FROM users WHERE id = :user_id"),
        {"user_id": user_id},
    ).scalar()
    return bool(denied)


def _refuse_outside_tolerance(db: Connection, user_id: int, override: bool) -> None:
    if override and not _deletes_denied(db, user_id):
        return
    detail = OUTSIDE_TOLERANCE
    if not _deletes_denied(db, user_id):
        detail += OVERRIDE_HINT
    raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detail)


def _capture(db: Connection, entry_id: int) -> dict[str, Any]:
    row = db.execute(
        text(
            """
            SELECT id, amount, occurred_on, posted_on, status, processing_flag, superseded_by
            FROM ledger_entries
            WHERE id = :id
            """
        ),
        {"id": entry_id},
    ).mappings().one()
    splits = db.execute(
        text("SELECT id, amount FROM ledger_splits WHERE entry_id = :id ORDER BY id"),
        {"id": entry_id},
    ).mappings().all()
    posted = _as_date(row["posted_on"])
    return {
        "id": int(row["id"]),
        "amount": str(_as_decimal(row["amount"])),
        "occurred_on": _dated(row["occurred_on"], "The row needs an occurred_on date.").isoformat(),
        "posted_on": posted.isoformat() if posted else None,
        "status": row["status"],
        "processing_flag": bool(row["processing_flag"]),
        "superseded_by": None if row["superseded_by"] is None else int(row["superseded_by"]),
        "splits": [
            {"id": int(split["id"]), "amount": str(_as_decimal(split["amount"]))}
            for split in splits
        ],
    }


def _restore(db: Connection, state: dict[str, Any]) -> None:
    db.execute(
        text(
            """
            UPDATE ledger_entries
            SET amount = :amount,
                occurred_on = :occurred_on,
                posted_on = :posted_on,
                status = :status,
                processing_flag = :processing_flag,
                superseded_by = :superseded_by
            WHERE id = :id
            """
        ),
        {
            "id": int(state["id"]),
            "amount": state["amount"],
            "occurred_on": state["occurred_on"],
            "posted_on": state["posted_on"],
            "status": state["status"],
            "processing_flag": bool(state["processing_flag"]),
            "superseded_by": state["superseded_by"],
        },
    )
    for split in state.get("splits") or []:
        db.execute(
            text("UPDATE ledger_splits SET amount = :amount WHERE id = :id"),
            {"amount": split["amount"], "id": int(split["id"])},
        )


def _as_date(value: Any) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def _dated(value: Any, detail: str) -> date:
    parsed = _as_date(value)
    if parsed is None:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=detail)
    return parsed
