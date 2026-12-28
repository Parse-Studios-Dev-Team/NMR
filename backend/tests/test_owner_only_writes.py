"""Every write route is owner-only. Non-owners get one refusal and no data change.

The refusal is the same status and body for an agent-owner, an agent-editor,
the automation user, and a human editor, viewer, or arch session. A real id
and a missing id match, and the database is not written. Login, register,
agent auth, and read routes are not this gate.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from pydantic import BaseModel
from sqlalchemy import event, text
from sqlalchemy.engine import Engine

from app.auth.owner_write import (
    FLOOR_POLICY_WRITE_ENDPOINTS,
    IDENTITY_ENDPOINTS,
    OWNER_WRITE_REFUSAL,
    PASSWORD_ONLY_ENDPOINTS,
    READ_ENDPOINTS,
    WRITE_METHODS,
    endpoint_kind,
)
from app.auth.password import hash_password
from app.auth.personal_deployment import PERSONAL_ONBOARDING_ROUTES
from app.main import app
from app.models.ledger import (
    CategorizeRows,
    DismissPair,
    LedgerBatch,
    LedgerCreate,
    LedgerPatch,
    RemoveImportBatch,
)

PASSWORD = "EditorPassword123!"
_DML = re.compile(r"\b(insert|update|delete|truncate|merge)\b", re.IGNORECASE)


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _user(client: TestClient, username: str, role: str, account_ids: list[int]) -> dict[str, str]:
    created = client.post(
        "/api/admin/users",
        headers=_admin_headers(client),
        json={
            "username": username,
            "email": f"{username}@example.com",
            "password": PASSWORD,
            "role": role,
            "account_ids": account_ids,
        },
    )
    assert created.status_code == 200, created.text
    token = client.post(
        "/api/auth/login",
        json={"username": username, "password": PASSWORD},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _agent_headers(client: TestClient, username: str) -> dict[str, str]:
    user_id = client.get("/api/auth/me", headers=_user_headers(client, username)).json()["id"]
    issued = client.post(
        f"/api/admin/users/{user_id}/agent-credential",
        headers=_admin_headers(client),
    )
    assert issued.status_code == 200, issued.text
    authed = client.post("/api/agent/auth", json={"agent_secret": issued.json()["agent_secret"]})
    assert authed.status_code == 200, authed.text
    return {"Authorization": f"Bearer {authed.json()['access_token']}"}


def _user_headers(client: TestClient, username: str) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": username, "password": PASSWORD},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _automation_headers(client: TestClient) -> dict[str, str]:
    authed = client.post("/api/agent/auth", json={"agent_secret": "test-agent-shared-secret-32chars"})
    assert authed.status_code == 200, authed.text
    return {"Authorization": f"Bearer {authed.json()['access_token']}"}


def _arch_headers(client: TestClient, db: Engine) -> dict[str, str]:
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO users (username, email, password_hash, role, is_active, is_automation)
                VALUES ('archivist', 'archivist@example.com', :password_hash, 'arch', true, false)
                """
            ),
            {"password_hash": hash_password(PASSWORD)},
        )
    return _user_headers(client, "archivist")


def _write_routes() -> list[tuple[str, str, str]]:
    found: list[tuple[str, str, str]] = []
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        name = route.endpoint.__name__
        for method in sorted(route.methods or []):
            if method not in WRITE_METHODS:
                continue
            found.append((method, route.path, name))
    return found


def _sample(path: str, value: str) -> str:
    return re.sub(r"\{[^}]+\}", value, path)


@contextmanager
def _sql_during(engine: Engine) -> Iterator[list[str]]:
    statements: list[str] = []

    def capture(conn, cursor, statement, parameters, context, executemany) -> None:  # noqa: ARG001
        statements.append(statement)

    event.listen(Engine, "before_cursor_execute", capture)
    try:
        yield statements
    finally:
        event.remove(Engine, "before_cursor_execute", capture)


def _is_dml(statement: str) -> bool:
    compact = " ".join(statement.split())
    if compact.lower().startswith("select"):
        return False
    return _DML.search(compact) is not None


def _tables(statement: str) -> set[str]:
    return {name.lower() for name in re.findall(r"\b(?:from|into|update|join)\s+([a-zA-Z_][a-zA-Z0-9_]*)", statement)}


# Locked inventory. A new write-method route fails this test until it is classified.
EXPECTED_WRITE_ENDPOINTS = frozenset(
    {
        "approve_access_grant",
        "archive_account",
        "create_account",
        "create_user",
        "delete_category_rule",
        "delete_envelopes",
        "delete_ledger",
        "delete_scheduled_future",
        "delete_scheduled_template",
        "deny_access_grant",
        "issue_user_agent_credential",
        "offboard_delete",
        "offboard_revoke",
        "patch_account",
        "patch_category_rule",
        "patch_debt",
        "patch_ledger",
        "patch_scheduled",
        "patch_transfer",
        "patch_user",
        "post_accountant_cancel",
        "post_accountant_confirm",
        "post_apply",
        "post_apply_category_rules",
        "post_apply_projection",
        "post_bank_feed",
        "post_category_merge",
        "post_category_rule",
        "post_client_account",
        "post_close_month",
        "post_confirm",
        "post_debt",
        "post_debt_payment",
        "post_dismiss_pair",
        "post_ledger",
        "post_ledger_batch",
        "post_match_occurrence",
        "post_unmatch_occurrence",
        "post_open_month",
        "post_skip_occurrence",
        "post_unskip_occurrence",
        "post_rebalance",
        "post_reindex",
        "post_remove_import_batch",
        "post_scheduled",
        "post_send_month_package",
        "post_statement",
        "post_statement_preview",
        "post_transfer",
        "post_undo_correction",
        "put_accountant_contact",
        "put_envelopes",
        "put_policy",
        "request_password_reset",
        "revoke_user_agent_credential",
        "post_categorize_rows",
    }
)


def test_every_write_method_route_is_classified() -> None:
    """A new POST, PUT, PATCH, or DELETE has to be named as identity, read, or write."""
    found = {(method, path, name) for method, path, name in _write_routes()}
    names = {name for _method, _path, name in found}
    assert IDENTITY_ENDPOINTS <= names
    assert READ_ENDPOINTS <= names
    writes = {name for name in names if endpoint_kind(name) == "write"}
    assert writes == EXPECTED_WRITE_ENDPOINTS
    assert {name for name in names if endpoint_kind(name) == "password-only"} == PASSWORD_ONLY_ENDPOINTS
    assert writes.isdisjoint(READ_ENDPOINTS)
    assert writes.isdisjoint(IDENTITY_ENDPOINTS)
    assert writes.isdisjoint(PASSWORD_ONLY_ENDPOINTS)


def _ledger_payload(name: str, account_id: int, entry_id: int) -> dict:
    """A model-valid body. An empty object never reaches a body-gated carve-out."""
    if name == "post_ledger":
        return {
            "account_id": account_id,
            "amount": "-10.00",
            "occurred_on": "2026-09-01",
            "payee": "Wawa",
            "status": "planned",
        }
    if name == "patch_ledger":
        return {"payee": "Market", "memo": "route matrix", "amount": "-10.00"}
    if name == "post_ledger_batch":
        return {
            "account_id": account_id,
            "import_key": "route-matrix",
            "entries": [
                {
                    "client_id": "row-1",
                    "payee": "Market",
                    "amount": "-3.00",
                    "occurred_on": "2026-09-06",
                }
            ],
        }
    if name == "post_remove_import_batch":
        return {"account_id": account_id, "import_key": "route-matrix"}
    if name == "post_dismiss_pair":
        return {"id_a": entry_id, "id_b": entry_id}
    if name == "post_categorize_rows":
        return {"rows": [{"id": entry_id, "category": "Groceries"}]}
    raise AssertionError(f"{name} is a ledger POST or PATCH with no valid body")


_LEDGER_BODY_MODELS: dict[str, type[BaseModel]] = {
    "post_ledger": LedgerCreate,
    "patch_ledger": LedgerPatch,
    "post_ledger_batch": LedgerBatch,
    "post_remove_import_batch": RemoveImportBatch,
    "post_dismiss_pair": DismissPair,
    "post_categorize_rows": CategorizeRows,
}


def _request_body(method: str, path: str, name: str, account_id: int, entry_id: int) -> bytes:
    if name == "post_undo_correction":
        return b'{"undo": true}'
    if not (path.startswith("/api/ledger") and method in {"POST", "PATCH"}):
        return b"{}"
    payload = _ledger_payload(name, account_id, entry_id)
    _LEDGER_BODY_MODELS[name].model_validate(payload)
    encoded = json.dumps(payload).encode()
    assert encoded not in {b"", b"{}", b"null"}
    return encoded


def test_write_route_matrix_refuses_non_owners_with_nothing_written(
    client: TestClient, db: Engine
) -> None:
    """Ledger POST and PATCH send a real body. Other writes stay an empty object."""
    with db.begin() as conn:
        account_id = conn.execute(
            text(
                """
                INSERT INTO accounts (name, type, active)
                VALUES ('Checking', 'checking', true)
                RETURNING id
                """
            )
        ).scalar_one()
        admin_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        conn.execute(
            text("INSERT INTO user_accounts (user_id, account_id) VALUES (:user_id, :account_id)"),
            {"user_id": admin_id, "account_id": account_id},
        )
    owner = _user(client, "house", "owner", [account_id])
    editor = _user(client, "books", "editor", [account_id])
    viewer = _user(client, "guest", "viewer", [account_id])
    created = client.post(
        "/api/ledger",
        headers=owner,
        json={
            "account_id": account_id,
            "amount": "-10.00",
            "occurred_on": "2026-09-01",
            "payee": "Wawa",
        },
    )
    assert created.status_code == 200, created.text
    real_id = str(created.json()["entry"]["id"])
    entry_id = int(real_id)

    callers = {
        "agent-editor": _agent_headers(client, "books"),
        "automation": _automation_headers(client),
        "editor": editor,
        "viewer": viewer,
        "arch": _arch_headers(client, db),
    }
    routes = [(method, path, name) for method, path, name in _write_routes() if endpoint_kind(name) == "write"]
    assert routes, "write inventory is empty"
    failures: list[str] = []
    for method, path, name in routes:
        targets = [_sample(path, real_id)]
        if "{" in path:
            targets.append(_sample(path, "999999999"))
        for caller, headers in callers.items():
            bodies: list[bytes] = []
            content = _request_body(method, path, name, int(account_id), entry_id)
            for target in targets:
                with _sql_during(db) as statements:
                    response = client.request(
                        method,
                        target,
                        headers={**headers, "content-type": "application/json"},
                        content=content,
                    )
                bodies.append(response.content)
                if response.status_code != 403 or response.json() != OWNER_WRITE_REFUSAL:
                    failures.append(
                        f"{caller} {method} {target} ({name}) -> {response.status_code} {response.text}"
                    )
                if any(_is_dml(statement) for statement in statements):
                    failures.append(f"{caller} {method} {target} wrote SQL")
                tables = set().union(*(_tables(statement) for statement in statements)) if statements else set()
                extra = tables - {"users"}
                if extra:
                    failures.append(f"{caller} {method} {target} read {sorted(extra)}")
            if len(set(bodies)) != 1:
                failures.append(f"{caller} {method} {path} ({name}) differed for existing and missing ids")
    assert failures == []


def test_personal_mode_sweep_opens_only_registered_routes(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Personal mode opens the registry. Every other write stays the customer refusal."""
    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.delenv("NMR_CUSTOMER_TENANT", raising=False)
    with db.begin() as conn:
        account_id = conn.execute(
            text(
                """
                INSERT INTO accounts (name, type, active)
                VALUES ('Checking', 'checking', true)
                RETURNING id
                """
            )
        ).scalar_one()
        admin_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        conn.execute(
            text("INSERT INTO user_accounts (user_id, account_id) VALUES (:user_id, :account_id)"),
            {"user_id": admin_id, "account_id": account_id},
        )
    headers = _automation_headers(client)
    routes = [
        route
        for route in app.routes
        if isinstance(route, APIRoute) and endpoint_kind(route.endpoint.__name__) == "write"
    ]
    opened = {route.endpoint for route in routes if route.endpoint in PERSONAL_ONBOARDING_ROUTES}
    assert opened == PERSONAL_ONBOARDING_ROUTES
    failures: list[str] = []
    for route in routes:
        for method in sorted(route.methods or []):
            if method not in WRITE_METHODS:
                continue
            target = _sample(route.path, "1")
            with _sql_during(db) as statements:
                response = client.request(
                    method,
                    target,
                    headers={**headers, "content-type": "application/json"},
                    content=b"{}",
                )
            if route.endpoint in PERSONAL_ONBOARDING_ROUTES:
                if response.status_code == 403 and response.json() == OWNER_WRITE_REFUSAL:
                    failures.append(f"{method} {target} stayed closed")
            elif response.status_code != 403 or response.json() != OWNER_WRITE_REFUSAL:
                failures.append(
                    f"{method} {target} ({route.endpoint.__name__}) -> {response.status_code} {response.text}"
                )
            if any(_is_dml(statement) for statement in statements):
                failures.append(f"{method} {target} wrote SQL")
    assert failures == []


def test_owner_password_session_can_still_write_a_ledger_row(client: TestClient, db: Engine) -> None:
    with db.begin() as conn:
        account_id = conn.execute(
            text(
                """
                INSERT INTO accounts (name, type, active)
                VALUES ('Checking', 'checking', true)
                RETURNING id
                """
            )
        ).scalar_one()
    headers = _user(client, "house", "owner", [account_id])
    response = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "-4.00",
            "occurred_on": "2026-09-02",
            "payee": "Market",
        },
    )
    assert response.status_code == 200, response.text
    with db.connect() as conn:
        count = conn.execute(text("SELECT COUNT(*) FROM ledger_entries")).scalar_one()
    assert count == 1


def test_owners_agent_can_write_a_ledger_row(client: TestClient, db: Engine) -> None:
    with db.begin() as conn:
        account_id = conn.execute(
            text(
                """
                INSERT INTO accounts (name, type, active)
                VALUES ('Checking', 'checking', true)
                RETURNING id
                """
            )
        ).scalar_one()
    _user(client, "house", "owner", [account_id])
    headers = _agent_headers(client, "house")
    with db.connect() as conn:
        before = conn.execute(text("SELECT COUNT(*) FROM ledger_entries")).scalar_one()
    response = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "-6.00",
            "occurred_on": "2026-09-03",
            "payee": "Market",
        },
    )
    assert response.status_code == 200, response.text
    with db.connect() as conn:
        after = conn.execute(text("SELECT COUNT(*) FROM ledger_entries")).scalar_one()
    assert after == before + 1


def test_other_owners_agent_is_refused_with_zero_writes(client: TestClient, db: Engine) -> None:
    with db.begin() as conn:
        own = conn.execute(
            text(
                """
                INSERT INTO accounts (name, type, active)
                VALUES ('Own', 'checking', true)
                RETURNING id
                """
            )
        ).scalar_one()
        other = conn.execute(
            text(
                """
                INSERT INTO accounts (name, type, active)
                VALUES ('Other', 'checking', true)
                RETURNING id
                """
            )
        ).scalar_one()
    _user(client, "house", "owner", [own])
    _user(client, "neighbor", "owner", [other])
    headers = _agent_headers(client, "neighbor")
    with db.connect() as conn:
        before = conn.execute(text("SELECT COUNT(*) FROM ledger_entries")).scalar_one()
    with _sql_during(db) as statements:
        response = client.post(
            "/api/ledger",
            headers=headers,
            json={
                "account_id": own,
                "amount": "-6.00",
                "occurred_on": "2026-09-03",
                "payee": "Market",
            },
        )
    assert response.status_code == 403, response.text
    assert response.json() == OWNER_WRITE_REFUSAL
    assert not any(_is_dml(statement) for statement in statements)
    with db.connect() as conn:
        after = conn.execute(text("SELECT COUNT(*) FROM ledger_entries")).scalar_one()
    assert after == before


def test_editor_password_session_is_refused_with_zero_writes(client: TestClient, db: Engine) -> None:
    with db.begin() as conn:
        account_id = conn.execute(
            text(
                """
                INSERT INTO accounts (name, type, active)
                VALUES ('Checking', 'checking', true)
                RETURNING id
                """
            )
        ).scalar_one()
    headers = _user(client, "books", "editor", [account_id])
    with db.connect() as conn:
        before = conn.execute(text("SELECT COUNT(*) FROM ledger_entries")).scalar_one()
    with _sql_during(db) as statements:
        response = client.post(
            "/api/ledger",
            headers=headers,
            json={
                "account_id": account_id,
                "amount": "-6.00",
                "occurred_on": "2026-09-03",
                "payee": "Market",
            },
        )
    assert response.status_code == 403, response.text
    assert response.json() == OWNER_WRITE_REFUSAL
    assert not any(_is_dml(statement) for statement in statements)
    with db.connect() as conn:
        after = conn.execute(text("SELECT COUNT(*) FROM ledger_entries")).scalar_one()
    assert after == before


def test_editor_can_still_read_auth_me(client: TestClient, db: Engine) -> None:
    del db
    headers = _user(client, "books", "editor", [])
    me = client.get("/api/auth/me", headers=headers)
    assert me.status_code == 200, me.text
    assert me.json()["role"] == "editor"


def test_floor_policy_write_is_put_policy_only() -> None:
    """The floor carve-out is the policy route. Transfers stay owner writes."""
    names = {name for _method, _path, name in _write_routes()}
    assert FLOOR_POLICY_WRITE_ENDPOINTS == frozenset({"put_policy"})
    assert FLOOR_POLICY_WRITE_ENDPOINTS <= EXPECTED_WRITE_ENDPOINTS
    assert FLOOR_POLICY_WRITE_ENDPOINTS <= names
    assert "post_transfer" in EXPECTED_WRITE_ENDPOINTS
    assert "patch_transfer" in EXPECTED_WRITE_ENDPOINTS
    assert FLOOR_POLICY_WRITE_ENDPOINTS.isdisjoint({"post_transfer", "patch_transfer"})


def _policy_put(emergency: str, cash_floor: str) -> dict[str, str]:
    return {
        "emergency_floor": emergency,
        "checking_threshold": "1500.00",
        "sweep_step": "500.00",
        "cash_floor": cash_floor,
        "opening_on": "2026-10-01",
    }


def _grant_louis(monkeypatch: pytest.MonkeyPatch, user_id: int) -> None:
    monkeypatch.setenv("NMR_FLOOR_WRITE_CARVEOUT", f"louis#{user_id}")


def test_louis_agent_can_put_cash_floor_and_emergency_floor(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _user(client, "louis", "editor", [])
    louis_id = client.get("/api/auth/me", headers=_user_headers(client, "louis")).json()["id"]
    agent = _agent_headers(client, "louis")
    _grant_louis(monkeypatch, louis_id)
    saved = client.put(
        "/api/floor/policy",
        headers=agent,
        json=_policy_put("40.00", "90.00"),
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["emergency_floor"] == "40.00"
    assert saved.json()["cash_floor"] == "90.00"
    again = client.get("/api/floor/policy", headers=agent)
    assert again.status_code == 200, again.text
    assert again.json()["emergency_floor"] == "40.00"
    assert again.json()["cash_floor"] == "90.00"
    with db.connect() as conn:
        row = conn.execute(
            text("SELECT emergency_floor, cash_floor FROM floor_policy WHERE id = 1")
        ).one()
    assert str(row.emergency_floor) == "40.00"
    assert str(row.cash_floor) == "90.00"


def test_another_editor_agent_cannot_put_floor_policy(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _user(client, "louis", "editor", [])
    _user(client, "books", "editor", [])
    louis_id = client.get("/api/auth/me", headers=_user_headers(client, "louis")).json()["id"]
    books = _agent_headers(client, "books")
    _grant_louis(monkeypatch, louis_id)
    before = client.get("/api/floor/policy", headers=_user_headers(client, "louis")).json()
    with _sql_during(db) as statements:
        refused = client.put(
            "/api/floor/policy",
            headers=books,
            json=_policy_put("40.00", "90.00"),
        )
    assert refused.status_code == 403, refused.text
    assert refused.json() == OWNER_WRITE_REFUSAL
    assert not any(_is_dml(statement) for statement in statements)
    after = client.get("/api/floor/policy", headers=_user_headers(client, "louis")).json()
    assert after["emergency_floor"] == before["emergency_floor"]
    assert after["cash_floor"] == before["cash_floor"]


def test_louis_password_session_cannot_put_floor_policy(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    password = _user(client, "louis", "editor", [])
    louis_id = client.get("/api/auth/me", headers=password).json()["id"]
    _grant_louis(monkeypatch, louis_id)
    with _sql_during(db) as statements:
        refused = client.put(
            "/api/floor/policy",
            headers=password,
            json=_policy_put("40.00", "90.00"),
        )
    assert refused.status_code == 403, refused.text
    assert refused.json() == OWNER_WRITE_REFUSAL
    assert not any(_is_dml(statement) for statement in statements)


def test_louis_agent_still_cannot_write_other_routes(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    with db.begin() as conn:
        account_id = conn.execute(
            text(
                """
                INSERT INTO accounts (name, type, active)
                VALUES ('Checking', 'checking', true)
                RETURNING id
                """
            )
        ).scalar_one()
    _user(client, "louis", "editor", [account_id])
    louis_id = client.get("/api/auth/me", headers=_user_headers(client, "louis")).json()["id"]
    agent = _agent_headers(client, "louis")
    _grant_louis(monkeypatch, louis_id)
    samples = [
        (
            "POST",
            "/api/ledger",
            {
                "account_id": account_id,
                "amount": "-4.00",
                "occurred_on": "2026-09-02",
                "payee": "Market",
            },
        ),
        (
            "POST",
            "/api/floor/transfers",
            {
                "account_id": account_id,
                "amount": "10.00",
                "scheduled_on": "2026-10-02",
                "label": "Sweep",
                "payee": "Floor",
            },
        ),
        ("POST", "/api/accounts", {"name": "Sneaky", "type": "checking"}),
    ]
    for method, path, body in samples:
        with _sql_during(db) as statements:
            refused = client.request(method, path, headers=agent, json=body)
        assert refused.status_code == 403, f"{method} {path} {refused.text}"
        assert refused.json() == OWNER_WRITE_REFUSAL
        assert not any(_is_dml(statement) for statement in statements)
    with db.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM ledger_entries")).scalar_one() == 0
        assert conn.execute(text("SELECT COUNT(*) FROM floor_transfers")).scalar_one() == 0
        assert conn.execute(text("SELECT COUNT(*) FROM accounts")).scalar_one() == 1
