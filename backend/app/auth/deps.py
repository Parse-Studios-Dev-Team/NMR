"""Auth dependencies. 401 for missing/invalid identity."""

from typing import Any

import json

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.auth.agent_credentials import credential_is_live, credential_issued_deployment
from app.auth.jwt import decode_access_payload, decode_access_token, token_credential_id, token_is_agent
from app.auth.token_revoke import jti_is_revoked
from app.auth.owner_write import floor_policy_agent_allowed
from app.auth.personal_deployment import personal_household_owner_agent, personal_onboarding_write
from app.auth.roles import (
    BACKUP_ROLES,
    EXPORT_ROLES,
    LEDGER_WRITERS,
    STATEMENT_WRITERS,
    SYSTEM_ROLES,
    USER_MANAGERS,
    require_role,
    require_write,
)
from app.database import get_db
from app.utils.account_access import bind_household_limit

bearer_scheme = HTTPBearer(auto_error=False)


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Connection = Depends(get_db),
) -> dict[str, Any]:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")
    try:
        payload = decode_access_payload(credentials.credentials)
        user_id = decode_access_token(credentials.credentials)
        credential_id = token_credential_id(credentials.credentials)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token") from exc

    if jti_is_revoked(db, str(payload["jti"])):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")

    if credential_id is not None and not credential_is_live(db, user_id, credential_id):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")

    row = db.execute(
        text(
            """
            SELECT id, username, email, role, is_active, is_automation,
                   deny_ledger_delete, token_version, created_at
            FROM users
            WHERE id = :user_id AND is_active = true
            """
        ),
        {"user_id": user_id},
    ).mappings().fetchone()
    if row is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found or inactive")
    if int(row["token_version"]) != int(payload["tv"]):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
    user = dict(row)
    user["is_agent"] = False
    if credential_id is not None:
        try:
            agent = token_is_agent(credentials.credentials)
        except ValueError:
            agent = False
        user["is_agent"] = agent
        if agent:
            user["agent_issued_deployment"] = credential_issued_deployment(
                db, user_id, credential_id
            )
    bind_household_limit(bool(user.get("is_automation") or user.get("is_agent")))
    return user


OWNER_SESSION_ROLES = frozenset({"owner", "admin", "super_admin"})


def exact_owner_session(
    current_user: dict[str, Any],
    credentials: HTTPAuthorizationCredentials | None,
) -> bool:
    """Exact cents and row ids for a person signed in as owner, admin, or super_admin.

    An editor, a viewer, and an automation login stay masked. An agent token
    stays masked except the personal-mode household owner: role owner, or the
    bootstrap admin.
    """
    if current_user.get("is_automation"):
        return False
    role = current_user.get("role")
    if not isinstance(role, str) or role not in OWNER_SESSION_ROLES:
        return False
    if credentials is None:
        return False
    if token_is_agent(credentials.credentials):
        return personal_household_owner_agent(current_user, credentials.credentials)
    return True


def require_human_session(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """A person signed in with a password, not an agent or automation token (T14)."""
    if current_user.get("is_automation") or credentials is None or token_is_agent(credentials.credentials):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This action needs a person signed in, not an agent",
        )
    return current_user


def require_user_management(current_user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    return require_role(current_user, USER_MANAGERS)


def require_ledger_write(
    request: Request,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    if personal_onboarding_write(current_user, request.scope.get("endpoint")):
        return current_user
    return require_write(current_user, LEDGER_WRITERS)


def require_floor_policy_write(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """Owner roles, or the louis editor agent named by NMR_FLOOR_WRITE_CARVEOUT.

    The owner-write gate checks the same identity before this runs. A password
    editor, another editor agent, and every other write stay out.
    """
    if not current_user.get("is_automation") and current_user.get("role") in LEDGER_WRITERS:
        return current_user
    if credentials is not None and floor_policy_agent_allowed(current_user, credentials.credentials):
        return current_user
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient permissions")


def require_ledger_entry_write(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """Owner, admin, or super_admin, or an editor agent.

    The owner-write gate still applies NMR_LEDGER_WRITE_CARVEOUT before this
    runs. A password editor stays out. Personal NMR lets the automation
    accountant through only for a route in the personal onboarding registry.
    """
    if personal_onboarding_write(current_user, request.scope.get("endpoint")):
        return current_user
    return _owner_or_editor_agent(credentials, current_user)


def refuse_ledger_delete(current_user: dict[str, Any]) -> None:
    """403 when this user may write but may not delete a ledger row.

    The detail is ``Access denied`` so the write handler returns the closed
    ACCESS_DENIED body. A missing flag stays allowed, matching the column default.
    """
    if current_user.get("deny_ledger_delete"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")


def raise_if_ledger_delete_denied(db: Connection, user_id: int | None) -> None:
    """Refuse before a write that would remove a ledger row.

    Callers that already changed rows in this transaction roll back with the
    refusal, so the committed books do not change. A missing user id is an
    internal caller and is left alone.
    """
    if user_id is None:
        return
    denied = db.execute(
        text("SELECT deny_ledger_delete FROM users WHERE id = :user_id"),
        {"user_id": user_id},
    ).scalar()
    if denied:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")


def require_ledger_entry_delete(
    current_user: dict[str, Any] = Depends(require_ledger_entry_write),
) -> dict[str, Any]:
    """Ledger writers, minus users flagged deny_ledger_delete."""
    refuse_ledger_delete(current_user)
    return current_user


def _owner_or_editor_agent(
    credentials: HTTPAuthorizationCredentials | None,
    current_user: dict[str, Any],
) -> dict[str, Any]:
    """Owner roles, or an editor agent. Envelope routes still check user_accounts."""
    if current_user.get("is_automation"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient permissions")
    role = current_user.get("role")
    if role in LEDGER_WRITERS:
        return current_user
    agent = False
    if credentials is not None:
        try:
            agent = token_is_agent(credentials.credentials)
        except ValueError:
            agent = False
    if role == "editor" and agent:
        return current_user
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient permissions")


async def raw_json_object(request: Request) -> dict | None:
    raw = await request.body()
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(parsed, dict):
        return None
    return parsed


def require_envelope_write(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """Owner roles, or an editor agent. Envelope routes check the account."""
    return _owner_or_editor_agent(credentials, current_user)


def require_statement_write(current_user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    return require_write(current_user, STATEMENT_WRITERS)


def require_export(current_user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    """Signed export stays available to the automation accountant.

    Write routes that also use this dependency are refused earlier by the
    owner-write gate, before this check runs.
    """
    if current_user.get("is_automation"):
        return current_user
    return require_role(current_user, EXPORT_ROLES)


def require_backup(current_user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    return require_role(current_user, BACKUP_ROLES)


def require_system(current_user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    return require_role(current_user, SYSTEM_ROLES)
