"""Floor-policy write for the louis editor agent.

``NMR_FLOOR_WRITE_CARVEOUT`` is ``louis#<users.id>`` pairs, separated by
commas. The username is fixed: another name in the value grants nothing,
including a value that also names louis. The id is ``users.id``, not a
credential id. Re-issuing a credential keeps the grant. Renaming louis,
renaming someone else to louis, or deleting and recreating the user does
not. A live credential is still required before this list is consulted.

Unset, empty, whitespace, a wildcard, a space, or any malformed value
grants nothing. There is no account id. The floor row is household-wide.
Settings reads the process environment. No API can set or widen it.

The example shape is not a secret:

    NMR_FLOOR_WRITE_CARVEOUT=louis#15
"""

from __future__ import annotations

import hashlib
import hmac

from app.config import get_settings
from app.domain.carveout_pairs import POSTGRES_INT_MAX

ENV = "NMR_FLOOR_WRITE_CARVEOUT"
FLOOR_WRITER_USERNAME = "louis"

_LABEL = b"nmr-floor-write-carveout-v1"


def parse_louis_ids(raw: str | None) -> tuple[int, ...]:
    """Exact ``louis#user_id`` pairs, or nothing.

    One bad segment fails the whole value closed. Names are exact: no trim
    and no case fold.
    """
    if raw is None or raw == "" or raw.strip() == "":
        return ()
    if any(char.isspace() for char in raw) or "*" in raw:
        return ()
    parts = raw.split(",")
    if not parts or any(part == "" for part in parts):
        return ()
    found: list[int] = []
    for part in parts:
        parsed = _louis_id(part)
        if parsed is None:
            return ()
        found.append(parsed)
    return tuple(found)


def floor_writer_allowed(username: object, user_id: object) -> bool:
    """True when this row is the configured louis user.

    The name is not stripped and not case-folded. A bool is not an id.
    """
    ids = parse_louis_ids(get_settings().nmr_floor_write_carveout)
    if (
        isinstance(username, str)
        and type(user_id) is int
        and 0 < user_id <= POSTGRES_INT_MAX
    ):
        key = _mac(f"{username}#{user_id}")
    else:
        key = _mac("")
    ok = 0
    for allowed_id in ids:
        ok |= int(hmac.compare_digest(key, _mac(f"{FLOOR_WRITER_USERNAME}#{allowed_id}")))
    return ok == 1


def _louis_id(part: str) -> int | None:
    prefix = f"{FLOOR_WRITER_USERNAME}#"
    if not part.startswith(prefix):
        return None
    text = part[len(prefix) :]
    if not text.isdecimal() or str(int(text)) != text:
        return None
    value = int(text)
    if value <= 0 or value > POSTGRES_INT_MAX:
        return None
    return value


def _mac(value: str) -> bytes:
    return hmac.new(_LABEL, value.encode("utf-8"), hashlib.sha256).digest()
