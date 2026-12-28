"""Durable JWT revocation. Logout stores a jti. User-wide events bump token_version."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import text
from sqlalchemy.engine import Connection


def user_token_version(db: Connection, user_id: int) -> int:
    row = db.execute(
        text("SELECT token_version FROM users WHERE id = :user_id"),
        {"user_id": user_id},
    ).fetchone()
    if row is None or row[0] is None:
        return 0
    return int(row[0])


def bump_token_version(db: Connection, user_id: int) -> None:
    db.execute(
        text(
            """
            UPDATE users
            SET token_version = token_version + 1
            WHERE id = :user_id
            """
        ),
        {"user_id": user_id},
    )


def revoke_jti(db: Connection, jti: str, user_id: int, expires_at: datetime) -> None:
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=UTC)
    db.execute(
        text(
            """
            INSERT INTO revoked_access_tokens (jti, user_id, expires_at)
            VALUES (:jti, :user_id, :expires_at)
            ON CONFLICT (jti) DO NOTHING
            """
        ),
        {"jti": jti, "user_id": user_id, "expires_at": expires_at},
    )


def jti_is_revoked(db: Connection, jti: str) -> bool:
    row = db.execute(
        text("SELECT 1 FROM revoked_access_tokens WHERE jti = :jti"),
        {"jti": jti},
    ).fetchone()
    return row is not None
