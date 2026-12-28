"""Ledger HTTP API. Domain owns writes; balance.py owns the snapshot."""

import json
from datetime import date
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import ValidationError
from sqlalchemy.engine import Connection

from app.auth.deps import (
    bearer_scheme,
    exact_owner_session,
    get_current_user,
    refuse_ledger_delete,
    require_ledger_entry_delete,
    require_ledger_entry_write,
    require_ledger_write,
)
from app.auth.personal_deployment import personal_onboarding_write
from app.auth.roles import LEDGER_WRITERS, require_write
from app.domain.ledger_write_carveout import louis_categorize_allowed
from app.database import get_db, get_engine
from app.domain.clear_posted import clear_posted
from app.domain.ledger import (
    categorize_rows,
    create_entry,
    delete_entry,
    preview_delete_entry,
    dismiss_pair,
    get_entry,
    import_batch,
    list_entries,
    remove_import_batch,
    undo_correction,
    update_entry,
)
from app.utils.account_access import agent_hides_business
from app.models.ledger import (
    CategorizeRows,
    ClearPosted,
    DismissPair,
    LedgerBatch,
    LedgerCreate,
    LedgerPatch,
    RemoveImportBatch,
)

router = APIRouter(prefix="/api/ledger")

# One body for every masked caller and every payload. No ledger read, no write.
MASKED_CLEAR_REFUSAL = {
    "status": 403,
    "code": "ACCESS_DENIED",
    "detail": "Use the NMR app to clear posted lines.",
}


@router.post("")
def post_ledger(
    payload: LedgerCreate,
    current_user: dict[str, Any] = Depends(require_ledger_entry_write),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    return create_entry(db, current_user["id"], payload.model_dump())


@router.post("/clear-posted", response_model=None)
async def post_clear_posted(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any] | JSONResponse:
    """Owners match a bank amount. Every other session gets one closed refusal.

    The refusal does not read the body or the ledger. It is the same bytes
    for every masked caller and every payload.
    """
    if not exact_owner_session(current_user, credentials):
        return JSONResponse(status_code=403, content=MASKED_CLEAR_REFUSAL)
    try:
        payload = ClearPosted.model_validate(await request.json())
    except ValidationError as exc:
        raise RequestValidationError(exc.errors()) from exc
    except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail="date and amount are required") from exc
    with get_engine().connect() as db:
        try:
            result = clear_posted(db, current_user["id"], payload.account_id, list(payload.items))
            db.commit()
        except Exception:
            db.rollback()
            raise
    return result


def _batch_removes_rows(payload: LedgerBatch) -> bool:
    """True when this batch asks to drop pending rows, not only to add them."""
    if payload.removed_pending_ids:
        return True
    return any(entry.removed for entry in payload.entries)


@router.post("/batch")
def post_ledger_batch(
    payload: LedgerBatch,
    current_user: dict[str, Any] = Depends(require_ledger_entry_write),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    if _batch_removes_rows(payload):
        refuse_ledger_delete(current_user)
    return import_batch(db, current_user["id"], payload.model_dump())


@router.get("")
def get_ledger(
    account_id: int | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    date_on: Literal["occurred", "effective"] = "occurred",
    status: str | None = None,
    payee: str | None = None,
    category: str | None = None,
    limit: int = 50,
    current_user: dict[str, Any] = Depends(get_current_user),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    return list_entries(
        db,
        current_user["id"],
        account_id=account_id,
        date_from=date_from,
        date_to=date_to,
        date_on=date_on,
        status_value=status,
        payee=payee,
        category=category,
        limit=limit,
        hide_business=agent_hides_business(current_user),
    )


@router.post("/import-batch/remove")
def post_remove_import_batch(
    payload: RemoveImportBatch,
    current_user: dict[str, Any] = Depends(require_ledger_entry_delete),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    return remove_import_batch(db, current_user["id"], payload.model_dump())


@router.post("/dismiss-pair")
def post_dismiss_pair(
    payload: DismissPair,
    current_user: dict[str, Any] = Depends(require_ledger_write),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    return dismiss_pair(db, current_user["id"], payload.id_a, payload.id_b)


@router.post("/categorize")
def post_categorize_rows(
    payload: CategorizeRows,
    request: Request,
    current_user: dict[str, Any] = Depends(get_current_user),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    rows = [row.model_dump() for row in payload.rows]
    _allow_categorize_caller(request, current_user, db, rows)
    return categorize_rows(db, current_user["id"], rows)


def _allow_categorize_caller(
    request: Request,
    current_user: dict[str, Any],
    db: Connection,
    rows: list[dict[str, Any]],
) -> None:
    """Ledger writers, or the louis editor agent on the household grant.

    Automation and every other editor keep the refusal they had before the
    louis grant. The owner-write middleware refuses those editors first.
    """
    if personal_onboarding_write(current_user, request.scope.get("endpoint")):
        return
    if not current_user.get("is_automation") and current_user.get("role") in LEDGER_WRITERS:
        require_write(current_user, LEDGER_WRITERS)
        return
    if (
        current_user.get("is_agent")
        and current_user.get("role") == "editor"
        and not current_user.get("is_automation")
        and louis_categorize_allowed(db, current_user.get("username"), current_user.get("id"), {"rows": rows})
    ):
        return
    require_write(current_user, LEDGER_WRITERS)


@router.get("/{entry_id}")
def get_ledger_entry(
    entry_id: int,
    current_user: dict[str, Any] = Depends(get_current_user),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    return get_entry(db, current_user["id"], entry_id)


@router.post("/{entry_id}/undo-correction")
def post_undo_correction(
    entry_id: int,
    current_user: dict[str, Any] = Depends(require_ledger_entry_write),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    return undo_correction(db, current_user["id"], entry_id)


@router.patch("/{entry_id}")
def patch_ledger(
    entry_id: int,
    payload: LedgerPatch,
    current_user: dict[str, Any] = Depends(require_ledger_entry_write),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    return update_entry(db, current_user["id"], entry_id, payload.model_dump(exclude_unset=True))


@router.delete("/{entry_id}")
def delete_ledger(
    entry_id: int,
    confirm: bool = False,
    current_user: dict[str, Any] = Depends(require_ledger_entry_delete),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    """Server-side confirm: without ?confirm=true this is a dry-run preview that
    deletes nothing (same pattern as /import-batch/remove). Linked transfers are
    deleted as a pair only when both accounts are granted (NMR-515). A carved
    editor agent may delete one row on a carved account (NMR-580). A user with
    deny_ledger_delete is refused before the preview reads the row."""
    if not confirm:
        try:
            return preview_delete_entry(db, current_user["id"], entry_id)
        finally:
            db.rollback()
    return delete_entry(db, current_user["id"], entry_id)
