"""Every account query joins user_accounts. Foreign account → 403."""

import os
from contextvars import ContextVar

from fastapi import HTTPException, status
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.auth.personal_deployment import household_owner_usernames

# Comma-separated account ids. Unset, empty, or any bad token is an empty set.
HOUSEHOLD_IDS_ENV = "NMR_HOUSEHOLD_ACCOUNT_IDS"
_household_limit: ContextVar[bool] = ContextVar("nmr_household_limit", default=False)


def grant_created_account(db: Connection, account_id: int, creator_id: int) -> None:
    """Grant a new account to the creator, household peers, and automation.

    Household peers are users who already share any other account with the
    creator. Unlinked users stay unlinked. Users with an active per-user agent
    credential are not auto-shared; an admin grants them explicitly. Automation
    is always granted.
    """
    db.execute(
        text(
            """
            INSERT INTO user_accounts (user_id, account_id)
            VALUES (:user_id, :account_id)
            ON CONFLICT (user_id, account_id) DO NOTHING
            """
        ),
        {"user_id": creator_id, "account_id": account_id},
    )
    db.execute(
        text(
            """
            INSERT INTO user_accounts (user_id, account_id)
            SELECT DISTINCT peer.user_id, :account_id
            FROM user_accounts mine
            INNER JOIN user_accounts peer ON peer.account_id = mine.account_id
            WHERE mine.user_id = :creator_id
              AND mine.account_id <> :account_id
              AND NOT EXISTS (
                SELECT 1
                FROM user_agent_credentials cred
                WHERE cred.user_id = peer.user_id
                  AND cred.revoked_at IS NULL
              )
            ON CONFLICT (user_id, account_id) DO NOTHING
            """
        ),
        {"account_id": account_id, "creator_id": creator_id},
    )
    db.execute(
        text(
            """
            INSERT INTO user_accounts (user_id, account_id)
            SELECT id, :account_id
            FROM users
            WHERE is_automation = true
            ON CONFLICT (user_id, account_id) DO NOTHING
            """
        ),
        {"account_id": account_id},
    )


def grant_personal_automation_account(db: Connection, account_id: int, creator_id: int) -> None:
    """Grant an automation-created personal account to that user and configured owners.

    Peers who merely share some other account with automation are not granted.
    ``NMR_HOUSEHOLD_OWNERS`` is a comma-separated list of exact usernames.
    """
    db.execute(
        text(
            """
            INSERT INTO user_accounts (user_id, account_id)
            VALUES (:user_id, :account_id)
            ON CONFLICT (user_id, account_id) DO NOTHING
            """
        ),
        {"user_id": creator_id, "account_id": account_id},
    )
    for username in household_owner_usernames():
        db.execute(
            text(
                """
                INSERT INTO user_accounts (user_id, account_id)
                SELECT id, :account_id
                FROM users
                WHERE username = :username
                  AND role IN ('owner', 'admin', 'super_admin')
                  AND is_automation = false
                ON CONFLICT (user_id, account_id) DO NOTHING
                """
            ),
            {"account_id": account_id, "username": username},
        )


def user_owns_account(db: Connection, user_id: int, account_id: int) -> bool:
    row = db.execute(
        text(
            """
            SELECT 1
            FROM user_accounts
            WHERE user_id = :user_id AND account_id = :account_id
            """
        ),
        {"user_id": user_id, "account_id": account_id},
    ).fetchone()
    return row is not None


def agent_hides_business(user: dict) -> bool:
    """Agent and automation sessions only receive the household allow list."""
    return bool(user.get("is_automation") or user.get("is_agent"))


def household_account_ids() -> frozenset[int]:
    """Ids that an agent session may receive. Anything else stays hidden.

    Unset, blank, a trailing comma, zero, or a non-integer token is an empty
    set, which fails closed. Only ASCII digits count. A superscript, an
    Arabic-Indic digit, or any other unicode number fails the whole value
    closed instead of raising.
    """
    raw = os.environ.get(HOUSEHOLD_IDS_ENV)
    if raw is None or not raw.strip():
        return frozenset()
    found: list[int] = []
    for piece in raw.split(","):
        token = piece.strip()
        if not token.isascii() or not token.isdecimal():
            return frozenset()
        try:
            value = int(token)
        except ValueError:
            return frozenset()
        if value <= 0:
            return frozenset()
        found.append(value)
    return frozenset(found)


def bind_household_limit(active: bool) -> None:
    """Agent and automation requests set this before the handler runs."""
    _household_limit.set(active)


def household_limit_active() -> bool:
    return _household_limit.get()


def household_account_visible(account_id: int) -> bool:
    """Password sessions see every owned account. Agent sessions see the list."""
    if not household_limit_active():
        return True
    return account_id in household_account_ids()


def session_can_see_account(db: Connection, user_id: int, account_id: int) -> bool:
    """Owned by this user, and inside the household allow list when that limit is on."""
    return user_owns_account(db, user_id, account_id) and household_account_visible(account_id)


def household_account_predicate(column: str) -> tuple[str, dict[str, int]]:
    """SQL fragment for ``column``. ``true`` when this session is not limited.

    An empty allow list is ``false``, so the query returns no rows.
    """
    if not household_limit_active():
        return "true", {}
    ids = sorted(household_account_ids())
    if not ids:
        return "false", {}
    params: dict[str, int] = {}
    parts: list[str] = []
    for index, account_id in enumerate(ids):
        key = f"nmr_household_{index}"
        parts.append(f"{column} = :{key}")
        params[key] = account_id
    return "(" + " OR ".join(parts) + ")", params


def apply_household_account_limit(
    clauses: list[str], params: dict[str, object], column: str
) -> None:
    fragment, extra = household_account_predicate(column)
    if fragment == "true":
        return
    clauses.append(fragment)
    params.update(extra)


def account_labels(db: Connection, account_id: int) -> dict[str, str]:
    row = db.execute(
        text("SELECT name, type FROM accounts WHERE id = :account_id"),
        {"account_id": account_id},
    ).mappings().one()
    return {"account_name": row["name"], "account_type": row["type"]}


def require_owned_account(
    db: Connection, user_id: int, account_id: int, *, hide_business: bool = False
) -> None:
    """403 when the user does not own the account, or an agent may not see it.

    ``hide_business`` is kept so existing callers still compile. The column is
    not the filter. Agent sessions use ``NMR_HOUSEHOLD_ACCOUNT_IDS``.
    """
    del hide_business
    row = db.execute(
        text(
            """
            SELECT 1
            FROM accounts a
            INNER JOIN user_accounts ua ON ua.account_id = a.id
            WHERE a.id = :account_id AND ua.user_id = :user_id
            """
        ),
        {"account_id": account_id, "user_id": user_id},
    ).fetchone()
    if row is None or not household_account_visible(account_id):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")
