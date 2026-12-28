"""Shared parser for username#users.id=account carve-outs.

NMR_LEDGER_WRITE_CARVEOUT and NMR_RECONCILE_CARVEOUT use this format.
A credential id is not a key. Empty, whitespace, a wildcard, a missing
``#``, or any malformed segment grants nothing. Names are exact: no trim,
no case fold, and no extra spaces.
"""

from __future__ import annotations

import hashlib
import hmac

_LABEL = b"nmr-ledger-write-carveout-v1"
_MAX_NAME = 256
POSTGRES_INT_MAX = 2_147_483_647


def parse_carveout(raw: str | None) -> tuple[tuple[str, int, int], ...]:
    """Exact ``name#user_id=account`` triples, or nothing.

    Empty and whitespace-only grant nothing. One bad segment, a wildcard, a
    missing name or id, or any space fails the whole value closed. Segments
    are not trimmed.
    """
    if raw is None or raw == "" or raw.strip() == "":
        return ()
    if any(char.isspace() for char in raw) or "*" in raw:
        return ()
    parts = raw.split(",")
    if not parts or any(part == "" for part in parts):
        return ()
    found: list[tuple[str, int, int]] = []
    for part in parts:
        parsed = _entry(part)
        if parsed is None:
            return ()
        found.append(parsed)
    return tuple(found)


def pair_allowed(
    username: object,
    user_id: object,
    account_id: object,
    pairs: tuple[tuple[str, int, int], ...],
) -> bool:
    """Constant-time membership of one exact (username, user id, account) triple.

    The name is not stripped and not case-folded. ``"louis"`` does not match
    ``"Louis"``, ``"louis "``, or ``"lou"``. The user id and the account must
    be ints. A matching name with a different user id does not match.
    """
    if (
        isinstance(username, str)
        and _username_text(username)
        and type(user_id) is int
        and 0 < user_id <= POSTGRES_INT_MAX
    ):
        key = f"{username}#{user_id}"
    else:
        key = ""
    account = account_id if type(account_id) is int and 0 < account_id <= POSTGRES_INT_MAX else None
    left = _mac(key)
    ok = 0
    for allowed_name, allowed_user, allowed_account in pairs:
        key_ok = hmac.compare_digest(left, _mac(f"{allowed_name}#{allowed_user}"))
        acct_ok = account is not None and account == allowed_account
        ok |= int(key_ok) & int(acct_ok)
    return ok == 1


def _entry(part: str) -> tuple[str, int, int] | None:
    """One ``name#user_id=account`` segment, or None when it is partial."""
    if part.count("=") != 1 or part.count("#") != 1:
        return None
    left, account_text = part.split("=", 1)
    username, user_text = left.split("#", 1)
    account = _account_text(account_text)
    user_id = _account_text(user_text)
    if account is None or user_id is None or not _username_text(username):
        return None
    return username, user_id, account


def _username_text(value: str) -> bool:
    if not value or len(value) > _MAX_NAME:
        return False
    if any(char.isspace() for char in value) or "*" in value or "=" in value or "#" in value:
        return False
    return True


def _account_text(value: str) -> int | None:
    if not value.isdecimal():
        return None
    if str(int(value)) != value:
        return None
    account = int(value)
    if account <= 0 or account > POSTGRES_INT_MAX:
        return None
    return account


def _mac(value: str) -> bytes:
    return hmac.new(_LABEL, value.encode("utf-8"), hashlib.sha256).digest()
