"""NMR-573: one editor may reconcile the accounts named for that user row.

The grant is username#users.id, the same parser as the ledger carve-out.
A credential id is not a key. The caller must be an editor agent with a
live credential. Exact cents stay in the stored run.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.domain.reconcile_carveout import allows, configured_pairs
from app.domain.statement_reconcile import reconcile_statement as domain_reconcile

PASSWORD = "EditorPassword123!"
ENV = "NMR_RECONCILE_CARVEOUT"
REFUSAL = {
    "status": 403,
    "code": "ACCESS_DENIED",
    "detail": "Use the NMR app to reconcile statements.",
}


def test_pairs_use_the_shared_username_and_user_id_parser(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(ENV, raising=False)
    assert configured_pairs() == ()
    assert allows("louis", 15, 11) is False
    monkeypatch.setenv(ENV, "louis#15=11,louis#15=12")
    assert configured_pairs() == (("louis", 15, 11), ("louis", 15, 12))
    assert allows("louis", 15, 11) is True
    assert allows("louis", 15, 12) is True
    assert allows("louis", 15, 13) is False
    assert allows("Louis", 15, 11) is False
    assert allows("louis", 16, 11) is False
    assert allows("other", 15, 12) is False
    monkeypatch.setenv(ENV, "15=11,15=12")
    assert configured_pairs() == ()
    monkeypatch.setenv(ENV, " louis#15=11")
    assert configured_pairs() == ()


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _seed(db: Engine) -> None:
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO accounts (id, name, type, active) VALUES
                    (11, 'Personal Savings', 'savings', true),
                    (12, 'Personal Checking', 'checking', true),
                    (13, 'Business Checking', 'checking', true)
                """
            )
        )
        conn.execute(
            text(
                """
                SELECT setval(
                    pg_get_serial_sequence('accounts', 'id'),
                    (SELECT MAX(id) FROM accounts)
                )
                """
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO statements (account_id, period_end, ending_balance)
                VALUES (12, '2026-09-30', 1000.00)
                """
            )
        )


def _user(
    client: TestClient,
    db: Engine,
    username: str,
    role: str,
    account_ids: list[int],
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
    if account_ids:
        with db.begin() as conn:
            for account_id in account_ids:
                conn.execute(
                    text(
                        """
                        INSERT INTO user_accounts (user_id, account_id)
                        VALUES (:user_id, :account_id)
                        ON CONFLICT DO NOTHING
                        """
                    ),
                    {"user_id": user_id, "account_id": account_id},
                )
    token = client.post(
        "/api/auth/login",
        json={"username": username, "password": PASSWORD},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _agent(client: TestClient, headers: dict[str, str]) -> tuple[dict[str, str], str]:
    user_id = client.get("/api/auth/me", headers=headers).json()["id"]
    issued = client.post(
        f"/api/admin/users/{user_id}/agent-credential",
        headers=_admin_headers(client),
    )
    assert issued.status_code == 200, issued.text
    authed = client.post("/api/agent/auth", json={"agent_secret": issued.json()["agent_secret"]})
    assert authed.status_code == 200, authed.text
    body = authed.json()
    return {"Authorization": f"Bearer {body['access_token']}"}, str(body["credential_id"])


def _post(client: TestClient, headers: dict[str, str], **overrides: object):
    body = {
        "account_id": 12,
        "period_start": "2026-10-01",
        "period_end": "2026-10-31",
        "opening_balance": "1000.00",
        "closing_balance": "987.50",
        "statement": "date,amount,payee\n2026-10-02,-12.50,Demo Market\n",
        "cid": "forged",
        "username": "louis",
    }
    body.update(overrides)
    return client.post("/api/statements/reconcile", headers=headers, json=body)


def _runs(db: Engine) -> int:
    with db.connect() as conn:
        return int(conn.execute(text("SELECT COUNT(*) FROM statement_reconcile_runs")).scalar_one())


def test_listed_editor_reconciles_11_and_12_and_nothing_else(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed(db)
    louis_password = _user(client, db, "louis", "editor", [11, 12])
    other_password = _user(client, db, "othered", "editor", [11, 12])
    owner = _user(client, db, "owner", "owner", [11, 12])
    louis, louis_cid = _agent(client, louis_password)
    other, other_cid = _agent(client, other_password)
    assert louis_cid != other_cid
    louis_id = client.get("/api/auth/me", headers=louis_password).json()["id"]
    monkeypatch.setenv(ENV, f"louis#{louis_id}=11,louis#{louis_id}=12")

    cleared = client.post(
        "/api/ledger",
        headers=owner,
        json={
            "account_id": 12,
            "amount": "-12.50",
            "occurred_on": "2026-10-02",
            "posted_on": "2026-10-02",
            "payee": "Demo Market",
            "status": "cleared",
        },
    )
    assert cleared.status_code == 200, cleared.text

    def explode(*_args, **_kwargs):
        raise AssertionError("reconcile read the ledger")

    denied_shapes = []
    for headers, account_id in (
        (louis, 13),
        (other, 11),
        (other, 12),
        (louis_password, 11),
        (louis_password, 12),
    ):
        denied_shapes.append(_post(client, headers, account_id=account_id))
    raw = client.post(
        "/api/statements/reconcile",
        headers={**other, "content-type": "application/json"},
        content=b"not-json Demo Pay 500.00",
    )
    denied_shapes.append(raw)
    for response in denied_shapes:
        assert response.status_code == 403, response.text
        assert response.json() == REFUSAL
    assert len({item.content for item in denied_shapes}) == 1
    assert _runs(db) == 0
    assert "Demo Pay" not in denied_shapes[-1].text
    assert "500.00" not in denied_shapes[-1].text

    monkeypatch.setattr("app.routers.statements.reconcile_statement", explode)
    blocked = _post(client, louis, account_id=13)
    assert blocked.status_code == 403
    assert blocked.json() == REFUSAL
    monkeypatch.setattr("app.routers.statements.reconcile_statement", domain_reconcile)

    checking = _post(client, louis)
    assert checking.status_code == 200, checking.text
    body = checking.json()
    assert body["matched_count"] == 1
    assert body["opening"] == {"statement": "1000.00", "ledger": "1000.00", "ok": True}
    assert body["closing"]["statement"] == "987.50"
    assert body["unmatched_statement"] == []
    savings = _post(
        client,
        louis,
        account_id=11,
        opening_balance="0.00",
        closing_balance="0.00",
        statement="date,amount,payee\n",
    )
    assert savings.status_code == 200, savings.text
    assert savings.json()["account_id"] == 11
    assert _runs(db) == 2

    latest = client.get(
        "/api/statements/reconcile-runs/latest",
        headers=louis,
        params={"account_id": 12},
    )
    assert latest.status_code == 403
    assert latest.json() == REFUSAL
    opened = client.get(
        "/api/statements/reconcile-runs/latest",
        headers=owner,
        params={"account_id": 12},
    )
    assert opened.status_code == 200, opened.text
    assert opened.json()["matched_count"] == 1
    stored = json.dumps(opened.json())
    assert "1000.00" in stored
    assert "987.50" in stored


def test_revoked_credential_cannot_reconcile(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A cid in the carve-out is not enough after credential_is_live refuses it."""
    _seed(db)
    louis_password = _user(client, db, "louis", "editor", [11, 12])
    louis, _louis_cid = _agent(client, louis_password)
    louis_id = client.get("/api/auth/me", headers=louis_password).json()["id"]
    monkeypatch.setenv(ENV, f"louis#{louis_id}=12")
    user_id = client.get("/api/auth/me", headers=louis_password).json()["id"]
    revoked = client.delete(
        f"/api/admin/users/{user_id}/agent-credential",
        headers=_admin_headers(client),
    )
    assert revoked.status_code == 200, revoked.text
    before = _runs(db)
    response = _post(client, louis)
    assert response.status_code == 401, response.text
    assert response.json()["detail"] == "Invalid token"
    assert _runs(db) == before
    assert "Demo Market" not in response.text
    assert "1000.00" not in response.text


def test_reissued_credential_keeps_reconcile_for_the_same_user(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The grant is username and users.id. A new credential row does not drop it."""
    _seed(db)
    louis_password = _user(client, db, "louis", "editor", [11, 12])
    first, first_cid = _agent(client, louis_password)
    louis_id = client.get("/api/auth/me", headers=louis_password).json()["id"]
    monkeypatch.setenv(ENV, f"louis#{louis_id}=11,louis#{louis_id}=12")
    opened = _post(
        client,
        first,
        account_id=11,
        opening_balance="0.00",
        closing_balance="0.00",
        statement="date,amount,payee\n",
    )
    assert opened.status_code == 200, opened.text
    issued = client.post(
        f"/api/admin/users/{louis_id}/agent-credential",
        headers=_admin_headers(client),
    )
    assert issued.status_code == 200, issued.text
    authed = client.post("/api/agent/auth", json={"agent_secret": issued.json()["agent_secret"]})
    assert authed.status_code == 200, authed.text
    assert authed.json()["credential_id"] != first_cid
    second = {"Authorization": f"Bearer {authed.json()['access_token']}"}
    again = _post(
        client,
        second,
        account_id=12,
        opening_balance="1000.00",
        closing_balance="1000.00",
        statement="date,amount,payee\n",
    )
    assert again.status_code == 200, again.text
    stale = _post(client, first, account_id=11)
    assert stale.status_code == 401, stale.text
    assert stale.json()["detail"] == "Invalid token"


def test_another_users_token_is_refused(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed(db)
    louis_password = _user(client, db, "louis", "editor", [11, 12])
    other_password = _user(client, db, "othered", "editor", [11, 12])
    _agent(client, louis_password)
    other, other_cid = _agent(client, other_password)
    louis_id = client.get("/api/auth/me", headers=louis_password).json()["id"]
    other_id = client.get("/api/auth/me", headers=other_password).json()["id"]
    assert louis_id != other_id
    monkeypatch.setenv(ENV, f"louis#{louis_id}=11,louis#{louis_id}=12")
    before = _runs(db)
    response = _post(client, other, account_id=11)
    assert response.status_code == 403, response.text
    assert response.json() == REFUSAL
    assert _runs(db) == before
    assert "Demo Market" not in response.text
    monkeypatch.setenv(ENV, f"{other_cid}=11,{other_cid}=12")
    cid_format = _post(client, other, account_id=11)
    assert cid_format.status_code == 403, cid_format.text
    assert cid_format.json() == REFUSAL
    assert _runs(db) == before


@pytest.mark.parametrize("role", ["viewer", "arch"])
def test_non_editor_agent_is_the_uniform_refusal(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch, role: str
) -> None:
    _seed(db)
    password = _user(client, db, role, role, [11, 12])
    agent, _cid = _agent(client, password)
    user_id = client.get("/api/auth/me", headers=password).json()["id"]
    monkeypatch.setenv(ENV, f"{role}#{user_id}=11,{role}#{user_id}=12")
    before = _runs(db)
    response = _post(client, agent, account_id=11, opening_balance="0.00", closing_balance="0.00", statement="date,amount,payee\n")
    assert response.status_code == 403, response.text
    assert response.json() == REFUSAL
    assert _runs(db) == before
    assert "Demo Market" not in response.text


def test_editor_role_automation_user_is_the_uniform_refusal(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """role=editor does not admit the automation user. The flag still refuses."""
    _seed(db)
    with db.begin() as conn:
        row = conn.execute(
            text(
                """
                UPDATE users
                SET role = 'editor'
                WHERE username = 'automation' AND is_automation = true
                RETURNING id, username, role, is_automation
                """
            )
        ).one()
    assert row.role == "editor"
    assert row.is_automation is True
    authed = client.post(
        "/api/agent/auth",
        json={"agent_secret": "test-agent-shared-secret-32chars"},
    )
    assert authed.status_code == 200, authed.text
    headers = {"Authorization": f"Bearer {authed.json()['access_token']}"}
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO user_accounts (user_id, account_id)
                VALUES (:user_id, 11)
                ON CONFLICT DO NOTHING
                """
            ),
            {"user_id": row.id},
        )
    monkeypatch.setenv(ENV, f"{row.username}#{row.id}=11")
    before = _runs(db)
    response = _post(
        client,
        headers,
        account_id=11,
        opening_balance="0.00",
        closing_balance="0.00",
        statement="date,amount,payee\n",
    )
    assert response.status_code == 403, response.text
    assert response.json() == REFUSAL
    assert _runs(db) == before


def test_automation_agent_is_the_uniform_refusal(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed(db)
    authed = client.post(
        "/api/agent/auth",
        json={"agent_secret": "test-agent-shared-secret-32chars"},
    )
    assert authed.status_code == 200, authed.text
    token = authed.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    me = client.get("/api/auth/me", headers=headers)
    assert me.status_code == 200, me.text
    user_id = me.json()["id"]
    username = me.json()["username"]
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO user_accounts (user_id, account_id)
                VALUES (:user_id, 11)
                ON CONFLICT DO NOTHING
                """
            ),
            {"user_id": user_id},
        )
    monkeypatch.setenv(ENV, f"{username}#{user_id}=11")
    before = _runs(db)
    response = _post(
        client,
        headers,
        account_id=11,
        opening_balance="0.00",
        closing_balance="0.00",
        statement="date,amount,payee\n",
    )
    assert response.status_code == 403, response.text
    assert response.json() == REFUSAL
    assert _runs(db) == before


def _let_deps_ignore_liveness(monkeypatch: pytest.MonkeyPatch) -> None:
    """get_current_user stops checking. Only the reconcile route's check remains."""
    monkeypatch.setattr("app.auth.deps.credential_is_live", lambda *_args, **_kwargs: True)


def test_route_refuses_a_revoked_editor_when_auth_skips_liveness(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed(db)
    password = _user(client, db, "louis", "editor", [11, 12])
    agent, _cid = _agent(client, password)
    user_id = client.get("/api/auth/me", headers=password).json()["id"]
    monkeypatch.setenv(ENV, f"louis#{user_id}=12")
    revoked = client.delete(
        f"/api/admin/users/{user_id}/agent-credential",
        headers=_admin_headers(client),
    )
    assert revoked.status_code == 200, revoked.text
    _let_deps_ignore_liveness(monkeypatch)
    before = _runs(db)
    response = _post(client, agent)
    assert response.status_code == 403, response.text
    assert response.json() == REFUSAL
    assert _runs(db) == before
    assert "1000.00" not in response.text


def test_route_refuses_an_unissued_cid_when_auth_skips_liveness(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.auth.jwt import create_access_token

    _seed(db)
    password = _user(client, db, "louis", "editor", [11, 12])
    user_id = client.get("/api/auth/me", headers=password).json()["id"]
    monkeypatch.setenv(ENV, f"louis#{user_id}=11,louis#{user_id}=12")
    forged = {
        "Authorization": f"Bearer {create_access_token(user_id, agent=True, credential_id='999999999')}"
    }
    _let_deps_ignore_liveness(monkeypatch)
    before = _runs(db)
    response = _post(
        client,
        forged,
        account_id=11,
        opening_balance="0.00",
        closing_balance="0.00",
        statement="date,amount,payee\n",
    )
    assert response.status_code == 403, response.text
    assert response.json() == REFUSAL
    assert _runs(db) == before


def test_mcp_path_refuses_a_revoked_editor_when_auth_skips_liveness(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    import privacy_gate
    from client import NmrHttpClient
    from tools import reconcile_statement

    _seed(db)
    password = _user(client, db, "louis", "editor", [11, 12])
    agent, cid = _agent(client, password)
    user_id = client.get("/api/auth/me", headers=password).json()["id"]
    monkeypatch.setenv(ENV, f"louis#{user_id}=12")
    revoked = client.delete(
        f"/api/admin/users/{user_id}/agent-credential",
        headers=_admin_headers(client),
    )
    assert revoked.status_code == 200, revoked.text
    _let_deps_ignore_liveness(monkeypatch)
    token = agent["Authorization"].removeprefix("Bearer ")
    http = NmrHttpClient(http=client, token=token, credential_id=cid)
    privacy_gate.bind_client(http)
    before = _runs(db)
    try:
        seen = reconcile_statement(
            http,
            {
                "account_id": 12,
                "period_start": "2026-10-01",
                "period_end": "2026-10-31",
                "opening_balance": "0.00",
                "closing_balance": "0.00",
                "statement": "date,amount,payee\n",
            },
        )
    finally:
        privacy_gate.bind_client(None)
    assert seen == REFUSAL
    assert _runs(db) == before


def test_mcp_path_refuses_an_unissued_cid_when_auth_skips_liveness(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    import privacy_gate
    from app.auth.jwt import create_access_token
    from client import NmrHttpClient
    from tools import reconcile_statement

    _seed(db)
    password = _user(client, db, "louis", "editor", [11, 12])
    user_id = client.get("/api/auth/me", headers=password).json()["id"]
    monkeypatch.setenv(ENV, f"louis#{user_id}=11")
    token = create_access_token(user_id, agent=True, credential_id="999999999")
    _let_deps_ignore_liveness(monkeypatch)
    http = NmrHttpClient(http=client, token=token, credential_id="999999999")
    privacy_gate.bind_client(http)
    before = _runs(db)
    try:
        seen = reconcile_statement(
            http,
            {
                "account_id": 11,
                "period_start": "2026-10-01",
                "period_end": "2026-10-31",
                "opening_balance": "0.00",
                "closing_balance": "0.00",
                "statement": "date,amount,payee\n",
            },
        )
    finally:
        privacy_gate.bind_client(None)
    assert seen == REFUSAL
    assert _runs(db) == before
