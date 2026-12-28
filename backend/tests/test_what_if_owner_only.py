"""What-if is an owner password session. Every other caller gets one closed refusal.

The refusal is byte-identical and is sent before the body, the ledger, or the
projection is read. A caller-chosen amount cannot move the answer, so bisecting
that amount cannot recover a planted balance.
"""

import json
from datetime import date
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import event, text
from sqlalchemy.engine import Engine

import privacy_gate
from client import NmrHttpClient
from tools import forecast_what_if, voice_query

PASSWORD = "EditorPassword123!"
PLANTED = "2310.55"
REFUSAL = {
    "status": 403,
    "code": "ACCESS_DENIED",
    "detail": "Use the NMR app to run what-if scenarios.",
}
# Offsets on either side of the band edges around the planted balance.
OFFSETS = (
    "-100000.00",
    "-10000.00",
    "-5000.00",
    "-2689.46",
    "-2689.45",
    "-2310.55",
    "-1310.56",
    "-1310.55",
    "-1000.00",
    "-1.00",
    "0.00",
    "0.01",
    "100.00",
    "2689.45",
    "2689.46",
    "5000.00",
    "100000.00",
)
_DATA_SQL = (
    "ledger_entries",
    "ledger_splits",
    "accounts",
    "statements",
    "scheduled",
    "user_accounts",
    "debts",
    "categories",
    "category_rules",
    "audit_log",
    "budget_",
)


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _seed(db: Engine) -> int:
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
        for username in ("admin", "automation"):
            user_id = conn.execute(
                text("SELECT id FROM users WHERE username = :username"),
                {"username": username},
            ).scalar_one()
            conn.execute(
                text(
                    """
                    INSERT INTO user_accounts (user_id, account_id)
                    VALUES (:user_id, :account_id)
                    """
                ),
                {"user_id": user_id, "account_id": account_id},
            )
        conn.execute(
            text(
                """
                INSERT INTO statements (account_id, period_end, ending_balance)
                VALUES (:account_id, '2026-09-30', :ending)
                """
            ),
            {"account_id": account_id, "ending": PLANTED},
        )
    return int(account_id)


def _password_user(
    client: TestClient,
    db: Engine,
    username: str,
    role: str,
    account_id: int,
) -> dict[str, str]:
    created = client.post(
        "/api/admin/users",
        headers=_admin_headers(client),
        json={
            "username": username,
            "email": f"{username}@example.com",
            "password": PASSWORD,
            "role": role,
            "account_ids": [],
        },
    )
    assert created.status_code == 200, created.text
    user_id = created.json()["id"]
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO user_accounts (user_id, account_id)
                VALUES (:user_id, :account_id)
                """
            ),
            {"user_id": user_id, "account_id": account_id},
        )
    token = client.post(
        "/api/auth/login",
        json={"username": username, "password": PASSWORD},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _agent_headers(client: TestClient, password_headers: dict[str, str]) -> dict[str, str]:
    user_id = client.get("/api/auth/me", headers=password_headers).json()["id"]
    issued = client.post(
        f"/api/admin/users/{user_id}/agent-credential",
        headers=_admin_headers(client),
    )
    assert issued.status_code == 200, issued.text
    authed = client.post("/api/agent/auth", json={"agent_secret": issued.json()["agent_secret"]})
    assert authed.status_code == 200, authed.text
    return {"Authorization": f"Bearer {authed.json()['access_token']}"}


def _automation_headers(client: TestClient) -> dict[str, str]:
    authed = client.post("/api/agent/auth", json={"agent_secret": "test-agent-shared-secret-32chars"})
    assert authed.status_code == 200, authed.text
    return {"Authorization": f"Bearer {authed.json()['access_token']}"}


def _item(amount: str) -> dict[str, str]:
    return {
        "amount": amount,
        "start": "2026-12-01",
        "cadence": "once",
        "payee": "Demo Hire",
    }


def _payload(account_id: int, amount: str) -> dict:
    return {
        "account_id": account_id,
        "horizon_date": "2026-12-31",
        "items": [_item(amount)],
    }


def _freeze_today(monkeypatch) -> None:
    frozen = lambda: date(2026, 11, 16)
    monkeypatch.setattr("app.domain.balance.business_today", frozen)
    monkeypatch.setattr("app.domain.scheduled.business_today", frozen)
    monkeypatch.setattr("app.domain.projection.business_today", frozen)


class _SqlWatch:
    def __init__(self) -> None:
        from app.database import get_engine

        self.seen: list[str] = []
        self.engine = get_engine()
        event.listen(self.engine, "before_cursor_execute", self._capture)

    def _capture(self, conn, cursor, statement, parameters, context, executemany) -> None:
        del conn, cursor, parameters, context, executemany
        self.seen.append(statement)

    def data_sql(self) -> list[str]:
        hits = []
        for statement in self.seen:
            folded = statement.lower()
            if any(name in folded for name in _DATA_SQL):
                hits.append(statement)
        return hits

    def close(self) -> None:
        event.remove(self.engine, "before_cursor_execute", self._capture)


def _explode(*_args, **_kwargs):
    raise AssertionError("what-if read the projection")


def test_every_masked_what_if_shape_is_the_same_refusal(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    """Agent-owner, agent-editor, and every other masked caller share one 403.

    The handler does not read the body or the books. Invalid JSON, a missing
    account, and a sweep of offsets are the same bytes.
    """
    account_id = _seed(db)
    owner = _password_user(client, db, "owner", "owner", account_id)
    editor = _password_user(client, db, "ed", "editor", account_id)
    viewer = _password_user(client, db, "viewer1", "viewer", account_id)
    callers = (
        _agent_headers(client, owner),
        _agent_headers(client, editor),
        editor,
        viewer,
        _automation_headers(client),
    )
    shapes = [_payload(account_id, amount) for amount in OFFSETS]
    shapes.extend(
        [
            _payload(999999, "-4000.00"),
            {"account_id": account_id},
            {},
            {"items": [{"amount": "1e30", "start": "0001-01-01"}]},
        ]
    )
    monkeypatch.setattr("app.routers.projection.forecast_what_if", _explode)
    monkeypatch.setattr("app.domain.projection.forecast_what_if", _explode)
    watch = _SqlWatch()
    raw: list[bytes] = []
    try:
        for headers in callers:
            for body in shapes:
                response = client.post("/api/projection/what-if", headers=headers, json=body)
                assert response.status_code == 403, response.text
                assert response.json() == REFUSAL
                raw.append(response.content)
            not_json = client.post(
                "/api/projection/what-if",
                headers={**headers, "content-type": "application/json"},
                content=b"not-json",
            )
            assert not_json.status_code == 403, not_json.text
            assert not_json.json() == REFUSAL
            raw.append(not_json.content)
    finally:
        watch.close()
    assert len(set(raw)) == 1
    assert json.loads(raw[0]) == REFUSAL
    assert PLANTED.encode() not in b"".join(raw)
    assert watch.data_sql() == []


def test_owner_what_if_still_returns_the_planted_balance(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _freeze_today(monkeypatch)
    account_id = _seed(db)
    headers = _password_user(client, db, "owner", "owner", account_id)
    response = client.post(
        "/api/projection/what-if",
        headers=headers,
        json=_payload(account_id, "-100.00"),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["baseline_projected"] == PLANTED
    assert Decimal(body["what_if_projected"]) == Decimal("2210.55")
    assert body["low_point"]["projected"] == "2210.55"


def test_masked_what_if_bisection_cannot_recover_the_planted_balance(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    """forecast_what_if and voice_query stay on one closed body for every offset.

    Agent-owner with the gate asked to unmask is still not an owner password
    session. Ordinary questions that do not choose an amount still answer.
    """
    account_id = _seed(db)
    owner = _password_user(client, db, "owner", "owner", account_id)
    editor = _password_user(client, db, "ed", "editor", account_id)
    callers = (
        _agent_headers(client, owner),
        _agent_headers(client, editor),
        editor,
        _automation_headers(client),
    )
    monkeypatch.setattr("app.domain.projection.forecast_what_if", _explode)
    monkeypatch.setattr("app.routers.projection.forecast_what_if", _explode)
    seen: list[object] = []
    try:
        for audience in (None, "owner"):
            if audience is None:
                monkeypatch.delenv("NMR_SESSION_AUDIENCE", raising=False)
            else:
                monkeypatch.setenv("NMR_SESSION_AUDIENCE", audience)
            for headers in callers:
                token = headers["Authorization"].removeprefix("Bearer ")
                http = NmrHttpClient(http=client, token=token)
                privacy_gate.bind_client(http)
                for amount in OFFSETS:
                    seen.append(forecast_what_if(http, _payload(account_id, amount)))
                    seen.append(
                        voice_query(
                            http,
                            {
                                "question": f"what if I spend {amount}",
                                "account_id": account_id,
                                "horizon": "2026-12-31",
                                "what_if": [_item(amount)],
                            },
                        )
                    )
                    seen.append(
                        voice_query(
                            http,
                            {
                                "question": f"hypothetical purchase of {amount}",
                                "account_id": account_id,
                            },
                        )
                    )
    finally:
        privacy_gate.bind_client(None)
    assert seen == [REFUSAL] * len(seen)
    blob = json.dumps(seen)
    assert PLANTED not in blob
    assert "2210.55" not in blob
    assert "Demo Hire" not in blob

    monkeypatch.delenv("NMR_SESSION_AUDIENCE", raising=False)
    token = callers[1]["Authorization"].removeprefix("Bearer ")
    http = NmrHttpClient(http=client, token=token)
    privacy_gate.bind_client(http)
    try:
        ordinary = voice_query(
            http,
            {"question": "What can I spend?", "account_id": account_id, "as_of": "2026-11-16"},
        )
    finally:
        privacy_gate.bind_client(None)
    assert ordinary["ok"] is True
    assert ordinary.get("code") != "ACCESS_DENIED"
    assert Decimal(str(ordinary["available"])) == Decimal(PLANTED)
