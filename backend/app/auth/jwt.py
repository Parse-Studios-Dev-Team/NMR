"""JWT create/verify with PyJWT. HS256 only."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import jwt
from jwt.exceptions import InvalidTokenError

from app.config import get_settings


# ALGORITHM in the environment is ignored. HS256 is the only accepted JWT algorithm.
_JWT_ALGORITHM = "HS256"

AGENT_CLAIM = "agt"
# Stable id of the agent credential that minted this token. Not a token hash.
CREDENTIAL_CLAIM = "cid"


def create_access_token(
    user_id: int,
    *,
    agent: bool = False,
    credential_id: str | None = None,
    token_version: int = 0,
) -> str:
    """``agent=True`` marks a token minted from an agent secret (T14).

    An agent token writes when it was issued for an account owner, on that
    owner's linked accounts. In personal mode the bootstrap admin's agent
    writes too: that login is the household owner. An editor agent's token may assign or rebalance
    envelopes on accounts linked in user_accounts. The same editor token may
    write a ledger row only when NMR_LEDGER_WRITE_CARVEOUT lists this
    user's username and users.id for every account that write touches
    and this credential is still live. Every other agent
    token is read-only.
    Agent tokens cannot approve account access grants or offboard a client.
    """
    settings = get_settings()
    expire = datetime.now(UTC) + timedelta(minutes=settings.access_token_expire_minutes)
    claims: dict[str, object] = {
        "sub": str(user_id),
        "exp": expire,
        "jti": str(uuid4()),
        "tv": int(token_version),
    }
    if agent:
        claims[AGENT_CLAIM] = True
    if credential_id:
        claims[CREDENTIAL_CLAIM] = credential_id
    return jwt.encode(claims, settings.secret_key, algorithm=_JWT_ALGORITHM)


def _payload(token: str) -> dict:
    settings = get_settings()
    try:
        payload = jwt.decode(token, settings.secret_key, algorithms=[_JWT_ALGORITHM])
    except InvalidTokenError as exc:
        raise ValueError("Invalid token") from exc
    if not isinstance(payload, dict):
        raise ValueError("Invalid token")
    return payload


def decode_access_payload(token: str) -> dict:
    """Verified claims. Missing jti or tv is an invalid token."""
    payload = _payload(token)
    jti = payload.get("jti")
    version = payload.get("tv")
    if not isinstance(jti, str) or not jti.strip():
        raise ValueError("Invalid token")
    if not isinstance(version, int):
        raise ValueError("Invalid token")
    return payload


def decode_access_token(token: str) -> int:
    subject = decode_access_payload(token).get("sub")
    if subject is None:
        raise ValueError("Invalid token")
    return int(subject)


def token_jti(token: str) -> str:
    return str(decode_access_payload(token)["jti"]).strip()


def token_version_claim(token: str) -> int:
    return int(decode_access_payload(token)["tv"])


def token_expires_at(token: str) -> datetime:
    exp = decode_access_payload(token).get("exp")
    if isinstance(exp, datetime):
        return exp if exp.tzinfo is not None else exp.replace(tzinfo=UTC)
    if isinstance(exp, (int, float)):
        return datetime.fromtimestamp(exp, UTC)
    raise ValueError("Invalid token")


def token_is_agent(token: str) -> bool:
    return bool(_payload(token).get(AGENT_CLAIM))


def token_credential_id(token: str) -> str | None:
    """The signed credential id for an agent token.

    None is a password session. An agent token with no id is an empty string,
    the same shape as an id this server never issued. The carve-out does not
    treat this string as authority until credential_is_live accepts it.
    """
    payload = _payload(token)
    if not payload.get(AGENT_CLAIM):
        return None
    raw = payload.get(CREDENTIAL_CLAIM)
    if not isinstance(raw, str):
        return ""
    return raw.strip()
