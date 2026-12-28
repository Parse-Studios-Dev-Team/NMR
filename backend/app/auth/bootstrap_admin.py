"""The published bootstrap admin stops working outside personal mode.

Rows stay. Login and already issued tokens stop, and agent credentials for
that user are revoked, when the stored password is still the example.
"""

from __future__ import annotations

import os

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

from app.auth.password import verify_password
from app.auth.personal_deployment import _loopback_bind, personal_deployment
from app.committed_secrets import PUBLISHED_ADMIN_PASSWORDS
from app.config import get_settings


def _published_bootstrap_user_id(db: Connection) -> int | None:
    """Bootstrap user id when the stored password is still the published example."""
    username = get_settings().default_admin_username
    row = db.execute(
        text(
            """
            SELECT id, password_hash
            FROM users
            WHERE username = :username
              AND is_automation = false
            """
        ),
        {"username": username},
    ).fetchone()
    if row is None or not any(
        verify_password(password, row[1]) for password in PUBLISHED_ADMIN_PASSWORDS
    ):
        return None
    return int(row[0])


def disable_published_bootstrap_admin(engine: Engine) -> None:
    """Deactivate the example admin after a flip out of personal mode.

    A bootstrap admin whose password is no longer the published example is
    left alone. Nothing is deleted.
    """
    if personal_deployment():
        return
    with engine.begin() as db:
        user_id = _published_bootstrap_user_id(db)
        if user_id is None:
            return
        db.execute(
            text("UPDATE users SET is_active = false WHERE id = :user_id"),
            {"user_id": user_id},
        )
        db.execute(
            text(
                """
                UPDATE user_agent_credentials
                SET revoked_at = now()
                WHERE user_id = :user_id AND revoked_at IS NULL
                """
            ),
            {"user_id": user_id},
        )


def refuse_published_admin_on_lan(engine: Engine) -> None:
    """Personal mode on a non-loopback bind refuses the published admin hash.

    The env secret can already be replaced while the stored hash is still the
    example. The row stays. Change that password before listening on the LAN.
    """
    if not personal_deployment():
        return
    host = (os.environ.get("NMR_BIND_HOST") or "127.0.0.1").strip() or "127.0.0.1"
    if _loopback_bind(host):
        return
    with engine.connect() as db:
        if _published_bootstrap_user_id(db) is None:
            return
    raise RuntimeError(
        "personal mode refuses a non-loopback NMR_BIND_HOST while the bootstrap "
        "admin password is still the published example. Change that password first."
    )
