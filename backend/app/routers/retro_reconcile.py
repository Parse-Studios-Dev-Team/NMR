"""Retro reconciliation over HTTP: dry-run plans only.

Apply and undo are server-side only (``python -m app.retro_cli``) because they
need a server approval record, which clients and agents may never send."""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.engine import Connection

from app.auth.deps import bearer_scheme, exact_owner_session, get_current_user
from app.database import get_db
from app.domain.retro_reconcile import RetroError, Selector, build_plan, mask_plan

router = APIRouter(prefix="/api/reconcile/retro")


@router.post("/plan")
def post_retro_plan(
    payload: dict[str, Any],
    masked: bool = True,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    current_user: dict[str, Any] = Depends(get_current_user),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    """Read-only. Only an owner, admin, or super_admin password session may unmask.

    Agent tokens and automation logins always receive the masked plan.
    """
    try:
        selector = Selector.from_dict(payload)
    except (RetroError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    try:
        plan = build_plan(db, current_user["id"], selector)
    finally:
        db.rollback()
    may_unmask = exact_owner_session(current_user, credentials)
    return plan if (may_unmask and not masked) else mask_plan(plan)
