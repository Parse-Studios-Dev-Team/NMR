"""Keep agent tokens off unmasked human ledger HTTP. MCP uses /api/mcp."""

from __future__ import annotations

from fastapi import Request
from fastapi.responses import JSONResponse
from sqlalchemy import text
from starlette.types import ASGIApp, Receive, Scope, Send

from app.auth.agent_credentials import credential_is_live
from app.auth.jwt import decode_access_payload, token_credential_id, token_is_agent
from app.auth.token_revoke import jti_is_revoked
from app.database import get_engine

AGENT_UNMASKED_REFUSAL = {
    "detail": "Agent tokens cannot read unmasked ledger HTTP endpoints",
}
MCP_PREFIX = "/api/mcp"
HUMAN_READ_PREFIXES = ("/api/ledger", "/api/accounts")


def _bearer_token(request: Request) -> str | None:
    header = request.headers.get("authorization") or ""
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return None
    return token.strip()


def _agent_token(request: Request) -> bool:
    token = _bearer_token(request)
    if token is None:
        return False
    try:
        return token_is_agent(token)
    except ValueError:
        return False


def _live_agent_token(token: str) -> bool:
    """True only for a currently accepted agent session.

    A revoked, deactivated, or otherwise invalid token falls through so the
    route can still answer 401.
    """
    try:
        payload = decode_access_payload(token)
        user_id = int(payload["sub"])
        if not token_is_agent(token):
            return False
    except (ValueError, KeyError, TypeError):
        return False
    engine = get_engine()
    with engine.connect() as db:
        if jti_is_revoked(db, str(payload["jti"])):
            return False
        credential_id = token_credential_id(token)
        if credential_id is not None and not credential_is_live(db, user_id, credential_id):
            return False
        row = db.execute(
            text(
                """
                SELECT is_active, token_version
                FROM users
                WHERE id = :user_id
                """
            ),
            {"user_id": user_id},
        ).mappings().fetchone()
        if row is None or not row["is_active"]:
            return False
        if int(row["token_version"]) != int(payload["tv"]):
            return False
    return True


def _human_unmasked_read(path: str) -> bool:
    return path == "/api/ledger" or path.startswith("/api/ledger/") or path == "/api/accounts" or path.startswith(
        "/api/accounts/"
    )


class AgentLedgerGateMiddleware:
    """Rewrite MCP privacy-gate reads, and 403 live agent tokens on human ledger GETs."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request = Request(scope, receive)
        path = request.url.path
        if path == MCP_PREFIX or path.startswith(MCP_PREFIX + "/"):
            if not _agent_token(request):
                response = JSONResponse(
                    status_code=403,
                    content={"detail": "MCP routes need an agent token"},
                )
                await response(scope, receive, send)
                return
            rewritten = "/api" + path[len(MCP_PREFIX) :]
            scope = dict(scope)
            scope["path"] = rewritten
            if "raw_path" in scope:
                scope["raw_path"] = rewritten.encode("utf-8")
            await self.app(scope, receive, send)
            return
        token = _bearer_token(request)
        if (
            request.method == "GET"
            and _human_unmasked_read(path)
            and token is not None
            and _live_agent_token(token)
        ):
            response = JSONResponse(status_code=403, content=AGENT_UNMASKED_REFUSAL)
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)
