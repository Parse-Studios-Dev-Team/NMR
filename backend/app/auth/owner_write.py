"""Owner write gate.

A household write is allowed for the account owner, that owner's own agent
credential, and a human admin or super_admin password session. Personal mode
also allows the bootstrap admin's agent. An editor
agent may assign or rebalance envelopes when the account that write touches
is linked to that editor in user_accounts. The same editor agent may POST or
PATCH a ledger row, delete one ledger row, import, or edit a scheduled template only when
NMR_LEDGER_WRITE_CARVEOUT lists that user's name and users.id for every
account the request touches and the token's credential is still live.
A user with deny_ledger_delete still passes this gate for a carved write;
the ledger route then refuses the delete. The flag defaults to false, so
an unflagged editor such as Louis keeps delete. NMR_FLOOR_WRITE_CARVEOUT
may name louis and that user's id for PUT /api/floor/policy only. That
route stores the Cash Floor and the emergency floor. Floor transfers stay
closed. A password editor, a viewer, arch, the automation
accountant, an unlisted account, and every other write are refused before
the route changes a row. Login, register, and agent auth stay open. Reads
stay open.
"""

from __future__ import annotations

import json
from urllib.parse import parse_qs

from sqlalchemy import text
from sqlalchemy.engine import Connection
from starlette.responses import JSONResponse
from starlette.routing import Match
from starlette.types import ASGIApp, Receive, Scope, Send

from app.auth.agent_credentials import credential_is_live, credential_issued_deployment
from app.auth.jwt import decode_access_token, token_credential_id, token_is_agent
from app.auth.personal_deployment import personal_household_owner_agent, personal_onboarding_write
from app.database import get_engine
from app.domain.floor_write_carveout import floor_writer_allowed
from app.domain.ledger_write_carveout import (
    CARVED_ENDPOINTS,
    carved_editor_category_id_allowed,
    editor_request_allowed,
    louis_categorize_allowed,
    louis_category_patch_allowed,
)

OWNER_WRITE_REFUSAL = {
    "status": 403,
    "code": "ACCESS_DENIED",
    "detail": "Access denied",
}

WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

# Unauthenticated identity. Not data writes.
IDENTITY_ENDPOINTS = frozenset({"login", "register", "agent_auth"})

# Clear-posted and reconcile keep their own refusal sentences and stay
# password-session only. The handlers enforce that.
PASSWORD_ONLY_ENDPOINTS = frozenset({"post_clear_posted", "post_statement_reconcile"})

# Human password sessions that may pass this gate. An agent token may pass
# only when it was issued for a user whose role is owner.
HUMAN_WRITE_ROLES = frozenset({"owner", "admin", "super_admin"})
OWNER_AGENT_ROLE = "owner"

# POST routes that read or render and do not INSERT, UPDATE, or DELETE.
READ_ENDPOINTS = frozenset(
    {
        "post_accountant_chat",
        "post_accountant_chat_stream",
        "post_what_if",
        "post_category_rule_explain",
        "post_categorize",
        "post_suggest",
        "post_suggest_month",
        "post_retro_plan",
        "post_export",
        "post_export_pdf",
        "post_month_package",
        "logout",
    }
)


def endpoint_kind(name: str) -> str:
    """identity, read, password-only, or write. Unknown names are writes."""
    if name in IDENTITY_ENDPOINTS:
        return "identity"
    if name in READ_ENDPOINTS:
        return "read"
    if name in PASSWORD_ONLY_ENDPOINTS:
        return "password-only"
    return "write"


# Envelope assign and the one-account rebalance. Not month close or category merge.
ENVELOPE_WRITE_ENDPOINTS = frozenset({"put_envelopes", "post_rebalance", "post_apply"})

# Cash Floor policy and the emergency floor. One route writes both.
# Floor transfers stay with the owner.
FLOOR_POLICY_WRITE_ENDPOINTS = frozenset({"put_policy"})

_POSTGRES_INT_MAX = 2_147_483_647


def may_write(user: dict, token: str) -> bool:
    """True for an owner, that owner's agent, or an admin password session.

    An editor agent is not a general writer. Envelope assign or rebalance is
    decided by the linked-account check. Ledger writes are decided by the
    credential carve-out.
    """
    if user.get("is_automation"):
        return False
    role = user.get("role")
    if not isinstance(role, str):
        return False
    try:
        agent = token_is_agent(token)
    except ValueError:
        return False
    if agent:
        return role == OWNER_AGENT_ROLE or personal_household_owner_agent(user, token)
    return role in HUMAN_WRITE_ROLES


def _as_account_id(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    if value <= 0 or value > _POSTGRES_INT_MAX:
        return None
    return value


def _json_object(raw: bytes) -> dict | None:
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(parsed, dict):
        return None
    return parsed


def _account_linked(conn: Connection, user_id: int, account_id: int) -> bool:
    """The account row exists and user_accounts grants it. Fail closed."""
    row = conn.execute(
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
    return row is not None


def _query_account(scope: Scope) -> tuple[bool, int | None]:
    """(present, id). An unusable query account id is (True, None)."""
    raw = scope.get("query_string") or b""
    if isinstance(raw, str):
        raw = raw.encode()
    if not raw:
        return False, None
    parsed = parse_qs(raw.decode("latin1"), keep_blank_values=True)
    if "account_id" not in parsed:
        return False, None
    values = parsed["account_id"]
    if len(values) != 1 or not values[0].strip().isdecimal():
        return True, None
    return True, _as_account_id(int(values[0]))


def _body_account_ids(body: dict) -> tuple[bool, list[int]]:
    """(invalid, ids). A named account id that is not a positive int is invalid."""
    ids: list[int] = []
    for key, value in body.items():
        if key != "account_id" and not str(key).endswith("_account_id"):
            continue
        parsed = _as_account_id(value)
        if parsed is None:
            return True, []
        ids.append(parsed)
    return False, ids


def _envelope_id(body: dict) -> tuple[bool, int | None]:
    """(present, id). Present and unusable is (True, None)."""
    if "envelope_id" not in body:
        return False, None
    return True, _as_account_id(body.get("envelope_id"))


def _proposal_id(body: dict | None) -> int | None:
    if not isinstance(body, dict) or "proposal_id" not in body:
        return None
    return _as_account_id(body.get("proposal_id"))


def _envelope_account(conn: Connection, envelope_id: int) -> int | None:
    row = conn.execute(
        text(
            """
            SELECT m.account_id
            FROM budget_envelopes e
            INNER JOIN budget_months m ON m.id = e.budget_month_id
            WHERE e.id = :envelope_id
            """
        ),
        {"envelope_id": envelope_id},
    ).fetchone()
    if row is None:
        return None
    return _as_account_id(row[0])


def editor_envelope_accounts_linked(
    conn: Connection,
    user_id: int,
    endpoint: str,
    body: dict | None,
    scope: Scope,
) -> bool:
    """True when this envelope write stays on one account linked to the editor.

    The account is the body's account_id, or the stored proposal account for
    apply. A query account_id, another account id, or an envelope row on a
    different account refuses the write. A missing id does not read a row.
    """
    if not isinstance(body, dict):
        return False
    query_present, query_account = _query_account(scope)
    if query_present and query_account is None:
        return False
    if endpoint in {"put_envelopes", "post_rebalance"}:
        invalid, account_ids = _body_account_ids(body)
        if invalid or len(set(account_ids)) != 1:
            return False
        account_id = account_ids[0]
        if query_present and query_account != account_id:
            return False
        envelope_present, envelope_id = _envelope_id(body)
        if envelope_present and envelope_id is None:
            return False
        if not _account_linked(conn, user_id, account_id):
            return False
        if envelope_present:
            owner = _envelope_account(conn, int(envelope_id))
            if owner is None or owner != account_id:
                return False
        return True
    if endpoint == "post_apply":
        proposal_id = _proposal_id(body)
        if proposal_id is None:
            return False
        row = conn.execute(
            text(
                """
                SELECT account_id, user_id
                FROM household_proposals
                WHERE id = :proposal_id
                """
            ),
            {"proposal_id": proposal_id},
        ).fetchone()
        if row is None or _as_account_id(row[1]) != user_id:
            return False
        account_id = _as_account_id(row[0])
        if account_id is None or not _account_linked(conn, user_id, account_id):
            return False
        invalid, account_ids = _body_account_ids(body)
        if invalid or any(named != account_id for named in account_ids):
            return False
        if query_present and query_account != account_id:
            return False
        envelope_present, envelope_id = _envelope_id(body)
        if envelope_present and (
            envelope_id is None or _envelope_account(conn, envelope_id) != account_id
        ):
            return False
        return True
    return False


def _envelope_write_qualified(endpoint: str, body: dict | None, scope: Scope) -> bool:
    """False when the body cannot name its account. That refusal reads no row."""
    if not isinstance(body, dict):
        return False
    query_present, query_account = _query_account(scope)
    if query_present and query_account is None:
        return False
    if endpoint in {"put_envelopes", "post_rebalance"}:
        invalid, account_ids = _body_account_ids(body)
        if invalid or len(set(account_ids)) != 1:
            return False
        if query_present and query_account != account_ids[0]:
            return False
        envelope_present, envelope_id = _envelope_id(body)
        if envelope_present and envelope_id is None:
            return False
        return True
    if endpoint == "post_apply":
        return _proposal_id(body) is not None
    return False


def _editor_envelope_allowed(user: dict, endpoint: str, scope: Scope, body: dict | None) -> bool:
    user_id = user.get("id")
    if not isinstance(user_id, int) or not _envelope_write_qualified(endpoint, body, scope):
        return False
    with get_engine().connect() as conn:
        return editor_envelope_accounts_linked(conn, user_id, endpoint, body, scope)


def _is_editor_agent(user: dict, token: str) -> bool:
    if user.get("is_automation") or user.get("role") != "editor":
        return False
    try:
        return token_is_agent(token)
    except ValueError:
        return False


async def _cache_body(receive: Receive) -> tuple[bytes, Receive]:
    chunks: list[bytes] = []
    extra: dict | None = None
    while True:
        message = await receive()
        if message["type"] != "http.request":
            extra = message
            break
        chunks.append(message.get("body", b""))
        if not message.get("more_body", False):
            break
    body = b"".join(chunks)
    sent = False

    async def replay() -> dict:
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        if extra is not None:
            return extra
        return await receive()

    return body, replay


def _bearer(scope: Scope) -> str | None:
    for key, value in scope.get("headers") or []:
        if key.lower() != b"authorization":
            continue
        prefix, _, token = value.decode("latin1").partition(" ")
        if prefix.lower() == "bearer" and token.strip():
            return token.strip()
        return None
    return None


def _load_user(user_id: int) -> dict | None:
    with get_engine().connect() as conn:
        row = conn.execute(
            text(
                """
                SELECT id, username, email, role, is_active, is_automation, created_at
                FROM users
                WHERE id = :user_id AND is_active = true
                """
            ),
            {"user_id": user_id},
        ).mappings().fetchone()
    if row is None:
        return None
    return dict(row)


def _caller(scope: Scope) -> tuple[str, dict] | None:
    """Bearer token and active user. None leaves 401 to the route."""
    token = _bearer(scope)
    if token is None:
        return None
    try:
        user_id = decode_access_token(token)
        credential_id = token_credential_id(token)
    except ValueError:
        return None
    issued: str | None = None
    if credential_id is not None:
        with get_engine().connect() as conn:
            if not credential_is_live(conn, user_id, credential_id):
                return None
            issued = credential_issued_deployment(conn, user_id, credential_id)
    user = _load_user(user_id)
    if user is None:
        return None
    try:
        agent = token_is_agent(token)
    except ValueError:
        agent = False
    if agent:
        user["agent_issued_deployment"] = issued
    return token, user


def _carveout_credential_id(conn: Connection, user_id: int, token: str) -> str | None:
    """Row id behind this token, after the NMR-575 live-credential check.

    The claim is not the allow key. ``credential_is_live`` has to accept it
    for this user, and the id used for the carve-out is that row's id.
    """
    try:
        claim = token_credential_id(token)
    except ValueError:
        return None
    if not isinstance(claim, str) or not claim or not credential_is_live(conn, user_id, claim):
        return None
    if not claim.isdecimal():
        return None
    row_id = int(claim)
    if row_id <= 0 or row_id > 2_147_483_647:
        return None
    return str(row_id)


def _louis_identity_ready(user: dict, token: str) -> tuple[int, str] | None:
    """Live louis editor agent, or None. The credential id is not the grant."""
    user_id = user.get("id")
    username = user.get("username")
    if not isinstance(user_id, int) or not isinstance(username, str):
        return None
    with get_engine().connect() as conn:
        if _carveout_credential_id(conn, user_id, token) is None:
            return None
    return user_id, username


def _louis_categorize_allowed(user: dict, token: str, body: dict | None) -> bool:
    ready = _louis_identity_ready(user, token)
    if ready is None:
        return False
    user_id, username = ready
    with get_engine().connect() as conn:
        return louis_categorize_allowed(conn, username, user_id, body)


def _carved_category_id_allowed(scope: Scope, body: dict | None) -> bool:
    """Visible category_id for this account, or no category_id on the patch."""
    with get_engine().connect() as conn:
        return carved_editor_category_id_allowed(conn, str(scope.get("path") or ""), body)


def _louis_category_patch_allowed(user: dict, token: str, scope: Scope, body: dict | None) -> bool:
    ready = _louis_identity_ready(user, token)
    if ready is None:
        return False
    user_id, username = ready
    with get_engine().connect() as conn:
        return louis_category_patch_allowed(
            conn, username, user_id, str(scope.get("path") or ""), body
        )


def _editor_carveout_allowed(user: dict, token: str, endpoint: str, scope: Scope, body: dict | None) -> bool:
    """Live credential, then the username and users.id, then every account.

    Both halves of the carve-out entry have to match this user row. The
    credential id is only the NMR-575 liveness check, so a re-issued
    credential keeps the grant and a revoked one never reaches it.
    """
    user_id = user.get("id")
    username = user.get("username")
    if not isinstance(user_id, int) or not isinstance(username, str):
        return False
    with get_engine().connect() as conn:
        if _carveout_credential_id(conn, user_id, token) is None:
            return False
        return editor_request_allowed(
            conn,
            user_id,
            username,
            endpoint,
            str(scope.get("path") or ""),
            body,
            _query_account(scope),
        )


def floor_policy_agent_allowed(user: dict, token: str) -> bool:
    """Louis's editor agent, the configured users.id, and a live credential.

    The floor row has no account. This does not open ledger, envelope, or
    floor-transfer writes.
    """
    if not _is_editor_agent(user, token):
        return False
    user_id = user.get("id")
    username = user.get("username")
    if not isinstance(user_id, int) or not floor_writer_allowed(username, user_id):
        return False
    with get_engine().connect() as conn:
        return _carveout_credential_id(conn, user_id, token) is not None


def refuse_authenticated_non_owner(scope: Scope) -> bool:
    """True when this signed-in caller may not write.

    Missing and invalid tokens are left for the route, which answers 401.
    The user row is the only query. An editor, a viewer, arch, automation,
    and an agent credential that is not the owner's are refused here.
    An editor agent's envelope assign or rebalance, and a carved ledger
    write, are decided by the middleware after this.
    """
    caller = _caller(scope)
    if caller is None:
        return False
    token, user = caller
    return not may_write(user, token)


class OwnerWriteMiddleware:
    """Refuse non-owner writes before the route changes a row.

    An editor agent assigning or rebalancing envelopes is read far enough
    to check user_accounts. A carved ledger or scheduled write is read far
    enough to check the live credential and every account it touches.
    PUT /api/floor/policy is read far enough to check the louis floor
    grant and the live credential. Anything else is refused with no write.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("method") not in WRITE_METHODS:
            await self.app(scope, receive, send)
            return
        endpoint = resolve_endpoint(scope)
        if endpoint is None or endpoint_kind(endpoint.__name__) != "write":
            await self.app(scope, receive, send)
            return
        caller = _caller(scope)
        if caller is None:
            await self.app(scope, receive, send)
            return
        token, user = caller
        if may_write(user, token):
            await self.app(scope, receive, send)
            return
        name = endpoint.__name__
        if personal_onboarding_write(user, endpoint):
            await self.app(scope, receive, send)
            return
        editor = _is_editor_agent(user, token)
        if editor and name in FLOOR_POLICY_WRITE_ENDPOINTS:
            if floor_policy_agent_allowed(user, token):
                await self.app(scope, receive, send)
                return
        elif editor and name == "post_categorize_rows":
            raw, receive = await _cache_body(receive)
            if _louis_categorize_allowed(user, token, _json_object(raw)):
                await self.app(scope, receive, send)
                return
        elif editor and name in CARVED_ENDPOINTS:
            raw, receive = await _cache_body(receive)
            parsed = _json_object(raw)
            if _editor_carveout_allowed(user, token, name, scope, parsed):
                if name != "patch_ledger" or _carved_category_id_allowed(scope, parsed):
                    await self.app(scope, receive, send)
                    return
            if name == "patch_ledger" and _louis_category_patch_allowed(user, token, scope, parsed):
                await self.app(scope, receive, send)
                return
        elif editor and name in ENVELOPE_WRITE_ENDPOINTS:
            raw, receive = await _cache_body(receive)
            parsed = _json_object(raw)
            if _editor_envelope_allowed(user, name, scope, parsed):
                await self.app(scope, receive, send)
                return
        response = JSONResponse(status_code=403, content=OWNER_WRITE_REFUSAL)
        await response(scope, receive, send)


def resolve_endpoint(scope: Scope):
    """The route function Starlette would call, or None when the method does not match."""
    app = scope.get("app")
    if app is None:
        return None
    router = getattr(app, "router", None)
    routes = getattr(router, "routes", None)
    if not routes:
        return None
    for route in routes:
        matches = getattr(route, "matches", None)
        if matches is None:
            continue
        try:
            match, child = matches(scope)
        except (ValueError, TypeError):
            continue
        if match == Match.FULL and child.get("endpoint") is not None:
            return child["endpoint"]
    return None
