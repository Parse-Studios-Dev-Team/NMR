"""Agent reads name allowlisted accounts and omit the rest.

Fixtures are 2030 and fictional. This file does not use a 2026-12 cadence.
The odd-cent utility amount is invented. accounts.business stays false.
"""

from __future__ import annotations

import json
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

PASSWORD = "EditorPassword123!"
WHEN = "2030-04-08"
MONTH = "2030-04"
CHECKING = "Fictional Flats Checking"
SAVINGS = "Cedar Jar Savings"
BUSINESS = "Side Counter"
PAYEE = "Pinetop Grocery"


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _editor(client: TestClient, db: Engine, account_ids: list[int]) -> dict[str, str]:
    created = client.post(
        "/api/admin/users",
        headers=_admin_headers(client),
        json={
            "username": "rowan",
            "email": "rowan@example.com",
            "password": PASSWORD,
            "role": "editor",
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
        json={"username": "rowan", "password": PASSWORD},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _agent(client: TestClient, headers: dict[str, str]) -> dict[str, str]:
    user_id = client.get("/api/auth/me", headers=headers).json()["id"]
    issued = client.post(
        f"/api/admin/users/{user_id}/agent-credential",
        headers=_admin_headers(client),
    )
    assert issued.status_code == 200
    authed = client.post("/api/agent/auth", json={"agent_secret": issued.json()["agent_secret"]})
    assert authed.status_code == 200
    return {"Authorization": f"Bearer {authed.json()['access_token']}"}


@pytest.mark.real_household_allow_list
def test_agent_reads_allowlisted_accounts_and_hides_the_rest(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    frozen = date(2030, 4, 8)
    monkeypatch.setattr("app.domain.balance.business_today", lambda: frozen)
    monkeypatch.setattr("app.domain.budget_math.business_today", lambda: frozen)
    monkeypatch.setattr("app.domain.scheduled.business_today", lambda: frozen)
    admin = _admin_headers(client)
    ids: dict[str, int] = {}
    for name, kind in (
        (CHECKING, "checking"),
        (SAVINGS, "savings"),
        (BUSINESS, "checking"),
    ):
        created = client.post(
            "/api/accounts",
            headers=admin,
            json={"name": name, "type": kind},
        )
        assert created.status_code == 200, created.text
        ids[name] = int(created.json()["id"])
    monkeypatch.setenv(
        "NMR_HOUSEHOLD_ACCOUNT_IDS",
        f"{ids[CHECKING]},{ids[SAVINGS]}",
    )
    with db.begin() as conn:
        business_flag = conn.execute(
            text("SELECT business FROM accounts WHERE id = :account_id"),
            {"account_id": ids[BUSINESS]},
        ).scalar_one()
    assert business_flag is False
    editor = _editor(client, db, list(ids.values()))
    business_entry_id = 0
    for account_id, amount, payee in (
        (ids[CHECKING], "-18.40", PAYEE),
        (ids[BUSINESS], "9000.00", "Counter Intake"),
    ):
        posted = client.post(
            "/api/ledger",
            headers=admin,
            json={
                "account_id": account_id,
                "amount": amount,
                "occurred_on": WHEN,
                "posted_on": WHEN,
                "payee": payee,
                "status": "cleared",
            },
        )
        assert posted.status_code == 200, posted.text
        if account_id == ids[BUSINESS]:
            business_entry_id = int(posted.json()["entry"]["id"])

    agent = _agent(client, editor)
    hidden_entry = client.get(f"/api/mcp/ledger/{business_entry_id}", headers=agent)
    assert hidden_entry.status_code == 403
    assert hidden_entry.json()["detail"] == "Access denied"
    assert "Counter Intake" not in hidden_entry.text
    assert "9000.00" not in hidden_entry.text
    hidden_runway = client.get(
        "/api/runway",
        headers=agent,
        params={"account_id": ids[BUSINESS]},
    )
    assert hidden_runway.status_code == 403
    assert hidden_runway.json()["detail"] == "Access denied"
    assert "9000.00" not in hidden_runway.text
    visible_runway = client.get(
        "/api/runway",
        headers=agent,
        params={"account_id": ids[CHECKING], "horizon_days": 45, "step": "week"},
    )
    assert visible_runway.status_code == 200, visible_runway.text
    hidden_projection = client.get(
        "/api/projection",
        headers=agent,
        params={"account_id": ids[BUSINESS], "today": WHEN},
    )
    assert hidden_projection.status_code == 403
    assert hidden_projection.json()["detail"] == "Access denied"
    visible_projection = client.get(
        "/api/projection",
        headers=agent,
        params={"account_id": ids[CHECKING], "today": WHEN},
    )
    assert visible_projection.status_code == 200, visible_projection.text
    balances = client.get("/api/mcp/accounts/balances", headers=agent)
    assert balances.status_code == 200, balances.text
    rows = balances.json()["accounts"]
    assert [row["account_name"] for row in rows] == [CHECKING, SAVINGS]
    assert [row["account_type"] for row in rows] == ["checking", "savings"]
    assert [row["account_id"] for row in rows] == [ids[CHECKING], ids[SAVINGS]]
    blob = json.dumps(balances.json())
    assert BUSINESS not in blob
    assert "9000.00" not in blob

    denied = client.get(f"/api/mcp/accounts/{ids[BUSINESS]}/transactions", headers=agent)
    assert denied.status_code == 403
    assert denied.json()["detail"] == "Access denied"

    listed = client.get("/api/mcp/accounts", headers=agent)
    assert BUSINESS not in json.dumps(listed.json())

    tx = client.get(f"/api/mcp/accounts/{ids[CHECKING]}/transactions", headers=agent)
    assert tx.status_code == 200, tx.text
    page = tx.json()
    assert page["account_name"] == CHECKING
    assert page["account_type"] == "checking"
    assert page["entries"][0]["amount"] == "-18.40"
    assert page["entries"][0]["occurred_on"] == WHEN
    assert page["entries"][0]["account_name"] == CHECKING
    assert page["entries"][0]["account_type"] == "checking"
    assert page["entries"][0]["payee"] == PAYEE

    ledger = client.get("/api/mcp/ledger", headers=agent, params={"account_id": ids[CHECKING]})
    assert ledger.status_code == 200, ledger.text
    assert ledger.json()["entries"][0]["account_name"] == CHECKING
    assert ledger.json()["entries"][0]["account_type"] == "checking"
    hidden = client.get("/api/mcp/ledger", headers=agent)
    assert "Counter Intake" not in json.dumps(hidden.json())

    summary = client.get(
        f"/api/mcp/accounts/{ids[CHECKING]}/month-summary",
        headers=agent,
        params={"month": MONTH},
    )
    assert summary.status_code == 200, summary.text
    assert summary.json()["account_name"] == CHECKING
    assert summary.json()["account_type"] == "checking"
    assert summary.json()["month"] == MONTH

    envelopes = client.get(
        "/api/envelopes",
        headers=agent,
        params={"account_id": ids[CHECKING], "month": MONTH},
    )
    assert envelopes.status_code == 200, envelopes.text
    assert envelopes.json()["account_name"] == CHECKING
    assert envelopes.json()["account_type"] == "checking"

    business_envelopes = client.get(
        "/api/envelopes",
        headers=agent,
        params={"account_id": ids[BUSINESS], "month": MONTH},
    )
    assert business_envelopes.status_code == 403

    assigned = client.put(
        "/api/envelopes",
        headers=admin,
        json={
            "account_id": ids[CHECKING],
            "month": MONTH,
            "category": "Market Basket",
            "assigned": "40.00",
        },
    )
    assert assigned.status_code == 200, assigned.text
    named = client.get(
        "/api/envelopes",
        headers=agent,
        params={"account_id": ids[CHECKING], "month": MONTH},
    )
    assert named.status_code == 200, named.text
    categories = [row["category"] for row in named.json()["envelopes"]]
    assert "Market Basket" in categories
    assert not any(str(name).startswith("Category-") for name in categories)

    for account_id, payee, amount, nxt in (
        (ids[CHECKING], "Pinetop Power", "-21.99", "2030-06-03"),
        (ids[CHECKING], "Cedar Rent", "-640.00", "2030-06-15"),
        (ids[BUSINESS], "Counter Lease", "-9000.00", "2030-06-20"),
    ):
        created = client.post(
            "/api/scheduled",
            headers=admin,
            json={
                "account_id": account_id,
                "payee": payee,
                "amount": amount,
                "cadence": "monthly",
                "next_date": nxt,
            },
        )
        assert created.status_code == 200, created.text

    scheduled = client.get("/api/scheduled", headers=agent, params={"account_id": ids[CHECKING]})
    assert scheduled.status_code == 200, scheduled.text
    found = {(row["payee"], row["amount"], row["next_date"]) for row in scheduled.json()["scheduled"]}
    assert ("Pinetop Power", "-21.99", "2030-06-03") in found
    assert ("Cedar Rent", "-640.00", "2030-06-15") in found
    hidden_schedules = client.get("/api/scheduled", headers=agent)
    hidden_blob = json.dumps(hidden_schedules.json())
    assert "Counter Lease" not in hidden_blob
    assert "-9000.00" not in hidden_blob
    denied_schedule = client.get(
        "/api/scheduled",
        headers=agent,
        params={"account_id": ids[BUSINESS]},
    )
    assert denied_schedule.status_code == 403
    owner_schedules = client.get("/api/scheduled", headers=admin)
    assert "Counter Lease" in json.dumps(owner_schedules.json())

    owner = client.get("/api/accounts/balances", headers=admin)
    assert owner.status_code == 200, owner.text
    owner_names = [row["name"] for row in owner.json()["accounts"]]
    assert BUSINESS in owner_names
    assert CHECKING in owner_names


@pytest.mark.real_household_allow_list
def test_unset_allow_list_serves_an_agent_nothing_unmasked(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    monkeypatch.delenv("NMR_HOUSEHOLD_ACCOUNT_IDS", raising=False)
    admin = _admin_headers(client)
    created = client.post(
        "/api/accounts",
        headers=admin,
        json={"name": CHECKING, "type": "checking"},
    )
    assert created.status_code == 200, created.text
    account_id = int(created.json()["id"])
    posted = client.post(
        "/api/ledger",
        headers=admin,
        json={
            "account_id": account_id,
            "amount": "-18.40",
            "occurred_on": WHEN,
            "posted_on": WHEN,
            "payee": PAYEE,
            "status": "cleared",
        },
    )
    assert posted.status_code == 200, posted.text
    entry_id = int(posted.json()["entry"]["id"])
    editor = _editor(client, db, [account_id])
    agent = _agent(client, editor)

    listed = client.get("/api/mcp/accounts", headers=agent)
    assert listed.status_code == 200, listed.text
    assert listed.json()["accounts"] == []
    balances = client.get("/api/mcp/accounts/balances", headers=agent)
    assert balances.json()["accounts"] == []
    denied = client.get(f"/api/mcp/accounts/{account_id}/transactions", headers=agent)
    assert denied.status_code == 403
    assert PAYEE not in denied.text
    one = client.get(f"/api/mcp/ledger/{entry_id}", headers=agent)
    assert one.status_code == 403
    assert PAYEE not in one.text
    runway = client.get("/api/runway", headers=agent, params={"account_id": account_id})
    assert runway.status_code == 403
    assert "-18.40" not in runway.text

    owner = client.get("/api/accounts", headers=admin)
    assert any(row["id"] == account_id for row in owner.json()["accounts"])
