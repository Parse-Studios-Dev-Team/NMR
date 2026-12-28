import json
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware

from app.auth.agent_credentials import ensure_bootstrap_owner_agent, validate_agent_secrets
from app.auth.agent_http import AgentLedgerGateMiddleware
from app.auth.bootstrap_admin import (
    disable_published_bootstrap_admin,
    refuse_published_admin_on_lan,
)
from app.auth.cleartext_lan import CLEARTEXT_LAN_DETAIL, request_refuses_cleartext_credentials
from app.auth.personal_deployment import enforce_deployment
from app.committed_secrets import validate_published_examples
from app.auth.owner_write import (
    OWNER_WRITE_REFUSAL,
    OwnerWriteMiddleware,
    endpoint_kind,
    resolve_endpoint,
)
from app.config import openapi_route_options
from app.database import get_engine
from app.routers import client_access as client_access_router
from app.routers import retro_reconcile as retro_reconcile_router
from app.routers import (
    accountant,
    accounts,
    admin,
    agent,
    auth,
    budget_guard,
    budget_months,
    categories,
    category_rules,
    connection,
    debts,
    envelopes,
    export,
    floor,
    health,
    ledger,
    month_package,
    morning_snapshot,
    ops_backup,
    privacy,
    projection,
    rag,
    runway,
    scheduled,
    statements,
)
from app.database import create_migration_engine, retry_startup_connect
from app.domain.scheduled_sweep import DailySweep, sweep_enabled
from app.schema import apply_schema


def _apply_startup_schema() -> None:
    migration_engine = create_migration_engine()
    try:
        apply_schema(migration_engine)
        disable_published_bootstrap_admin(migration_engine)
        refuse_published_admin_on_lan(migration_engine)
        ensure_bootstrap_owner_agent(migration_engine)
    finally:
        migration_engine.dispose()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    enforce_deployment()
    validate_published_examples()
    validate_agent_secrets()
    retry_startup_connect(_apply_startup_schema)
    # Keep the forecast window materialized without waiting for a page visit.
    sweeper = DailySweep(get_engine) if sweep_enabled() else None
    if sweeper is not None:
        sweeper.start()
    try:
        yield
    finally:
        if sweeper is not None:
            sweeper.stop()


app = FastAPI(title="NMR-V2", lifespan=lifespan, **openapi_route_options())


@app.exception_handler(HTTPException)
async def uniform_unowned_write(request: Request, exc: HTTPException):
    """An account the caller does not own is the same refusal as any other non-owner write."""
    endpoint = resolve_endpoint(request.scope)
    kind = endpoint_kind(getattr(endpoint, "__name__", "")) if endpoint is not None else ""
    if exc.status_code == 403 and exc.detail == "Access denied" and kind == "write":
        return JSONResponse(status_code=403, content=OWNER_WRITE_REFUSAL)
    return await http_exception_handler(request, exc)


SERVER_ONLY_BODY_KEYS = frozenset({"approved_by", "approved_by_user_id", "approval_id"})


def _contains_server_only(value: object) -> str | None:
    if isinstance(value, dict):
        for key, item in value.items():
            if key in SERVER_ONLY_BODY_KEYS:
                return "approved_by"
            if key == "action" and item == "recategorize":
                return "recategorize"
            found = _contains_server_only(item)
            if found:
                return found
    elif isinstance(value, list):
        for item in value:
            found = _contains_server_only(item)
            if found:
                return found
    return None


@app.middleware("http")
async def reject_client_approvals(request: Request, call_next):
    """Approvals are server-side only; clients/agents may not send approved_by or recategorize."""
    if request.method in {"POST", "PUT", "PATCH"} and "json" in (request.headers.get("content-type") or ""):
        raw = await request.body()
        if raw:
            try:
                body = json.loads(raw)
            except ValueError:
                body = None
            found = _contains_server_only(body)
            if found == "approved_by":
                return JSONResponse(status_code=400, content={"detail": "approved_by is set by the server only"})
            if found == "recategorize":
                return JSONResponse(status_code=403, content={"detail": "recategorize is not allowed from clients or agents"})
    return await call_next(request)


@app.middleware("http")
async def refuse_cleartext_lan_credentials(request: Request, call_next):
    """Home-network HTTP must not carry a login or a bearer token."""
    if request_refuses_cleartext_credentials(request):
        return JSONResponse(status_code=403, content={"detail": CLEARTEXT_LAN_DETAIL})
    return await call_next(request)


app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:3010",
        "http://127.0.0.1:3010",
        "http://localhost:3011",
        "http://127.0.0.1:3011",
        "http://localhost:3012",
        "http://127.0.0.1:3012",
    ],
    allow_origin_regex=(
        r"https?://("
        r"localhost|127\.0\.0\.1|"
        r"192\.168\.\d{1,3}\.\d{1,3}|"
        r"10\.\d{1,3}\.\d{1,3}\.\d{1,3}|"
        r"172\.(1[6-9]|2\d|3[0-1])\.\d{1,3}\.\d{1,3}"
        r")(:\d+)?"
    ),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
# Outermost. Non-owner writes are refused before the route. An editor agent
# envelope write is read far enough to check the account. Ledger writes are not.
app.add_middleware(OwnerWriteMiddleware)
# After owner-write in add order, so this gate is outermost and can rewrite
# MCP privacy-gate paths before routing.
app.add_middleware(AgentLedgerGateMiddleware)
app.include_router(health.router)
app.include_router(connection.router)
app.include_router(privacy.router)
app.include_router(auth.router)
app.include_router(agent.router)
app.include_router(admin.router)
app.include_router(client_access_router.router)
app.include_router(accountant.router)
app.include_router(accounts.router)
app.include_router(debts.router)
app.include_router(ledger.router)
app.include_router(scheduled.router)
app.include_router(projection.router)
app.include_router(runway.router)
app.include_router(envelopes.router)
app.include_router(morning_snapshot.router)
app.include_router(budget_guard.router)
app.include_router(floor.router)
app.include_router(budget_months.router)
app.include_router(categories.router)
app.include_router(category_rules.router)
app.include_router(statements.router)
app.include_router(rag.router)
app.include_router(export.router)
app.include_router(month_package.router)
app.include_router(ops_backup.router)
app.include_router(retro_reconcile_router.router)
