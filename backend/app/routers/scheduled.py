"""Scheduled template HTTP CRUD, plus match, skip, and unskip for one occurrence."""

from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.engine import Connection

from app.auth.deps import get_current_user, require_ledger_entry_write, require_ledger_write
from app.utils.account_access import agent_hides_business
from app.database import get_db
from app.domain.occurrence_reconcile import (
    match_occurrence,
    skip_occurrence,
    unmatch_occurrence,
    unskip_occurrence,
)
from app.domain.scheduled import (
    create_scheduled,
    delete_scheduled,
    list_scheduled,
    preview_scheduled_delete,
    stop_future_scheduled,
    update_scheduled,
)
from app.models.scheduled import OccurrenceEntry, OccurrenceMatch, ScheduledCreate, ScheduledPatch

router = APIRouter(prefix="/api/scheduled")


@router.post("")
def post_scheduled(
    payload: ScheduledCreate,
    current_user: dict[str, Any] = Depends(require_ledger_entry_write),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    return create_scheduled(db, current_user["id"], payload.model_dump())


@router.get("")
def get_scheduled(
    account_id: int | None = None,
    current_user: dict[str, Any] = Depends(get_current_user),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    return {
        "scheduled": list_scheduled(
            db,
            current_user["id"],
            account_id=account_id,
            hide_business=agent_hides_business(current_user),
        )
    }


@router.post("/occurrences/match")
def post_match_occurrence(
    payload: OccurrenceMatch,
    current_user: dict[str, Any] = Depends(require_ledger_entry_write),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    return match_occurrence(
        db,
        current_user["id"],
        payload.entry_id,
        payload.bank_entry_id,
        override=payload.override,
    )


@router.post("/occurrences/skip")
def post_skip_occurrence(
    payload: OccurrenceEntry,
    current_user: dict[str, Any] = Depends(require_ledger_entry_write),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    return skip_occurrence(db, current_user["id"], payload.entry_id)


@router.post("/occurrences/unmatch")
def post_unmatch_occurrence(
    payload: OccurrenceEntry,
    current_user: dict[str, Any] = Depends(require_ledger_entry_write),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    return unmatch_occurrence(db, current_user["id"], payload.entry_id)


@router.post("/occurrences/unskip")
def post_unskip_occurrence(
    payload: OccurrenceEntry,
    current_user: dict[str, Any] = Depends(require_ledger_entry_write),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    return unskip_occurrence(db, current_user["id"], payload.entry_id)


@router.patch("/{scheduled_id}")
def patch_scheduled(
    scheduled_id: int,
    payload: ScheduledPatch,
    current_user: dict[str, Any] = Depends(require_ledger_entry_write),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    return update_scheduled(
        db, current_user["id"], scheduled_id, payload.model_dump(exclude_unset=True)
    )


@router.delete("/{scheduled_id}/future")
def delete_scheduled_future(
    scheduled_id: int,
    confirm: bool = False,
    current_user: dict[str, Any] = Depends(require_ledger_write),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    """Server-side confirm: without ?confirm=true this is a dry-run preview."""
    if not confirm:
        try:
            return preview_scheduled_delete(db, current_user["id"], scheduled_id, archive=False)
        finally:
            db.rollback()
    return stop_future_scheduled(db, current_user["id"], scheduled_id)


@router.delete("/{scheduled_id}")
def delete_scheduled_template(
    scheduled_id: int,
    confirm: bool = False,
    current_user: dict[str, Any] = Depends(require_ledger_write),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    """Server-side confirm: without ?confirm=true this is a dry-run preview."""
    if not confirm:
        try:
            return preview_scheduled_delete(db, current_user["id"], scheduled_id, archive=True)
        finally:
            db.rollback()
    return delete_scheduled(db, current_user["id"], scheduled_id)
