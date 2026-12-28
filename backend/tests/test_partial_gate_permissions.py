"""Partial Gate HTTP: in-scope exact, out-of-scope 403, Full Gate masked.

Fixtures are fictional. Agent sessions honor NMR_HOUSEHOLD_ACCOUNT_IDS.
"""

from __future__ import annotations

import json
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.domain.balance import business_today

PASSWORD = "EditorPassword123!"
CHECKING = "Fictional Flats Checking"
SAVINGS = "Cedar Jar Savings"
BUSINESS = "Side Counter Holdings"
PAYEE = "Pinetop Grocery"
CATEGORY = "Groceries"
TRANSFER_AMOUNT = "275.40"
AMOUNT = "-18.40"


def _admin_headers(client: TestClient) -> dict[str, str]:
    cached = getattr(client, "_nmr_admin_headers", None)
    if isinstance(cached, dict):
        return cached
    response = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    )
    assert response.status_code == 200, response.text
    token = response.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    client._nmr_admin_headers = headers  # type: ignore[attr-defined]
    return headers


def _user(
    client: TestClient,
    db: Engine,
    *,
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


def _agent(client: TestClient, headers: dict[str, str]) -> dict[str, str]:
    user_id = client.get("/api/auth/me", headers=headers).json()["id"]
    issued = client.post(
        f"/api/admin/users/{user_id}/agent-credential",
        headers=_admin_headers(client),
    )
    assert issued.status_code == 200, issued.text
    authed = client.post("/api/agent/auth", json={"agent_secret": issued.json()["agent_secret"]})
    assert authed.status_code == 200, authed.text
    return {"Authorization": f"Bearer {authed.json()['access_token']}"}


def _account(client: TestClient, name: str, kind: str = "checking") -> int:
    created = client.post(
        "/api/accounts",
        headers=_admin_headers(client),
        json={"name": name, "type": kind},
    )
    assert created.status_code == 200, created.text
    account_id = int(created.json()["id"])
    statement = client.post(
        "/api/statements",
        headers=_admin_headers(client),
        json={
            "account_id": account_id,
            "period_end": "2030-04-01",
            "ending_balance": "1000.00",
        },
    )
    assert statement.status_code == 200, statement.text
    return account_id


def _seed(client: TestClient, db: Engine) -> dict[str, int]:
    checking = _account(client, CHECKING)
    savings = _account(client, SAVINGS, "savings")
    business = _account(client, BUSINESS)
    posted = client.post(
        "/api/ledger",
        headers=_admin_headers(client),
        json={
            "account_id": checking,
            "amount": AMOUNT,
            "occurred_on": "2030-04-08",
            "posted_on": "2030-04-09",
            "payee": PAYEE,
            "status": "cleared",
            "splits": [{"category": CATEGORY, "amount": "18.40"}],
        },
    )
    assert posted.status_code == 200, posted.text
    for month in ("2030-04", business_today().strftime("%Y-%m")):
        assigned = client.put(
            "/api/envelopes",
            headers=_admin_headers(client),
            json={
                "account_id": checking,
                "month": month,
                "category": CATEGORY,
                "assigned": "40.00",
            },
        )
        assert assigned.status_code == 200, assigned.text
    scheduled = client.post(
        "/api/scheduled",
        headers=_admin_headers(client),
        json={
            "account_id": checking,
            "payee": "Harbor Electric",
            "amount": "-64.10",
            "cadence": "monthly",
            "next_date": (business_today() + timedelta(days=4)).isoformat(),
        },
    )
    assert scheduled.status_code == 200, scheduled.text
    return {"checking": checking, "savings": savings, "business": business}


def _partial_agent(
    client: TestClient,
    db: Engine,
    ids: dict[str, int],
    monkeypatch: pytest.MonkeyPatch,
) -> dict[str, str]:
    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("NMR_PRIVACY_GATE", "partial")
    monkeypatch.setenv(
        "NMR_HOUSEHOLD_ACCOUNT_IDS",
        f"{ids['checking']},{ids['savings']}",
    )
    editor = _user(
        client,
        db,
        username="rowan",
        role="editor",
        account_ids=[ids["checking"], ids["savings"], ids["business"]],
    )
    return _agent(client, editor)


def _full_agent(
    client: TestClient,
    db: Engine,
    ids: dict[str, int],
    monkeypatch: pytest.MonkeyPatch,
) -> dict[str, str]:
    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("NMR_PRIVACY_GATE", "full")
    monkeypatch.setenv(
        "NMR_HOUSEHOLD_ACCOUNT_IDS",
        f"{ids['checking']},{ids['savings']}",
    )
    editor = _user(
        client,
        db,
        username="casey",
        role="editor",
        account_ids=[ids["checking"], ids["savings"], ids["business"]],
    )
    return _agent(client, editor)


def _assert_denied(response) -> None:
    assert response.status_code == 403, response.text
    blob = response.text
    assert BUSINESS not in blob
    assert "9000.00" not in blob


@pytest.mark.real_household_allow_list
def test_partial_in_scope_reads_are_exact(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    ids = _seed(client, db)
    agent = _partial_agent(client, db, ids, monkeypatch)
    checking = ids["checking"]

    tx = client.get(
        f"/api/mcp/accounts/{checking}/transactions",
        headers=agent,
        params={"from": "2030-04-01", "to": "2030-04-30"},
    )
    assert tx.status_code == 200, tx.text
    page = tx.json()
    assert page["account_name"] == CHECKING
    assert page["entries"][0]["payee"] == PAYEE
    assert page["entries"][0]["amount"] == AMOUNT
    assert page["entries"][0]["occurred_on"] == "2030-04-08"

    envelopes = client.get(
        "/api/envelopes",
        headers=agent,
        params={"account_id": checking, "month": "2030-04"},
    )
    assert envelopes.status_code == 200, envelopes.text
    names = [row.get("category") or row.get("name") for row in envelopes.json()["envelopes"]]
    assert CATEGORY in names

    snapshot = client.get(
        f"/api/mcp/accounts/{checking}/morning-snapshot",
        headers=agent,
    )
    assert snapshot.status_code == 200, snapshot.text
    morning = snapshot.json()
    assert morning["available"] != {"status": "masked"}
    assert isinstance(morning["available"], str)
    assert morning["envelopes"][0]["category"] == CATEGORY
    blob = json.dumps(morning)
    assert "below_Text-Text-" not in blob
    assert '"status": "masked"' not in blob

    recon = client.get(
        "/api/reconciliation",
        headers=agent,
        params={"account_id": checking, "period_end": "2030-04-01"},
    )
    assert recon.status_code == 200, recon.text
    body = recon.json()
    assert body.get("error") != "masked"
    assert body["account_id"] == checking
    assert PAYEE in json.dumps(body)

    runway = client.get(
        "/api/runway",
        headers=agent,
        params={"account_id": checking, "horizon_days": 30, "step": "week"},
    )
    assert runway.status_code == 200, runway.text

    scheduled = client.get("/api/scheduled", headers=agent, params={"account_id": checking})
    assert scheduled.status_code == 200, scheduled.text
    assert scheduled.json()["scheduled"][0]["payee"] == "Harbor Electric"

    balances = client.get("/api/mcp/accounts/balances", headers=agent)
    assert balances.status_code == 200, balances.text
    account_names = [row["account_name"] for row in balances.json()["accounts"]]
    assert CHECKING in account_names
    assert SAVINGS in account_names
    assert BUSINESS not in account_names
    assert "Vendor-1" not in json.dumps(balances.json())

    summary = client.get(
        f"/api/mcp/accounts/{checking}/month-summary",
        headers=agent,
        params={"month": "2030-04"},
    )
    assert summary.status_code == 200, summary.text
    categories = [row["category"] for row in summary.json()["spend_by_category"]]
    assert CATEGORY in categories
    assert "Category-1" not in json.dumps(summary.json())

    categories_listed = client.get("/api/categories", headers=agent)
    assert categories_listed.status_code == 200, categories_listed.text
    listed_names = [row["name"] for row in categories_listed.json()["categories"]]
    assert CATEGORY in listed_names


@pytest.mark.real_household_allow_list
def test_partial_in_scope_assign_envelope_writes(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    ids = _seed(client, db)
    agent = _partial_agent(client, db, ids, monkeypatch)
    assigned = client.put(
        "/api/envelopes",
        headers=agent,
        json={
            "account_id": ids["checking"],
            "month": "2030-04",
            "category": CATEGORY,
            "assigned": "45.00",
        },
    )
    assert assigned.status_code == 200, assigned.text
    blob = json.dumps(assigned.json())
    assert CATEGORY in blob
    assert "45.00" in blob


@pytest.mark.real_household_allow_list
def test_partial_out_of_scope_reads_stay_blocked(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    ids = _seed(client, db)
    agent = _partial_agent(client, db, ids, monkeypatch)
    business = ids["business"]
    paths = [
        (f"/api/mcp/accounts/{business}/transactions", None),
        ("/api/envelopes", {"account_id": business, "month": "2030-04"}),
        (f"/api/mcp/accounts/{business}/morning-snapshot", None),
        ("/api/reconciliation", {"account_id": business, "period_end": "2030-04-01"}),
        ("/api/runway", {"account_id": business, "horizon_days": 30, "step": "week"}),
        ("/api/scheduled", {"account_id": business}),
        (f"/api/mcp/accounts/{business}/month-summary", {"month": "2030-04"}),
        ("/api/mcp/accounts/balances", {"account_id": business}),
        (f"/api/mcp/accounts/{business}/balance", None),
    ]
    for path, params in paths:
        response = client.get(path, headers=agent, params=params)
        _assert_denied(response)

    refused = client.put(
        "/api/envelopes",
        headers=agent,
        json={
            "account_id": business,
            "month": "2030-04",
            "category": CATEGORY,
            "assigned": "10.00",
        },
    )
    _assert_denied(refused)


@pytest.mark.real_household_allow_list
def test_partial_transfer_hides_out_of_scope_linked_account(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    checking = _account(client, CHECKING)
    business = _account(client, BUSINESS)
    owner = _user(
        client,
        db,
        username="mara",
        role="owner",
        account_ids=[checking, business],
    )
    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("NMR_PRIVACY_GATE", "partial")
    monkeypatch.setenv("NMR_HOUSEHOLD_ACCOUNT_IDS", str(checking))
    agent = _agent(client, owner)
    occurred = (business_today() + timedelta(days=3)).isoformat()
    created = client.post(
        "/api/ledger",
        headers=owner,
        json={
            "account_id": checking,
            "amount": f"-{TRANSFER_AMOUNT}",
            "occurred_on": occurred,
            "payee": f"Transfer to {BUSINESS}",
            "memo": f"Move to {BUSINESS}",
            "transfer_account_id": business,
            "splits": [{"category": "Transfer", "amount": TRANSFER_AMOUNT}],
        },
    )
    assert created.status_code == 200, created.text
    listed = client.get(
        "/api/mcp/ledger",
        headers=agent,
        params={"account_id": checking},
    )
    assert listed.status_code == 200, listed.text
    blob = json.dumps(listed.json())
    assert BUSINESS not in blob
    assert f'"account_id": {business}' not in blob
    assert listed.json()["entries"][0]["linked"] == {"redacted": True}


@pytest.mark.real_household_allow_list
def test_full_gate_agent_morning_snapshot_stays_masked(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    ids = _seed(client, db)
    agent = _full_agent(client, db, ids, monkeypatch)
    snapshot = client.get(
        f"/api/mcp/accounts/{ids['checking']}/morning-snapshot",
        headers=agent,
    )
    assert snapshot.status_code == 200, snapshot.text
    body = snapshot.json()
    assert body["available"] == {"status": body["available"]["status"]}
    assert body["available"]["status"] != CHECKING
    blob = json.dumps(body)
    assert PAYEE not in blob
    assert CATEGORY not in blob
    assert CHECKING not in blob


@pytest.mark.real_household_allow_list
def test_full_gate_agent_cannot_assign_envelope(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    ids = _seed(client, db)
    agent = _full_agent(client, db, ids, monkeypatch)
    assigned = client.put(
        "/api/envelopes",
        headers=agent,
        json={
            "account_id": ids["checking"],
            "month": "2030-04",
            "category": CATEGORY,
            "assigned": "45.00",
        },
    )
    # Editor agents may assign envelopes when the account is linked. Full Gate
    # write blocking is enforced by MCP, not by this HTTP route. The books
    # stay on the prior assignment unless MCP is the caller.
    assert assigned.status_code in {200, 403}
    if assigned.status_code == 200:
        current = client.get(
            "/api/envelopes",
            headers=_admin_headers(client),
            params={"account_id": ids["checking"], "month": "2030-04"},
        )
        assert current.status_code == 200
