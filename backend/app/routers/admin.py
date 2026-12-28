"""Admin-provisioned users — the invite-only signup path."""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import bindparam, text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError

from app.auth.agent_credentials import issue_agent_credential, revoke_agent_credential
from app.auth.deps import require_user_management
from app.auth.password import hash_password
from app.auth.token_revoke import bump_token_version
from app.auth.roles import MANAGE_USERS_HIDDEN_ROLES, can_assign_role, outranks
from app.database import get_db
from app.domain.client_access import apply_account_links, pending_grants_for_user
from app.models.auth import (
    AdminUserResponse,
    AgentCredentialIssued,
    AgentCredentialRevoked,
    UserCreate,
    UserPatch,
)

router = APIRouter(prefix="/api/admin")

_USER_COLUMNS = "id, username, email, role, is_active, deny_ledger_delete, created_at"


def _iso(created_at: Any) -> str:
    return created_at.isoformat() if hasattr(created_at, "isoformat") else str(created_at)


def _account_ids_for(db: Connection, user_id: int) -> list[int]:
    rows = db.execute(
        text(
            """
            SELECT account_id FROM user_accounts
            WHERE user_id = :user_id
            ORDER BY account_id
            """
        ),
        {"user_id": user_id},
    ).fetchall()
    return [row[0] for row in rows]


def _to_admin_user(
    row: Any, account_ids: list[int], pending: list[dict[str, int]] | None = None
) -> AdminUserResponse:
    return AdminUserResponse(
        pending_access_grants=pending or [],
        id=row["id"],
        username=row["username"],
        email=row["email"],
        role=row["role"],
        is_active=row["is_active"],
        created_at=_iso(row["created_at"]),
        account_ids=account_ids,
        deny_ledger_delete=bool(row["deny_ledger_delete"]),
    )


def _fetch_human(db: Connection, user_id: int) -> Any:
    row = db.execute(
        text(
            f"""
            SELECT {_USER_COLUMNS}
            FROM users
            WHERE id = :user_id AND is_automation = false
            """
        ),
        {"user_id": user_id},
    ).mappings().fetchone()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    return row


def _validate_account_ids(db: Connection, account_ids: list[int]) -> None:
    if not account_ids:
        return
    rows = db.execute(
        text("SELECT id FROM accounts WHERE id IN :ids").bindparams(bindparam("ids", expanding=True)),
        {"ids": account_ids},
    ).fetchall()
    found = {row[0] for row in rows}
    missing = set(account_ids) - found
    if missing:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unknown account_ids")


def _replace_accounts(
    db: Connection, actor: dict[str, Any], user_id: int, account_ids: list[int]
) -> list[dict[str, int]]:
    """Set links through the T14 rule; returns links waiting on owner approval."""
    _validate_account_ids(db, account_ids)
    return apply_account_links(db, actor, user_id, account_ids)


def _active_super_admin_count(db: Connection) -> int:
    return db.execute(
        text(
            """
            SELECT COUNT(*)
            FROM users
            WHERE role = 'super_admin' AND is_active = true AND is_automation = false
            """
        )
    ).scalar_one()


def _require_outranks(actor: dict[str, Any], target: Any) -> None:
    """403 when the actor does not strictly outrank the target.

    super_admin may manage a peer. An admin may not manage an admin,
    an architect, or a super_admin.
    """
    if not outranks(str(actor.get("role") or ""), str(target["role"])):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient permissions")


def _hidden_from_manager(actor: dict[str, Any], role: str) -> bool:
    """An admin does not see super_admin or arch rows. A super_admin does."""
    return actor.get("role") != "super_admin" and role in MANAGE_USERS_HIDDEN_ROLES


def _guard_last_super_admin(db: Connection, target: Any, role: str | None, is_active: bool | None) -> None:
    if target["role"] != "super_admin" or not target["is_active"]:
        return
    if _active_super_admin_count(db) > 1:
        return
    next_role = target["role"] if role is None else role
    next_active = target["is_active"] if is_active is None else is_active
    if next_role != "super_admin" or not next_active:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot demote or deactivate the last super_admin",
        )


@router.get("/users", response_model=dict)
def list_users(
    current_user: dict[str, Any] = Depends(require_user_management),
    db: Connection = Depends(get_db),
) -> dict[str, list[AdminUserResponse]]:
    rows = db.execute(
        text(
            f"""
            SELECT {_USER_COLUMNS}
            FROM users
            WHERE is_automation = false
            ORDER BY id
            """
        )
    ).mappings().all()
    visible = [row for row in rows if not _hidden_from_manager(current_user, str(row["role"]))]
    return {
        "users": [_to_admin_user(row, _account_ids_for(db, row["id"])) for row in visible]
    }


@router.get("/users/{user_id}", response_model=AdminUserResponse)
def get_user(
    user_id: int,
    current_user: dict[str, Any] = Depends(require_user_management),
    db: Connection = Depends(get_db),
) -> AdminUserResponse:
    row = _fetch_human(db, user_id)
    if _hidden_from_manager(current_user, str(row["role"])):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    return _to_admin_user(row, _account_ids_for(db, row["id"]))


@router.post("/users", response_model=AdminUserResponse)
def create_user(
    payload: UserCreate,
    current_user: dict[str, Any] = Depends(require_user_management),
    db: Connection = Depends(get_db),
) -> AdminUserResponse:
    if not can_assign_role(current_user["role"], payload.role):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient permissions")
    existing = db.execute(
        text("SELECT id FROM users WHERE username = :username OR lower(email) = lower(:email)"),
        {"username": payload.username, "email": payload.email},
    ).fetchone()
    if existing:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="User already exists")
    _validate_account_ids(db, payload.account_ids)

    row = db.execute(
        text(
            f"""
            INSERT INTO users (
                username, email, password_hash, role, is_active, deny_ledger_delete
            )
            VALUES (:username, :email, :password_hash, :role, true, :deny_ledger_delete)
            RETURNING {_USER_COLUMNS}
            """
        ),
        {
            "username": payload.username,
            "email": payload.email,
            "password_hash": hash_password(payload.password),
            "role": payload.role,
            "deny_ledger_delete": payload.deny_ledger_delete,
        },
    ).mappings().one()
    pending = _replace_accounts(db, current_user, row["id"], payload.account_ids)
    db.commit()
    return _to_admin_user(row, _account_ids_for(db, row["id"]), pending)


@router.patch("/users/{user_id}", response_model=AdminUserResponse)
def patch_user(
    user_id: int,
    payload: UserPatch,
    current_user: dict[str, Any] = Depends(require_user_management),
    db: Connection = Depends(get_db),
) -> AdminUserResponse:
    target = _fetch_human(db, user_id)
    _require_outranks(current_user, target)
    if payload.role is not None and payload.role != target["role"]:
        if payload.role in MANAGE_USERS_HIDDEN_ROLES or not can_assign_role(
            current_user["role"], payload.role
        ):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient permissions")
    _guard_last_super_admin(db, target, payload.role, payload.is_active)

    updates: dict[str, Any] = {}
    if payload.email is not None:
        updates["email"] = payload.email
    if payload.role is not None:
        updates["role"] = payload.role
    if payload.is_active is not None:
        updates["is_active"] = payload.is_active
    if payload.password is not None:
        updates["password_hash"] = hash_password(payload.password)
    if payload.deny_ledger_delete is not None:
        updates["deny_ledger_delete"] = payload.deny_ledger_delete

    if updates:
        assignments = ", ".join(f"{column} = :{column}" for column in updates)
        try:
            db.execute(
                text(f"UPDATE users SET {assignments} WHERE id = :user_id"),
                {**updates, "user_id": user_id},
            )
        except IntegrityError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="User already exists") from exc

    if payload.account_ids is not None:
        _replace_accounts(db, current_user, user_id, payload.account_ids)
    if payload.password is not None:
        bump_token_version(db, user_id)
    if payload.is_active is False and target["is_active"]:
        revoke_agent_credential(db, user_id)

    db.commit()
    row = _fetch_human(db, user_id)
    return _to_admin_user(row, _account_ids_for(db, row["id"]), pending_grants_for_user(db, user_id))


@router.post("/users/{user_id}/password-reset")
def request_password_reset(
    user_id: int,
    current_user: dict[str, Any] = Depends(require_user_management),
    db: Connection = Depends(get_db),
) -> None:
    row = _fetch_human(db, user_id)
    _require_outranks(current_user, row)
    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail="Password reset email is not available. Set a password when you add the user.",
    )


@router.post("/users/{user_id}/agent-credential", response_model=AgentCredentialIssued)
def issue_user_agent_credential(
    user_id: int,
    deny_ledger_delete: bool | None = None,
    current_user: dict[str, Any] = Depends(require_user_management),
    db: Connection = Depends(get_db),
) -> AgentCredentialIssued:
    """Issue a credential. ``deny_ledger_delete`` is stored only when sent.

    Omitting the query leaves the user's current flag alone, so re-issuing
    Louis's credential does not take delete away.
    """
    target = _fetch_human(db, user_id)
    _require_outranks(current_user, target)
    if deny_ledger_delete is not None:
        db.execute(
            text("UPDATE users SET deny_ledger_delete = :denied WHERE id = :user_id"),
            {"denied": deny_ledger_delete, "user_id": user_id},
        )
    plaintext = issue_agent_credential(db, user_id)
    db.commit()
    return AgentCredentialIssued(user_id=user_id, agent_secret=plaintext)


@router.delete("/users/{user_id}/agent-credential", response_model=AgentCredentialRevoked)
def revoke_user_agent_credential(
    user_id: int,
    current_user: dict[str, Any] = Depends(require_user_management),
    db: Connection = Depends(get_db),
) -> AgentCredentialRevoked:
    target = _fetch_human(db, user_id)
    _require_outranks(current_user, target)
    revoke_agent_credential(db, user_id)
    db.commit()
    return AgentCredentialRevoked(user_id=user_id, revoked=True)
