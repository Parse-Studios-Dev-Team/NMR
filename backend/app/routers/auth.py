"""Login, gated public register, and current user."""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.auth.deps import bearer_scheme, get_current_user
from app.auth.jwt import create_access_token, token_expires_at, token_jti
from app.auth.login_rate_limit import check_login_rate_limit
from app.auth.password import verify_password
from app.auth.token_revoke import revoke_jti
from app.config import get_settings
from app.database import get_db
from app.models.auth import Token, UserLogin, UserRegister, UserResponse

router = APIRouter(prefix="/api/auth")


@router.post("/register")
def register(_payload: UserRegister) -> None:
    if not get_settings().public_registration_enabled:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Registration is disabled")
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Registration is disabled")


@router.post("/login", response_model=Token)
def login(payload: UserLogin, request: Request, db: Connection = Depends(get_db)) -> Token:
    check_login_rate_limit(request, payload.username)
    row = db.execute(
        text(
            """
            SELECT id, password_hash, is_active, is_automation, token_version
            FROM users
            WHERE username = :username OR lower(email) = lower(:username)
            """
        ),
        {"username": payload.username},
    ).mappings().fetchone()
    if (
        row is None
        or row["is_automation"]
        or not verify_password(payload.password, row["password_hash"])
    ):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")
    if not row["is_active"]:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found or inactive")
    return Token(
        access_token=create_access_token(row["id"], token_version=int(row["token_version"] or 0))
    )


@router.post("/logout")
def logout(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    current_user: dict[str, Any] = Depends(get_current_user),
    db: Connection = Depends(get_db),
) -> dict[str, str]:
    if credentials is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")
    revoke_jti(
        db,
        token_jti(credentials.credentials),
        int(current_user["id"]),
        token_expires_at(credentials.credentials),
    )
    db.commit()
    return {"status": "ok"}


@router.get("/me", response_model=UserResponse)
def me(current_user: dict[str, Any] = Depends(get_current_user)) -> UserResponse:
    created_at = current_user["created_at"]
    return UserResponse(
        id=current_user["id"],
        username=current_user["username"],
        email=current_user["email"],
        role=current_user["role"],
        is_active=current_user["is_active"],
        is_automation=bool(current_user.get("is_automation")),
        created_at=created_at.isoformat() if hasattr(created_at, "isoformat") else str(created_at),
    )
