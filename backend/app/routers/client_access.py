"""T14 routes: owner-approved access grants and two-step client offboarding."""

from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.engine import Connection

from app.auth.deps import require_human_session
from app.auth.roles import USER_MANAGERS
from app.database import get_db
from app.domain import client_access

router = APIRouter(tags=["client-access"])


class OffboardConfirm(BaseModel):
    confirm_name: str


class WrittenRequest(BaseModel):
    received_on: date
    from_name: str
    kind: str
    reference: str


class OffboardDelete(OffboardConfirm):
    written_request: WrittenRequest | None = None


def _require_manager_session(user: dict[str, Any] = Depends(require_human_session)) -> dict[str, Any]:
    if user["role"] not in USER_MANAGERS:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient permissions")
    return user


@router.get("/api/access-grants")
def list_access_grants(
    user: dict[str, Any] = Depends(require_human_session),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    return {"grants": client_access.list_grants(db, user)}


@router.post("/api/access-grants/{grant_id}/approve")
def approve_access_grant(
    grant_id: int,
    user: dict[str, Any] = Depends(require_human_session),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    result = client_access.decide_grant(db, user, grant_id, approve=True)
    db.commit()
    return result


@router.post("/api/access-grants/{grant_id}/deny")
def deny_access_grant(
    grant_id: int,
    user: dict[str, Any] = Depends(require_human_session),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    result = client_access.decide_grant(db, user, grant_id, approve=False)
    db.commit()
    return result


@router.get("/api/admin/accounts/{account_id}/offboard")
def offboard_preview(
    account_id: int,
    user: dict[str, Any] = Depends(_require_manager_session),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    result = client_access.offboard_preview(db, user, account_id)
    db.commit()
    return result


@router.post("/api/admin/accounts/{account_id}/offboard/revoke")
def offboard_revoke(
    account_id: int,
    payload: OffboardConfirm,
    user: dict[str, Any] = Depends(_require_manager_session),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    result = client_access.offboard_revoke(db, user, account_id, payload.confirm_name)
    db.commit()
    return result


@router.post("/api/admin/accounts/{account_id}/offboard/delete")
def offboard_delete(
    account_id: int,
    payload: OffboardDelete,
    user: dict[str, Any] = Depends(_require_manager_session),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    written = payload.written_request.model_dump() if payload.written_request else None
    result = client_access.offboard_delete(db, user, account_id, payload.confirm_name, written)
    db.commit()
    return result
