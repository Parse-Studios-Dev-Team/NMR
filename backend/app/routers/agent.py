"""AGENT_SECRET → JWT. Same pattern as v1, against the V2 API."""

import hmac
import os
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.auth.agent_credentials import (
    OWNER_AGENT_EXAMPLE,
    AGENT_SECRET_NAMES,
    active_agent_credential,
    configured_agent_secret,
    env_credential_id,
)
from app.auth.jwt import create_access_token
from app.auth.token_revoke import user_token_version
from app.database import get_db

router = APIRouter(prefix="/api/agent")


class AgentAuthRequest(BaseModel):
    agent_secret: str


class AgentAuthResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    credential_id: str


def _matches(provided: str, expected: str | None) -> bool:
    if not expected:
        return False
    try:
        return hmac.compare_digest(provided, expected)
    except ValueError:
        return False


def _env_credential_id(provided: str) -> str | None:
    """Fingerprint of NMR_AGENT_SECRET or NMR_AGENT_SECRET_PREV. Not the secret."""
    for name in AGENT_SECRET_NAMES:
        if _matches(provided, configured_agent_secret(name)):
            return env_credential_id(provided)
    return None


def _issued(db: Connection, user_id: int, credential_id: str) -> dict[str, Any]:
    return {
        "access_token": create_access_token(
            user_id,
            agent=True,
            credential_id=credential_id,
            token_version=user_token_version(db, user_id),
        ),
        "token_type": "bearer",
        "credential_id": credential_id,
    }


@router.post("/auth", response_model=AgentAuthResponse)
def agent_auth(payload: AgentAuthRequest, db: Connection = Depends(get_db)) -> dict[str, Any]:
    if payload.agent_secret.strip() == OWNER_AGENT_EXAMPLE:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid agent secret")
    env_credential = _env_credential_id(payload.agent_secret)
    if env_credential is not None:
        return _automation_token(db, env_credential)

    found = active_agent_credential(db, payload.agent_secret)
    if found is not None:
        user_id, credential_id = found
        return _issued(db, user_id, credential_id)

    if "NMR_AGENT_SECRET" not in os.environ:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="NMR_AGENT_SECRET is not configured",
        )
    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid agent secret")


def _automation_token(db: Connection, credential_id: str) -> dict[str, Any]:
    row = db.execute(
        text(
            """
            SELECT id FROM users
            WHERE is_automation = true AND is_active = true
            ORDER BY id
            LIMIT 1
            """
        )
    ).fetchone()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="No automation user configured for agent auth",
        )
    return _issued(db, int(row[0]), credential_id)
