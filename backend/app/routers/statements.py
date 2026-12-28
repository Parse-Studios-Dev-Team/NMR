"""Statement HTTP. The bank is a document; available() stays in domain.balance."""

import json
from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import ValidationError
from sqlalchemy.engine import Connection

from app.auth.agent_credentials import credential_is_live
from app.auth.deps import bearer_scheme, exact_owner_session, get_current_user, require_statement_write
from app.auth.jwt import token_credential_id
from app.auth.owner_write import _is_editor_agent
from app.database import get_db, get_engine
from app.domain.reconcile_carveout import allows, configured_pairs
from app.domain.statement_reconcile import (
    get_reconcile_run,
    latest_reconcile_run,
    reconcile_statement,
)
from app.domain.statements import get_reconciliation, preview_reconciliation, record_statement
from app.models.statements import StatementCreate, StatementReconcile
from app.utils.account_access import user_owns_account

router = APIRouter()

# One body for every masked caller and every payload. No ledger read, no run row.
MASKED_RECONCILE_REFUSAL = {
    "status": 403,
    "code": "ACCESS_DENIED",
    "detail": "Use the NMR app to reconcile statements.",
}


def _owner_reconcile_session(
    current_user: dict[str, Any],
    credentials: HTTPAuthorizationCredentials | None,
) -> bool:
    """Password owner, admin, or super_admin who can write statements."""
    if not exact_owner_session(current_user, credentials):
        return False
    require_statement_write(current_user)
    return True


@router.get("/api/statements/reconcile-runs/latest", response_model=None)
def get_latest_reconcile_run(
    account_id: int,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any] | JSONResponse:
    """Stored run for an owner password session. Everyone else gets one closed refusal."""
    if not _owner_reconcile_session(current_user, credentials):
        return JSONResponse(status_code=403, content=MASKED_RECONCILE_REFUSAL)
    with get_engine().connect() as db:
        return latest_reconcile_run(db, current_user["id"], account_id)


@router.get("/api/statements/reconcile-runs/{run_id}", response_model=None)
def get_reconcile_run_by_id(
    run_id: int,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any] | JSONResponse:
    """Stored run for an owner password session. A missing run and another tenant's run match."""
    if not _owner_reconcile_session(current_user, credentials):
        return JSONResponse(status_code=403, content=MASKED_RECONCILE_REFUSAL)
    with get_engine().connect() as db:
        return get_reconcile_run(db, current_user["id"], run_id)


def _refusal() -> JSONResponse:
    return JSONResponse(status_code=403, content=MASKED_RECONCILE_REFUSAL)


def _credential_is_live(user_id: int, token: str) -> bool:
    """True only when credential_is_live accepts this token for this user.

    A password session, a missing claim, and a revoked row are false. The
    cid is the liveness check, not the allow-list key.
    """
    try:
        claim = token_credential_id(token)
    except ValueError:
        return False
    if not isinstance(claim, str) or not claim:
        return False
    with get_engine().connect() as db:
        return credential_is_live(db, user_id, claim)


def _bearer_token(credentials: HTTPAuthorizationCredentials | None) -> str:
    if credentials is None or not isinstance(credentials.credentials, str):
        return ""
    return credentials.credentials


async def _parsed_body(request: Request) -> dict[str, Any] | None:
    try:
        parsed = await request.json()
    except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
        return None
    if not isinstance(parsed, dict):
        return None
    return parsed


@router.post("/api/statements/reconcile", response_model=None)
async def post_statement_reconcile(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any] | JSONResponse:
    """Store a reconcile run.

    An owner password session is unchanged. Every other caller is refused
    before the body is read, unless NMR_RECONCILE_CARVEOUT names this
    user's username and users.id for the account, the token is an editor
    agent, and credential_is_live accepts it. A credential id is not a key.
    The comparison walks every configured pair. A miss is the same refusal
    as a caller who is not listed. Reading stored runs stays owner-only.
    """
    if exact_owner_session(current_user, credentials):
        require_statement_write(current_user)
        try:
            payload = StatementReconcile.model_validate(await request.json())
        except ValidationError as exc:
            raise RequestValidationError(exc.errors()) from exc
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail="statement reconcile fields are required") from exc
        with get_engine().connect() as db:
            try:
                result = reconcile_statement(
                    db,
                    current_user["id"],
                    payload.account_id,
                    period_start=payload.period_start,
                    period_end=payload.period_end,
                    opening_balance=payload.opening_balance,
                    closing_balance=payload.closing_balance,
                    statement=payload.statement,
                )
                db.commit()
            except Exception:
                db.rollback()
                raise
        return result

    pairs = configured_pairs()
    if not pairs:
        return _refusal()
    parsed = await _parsed_body(request)
    account_id = parsed.get("account_id") if parsed is not None else None
    user_id = current_user.get("id")
    username = current_user.get("username")
    token = _bearer_token(credentials)
    if (
        type(user_id) is not int
        or not isinstance(username, str)
        or not _is_editor_agent(current_user, token)
        or not _credential_is_live(user_id, token)
        or not allows(username, user_id, account_id)
    ):
        return _refusal()
    try:
        payload = StatementReconcile.model_validate(parsed)
    except ValidationError as exc:
        raise RequestValidationError(exc.errors()) from exc
    with get_engine().connect() as db:
        if not user_owns_account(db, int(current_user["id"]), payload.account_id):
            return _refusal()
        try:
            result = reconcile_statement(
                db,
                current_user["id"],
                payload.account_id,
                period_start=payload.period_start,
                period_end=payload.period_end,
                opening_balance=payload.opening_balance,
                closing_balance=payload.closing_balance,
                statement=payload.statement,
            )
            db.commit()
        except HTTPException as exc:
            db.rollback()
            if exc.status_code == 403:
                return _refusal()
            raise
        except Exception:
            db.rollback()
            raise
    return result


@router.post("/api/statements/preview")
def post_statement_preview(
    payload: StatementCreate,
    current_user: dict[str, Any] = Depends(require_statement_write),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    return preview_reconciliation(
        db,
        current_user["id"],
        payload.account_id,
        payload.period_end,
        payload.ending_balance,
    )


@router.post("/api/statements")
def post_statement(
    payload: StatementCreate,
    current_user: dict[str, Any] = Depends(require_statement_write),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    return record_statement(db, current_user["id"], payload.model_dump())


@router.get("/api/reconciliation")
def get_reconciliation_http(
    account_id: int,
    period_end: date,
    current_user: dict[str, Any] = Depends(get_current_user),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    return get_reconciliation(db, current_user["id"], account_id, period_end)
