"""Spoken answers call the existing forecast and balance routes. They do not write a second balance."""

import json
import re
from datetime import date
from decimal import Decimal

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

import privacy_gate
from app.auth.owner_write import OWNER_WRITE_REFUSAL
from client import NmrHttpClient
from tools import apply_owner_answers, create_client_account, reset_current_account, voice_query


def _agent(client: TestClient) -> NmrHttpClient:
    token = client.post(
        "/api/agent/auth",
        json={"agent_secret": "test-agent-shared-secret-32chars"},
    ).json()["access_token"]
    return NmrHttpClient(http=client, token=token)


def _owner(client: TestClient) -> NmrHttpClient:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return NmrHttpClient(http=client, token=token)


def test_voice_query_reads_available_and_writes_nothing(client: TestClient, db: Engine) -> None:
    reset_current_account()
    owner = _owner(client)
    mcp = _agent(client)
    payload = {
        "name": "FAKE VOICE SHOP",
        "type": "checking",
        "opening_balance": "25.00",
        "opening_date": "2026-09-30",
    }
    with db.connect() as conn:
        accounts_before = int(conn.execute(text("SELECT COUNT(*) FROM accounts")).scalar_one())
    with pytest.raises(httpx.HTTPStatusError) as caught:
        create_client_account(mcp, payload)
    assert json.loads(str(caught.value)) == OWNER_WRITE_REFUSAL
    with db.connect() as conn:
        assert int(conn.execute(text("SELECT COUNT(*) FROM accounts")).scalar_one()) == accounts_before
    opened = create_client_account(owner, payload)
    account_id = opened["id"]
    with db.connect() as conn:
        before = conn.execute(
            text("SELECT COUNT(*) FROM ledger_entries WHERE account_id = :id"),
            {"id": account_id},
        ).scalar_one()
    spoken = voice_query(
        mcp,
        {"question": "What can I spend?", "account_id": account_id, "as_of": "2026-10-25"},
    )
    assert spoken["ok"] is True
    assert spoken["writes"] == 0
    assert Decimal(str(spoken["available"])) == Decimal("25.00")
    assert "25.00" in spoken["spoken_answer"]
    with db.connect() as conn:
        after = conn.execute(
            text("SELECT COUNT(*) FROM ledger_entries WHERE account_id = :id"),
            {"id": account_id},
        ).scalar_one()
    assert after == before


def test_voice_query_what_if_speaks_ranges_without_the_payee(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    """The what-if sentence voice_query speaks is the forecast answer, not a second balance."""
    frozen = lambda: date(2026, 10, 27)
    monkeypatch.setattr("app.domain.balance.business_today", frozen)
    monkeypatch.setattr("app.domain.projection.business_today", frozen)
    monkeypatch.setenv("NMR_SESSION_AUDIENCE", "owner")
    reset_current_account()
    mcp = _owner(client)
    privacy_gate.bind_client(mcp)
    try:
        opened = create_client_account(
            mcp,
            {
                "name": "FAKE WHAT IF SHOP",
                "type": "checking",
                "opening_balance": "10000.00",
                "opening_date": "2026-09-30",
            },
        )
        account_id = opened["id"]
        with db.connect() as conn:
            before = conn.execute(
                text("SELECT COUNT(*) FROM ledger_entries WHERE account_id = :id"),
                {"id": account_id},
            ).scalar_one()
        spoken = voice_query(
            mcp,
            {
                "question": "What if we hire?",
                "account_id": account_id,
                "horizon": "2026-12-31",
                "what_if": [
                    {
                        "amount": "-4000.00",
                        "start": "2026-12-01",
                        "cadence": "once",
                        "payee": "Dr. Hire",
                    }
                ],
            },
        )
    finally:
        privacy_gate.bind_client(None)
    assert spoken["ok"] is True
    assert spoken["writes"] == 0
    assert Decimal(spoken["forecast"]["baseline_projected"]) == Decimal("10000.00")
    assert Decimal(spoken["forecast"]["what_if_projected"]) == Decimal("6000.00")
    answer = spoken["spoken_answer"]
    assert re.search(r"\d+\.\d{2}", answer) is None
    assert "Dr. Hire" not in answer
    assert "10000.00" not in answer
    assert "6000.00" not in answer
    from app.domain.projection import spoken_sentences

    assert len(spoken_sentences(answer)) <= 2
    with db.connect() as conn:
        after = conn.execute(
            text("SELECT COUNT(*) FROM ledger_entries WHERE account_id = :id"),
            {"id": account_id},
        ).scalar_one()
    assert after == before


def test_apply_owner_answers_files_many_rows_in_one_categorize_call(
    client: TestClient, db: Engine
) -> None:
    reset_current_account()
    owner = _owner(client)
    agent = _agent(client)
    opened = create_client_account(owner, {"name": "FAKE ANSWER SHOP", "type": "checking"})
    added = owner.add_transactions(
        {
            "account_id": opened["id"],
            "import_key": "answers",
            "default_status": "cleared",
            "entries": [
                {
                    "client_id": "shell",
                    "amount": "-48.12",
                    "occurred_on": "2026-09-04",
                    "payee": "SHELL OIL",
                },
                {
                    "client_id": "race",
                    "amount": "-31.40",
                    "occurred_on": "2026-09-05",
                    "payee": "RACETRAC",
                },
            ],
        }
    )
    ids = [row["id"] for row in added["created"]]
    answers = {
        "answers": [
            {"id": ids[0], "category": "Fuel"},
            {"id": ids[1], "category": "Fuel"},
        ]
    }
    with db.connect() as conn:
        splits_before = int(conn.execute(text("SELECT COUNT(*) FROM ledger_splits")).scalar_one())
    refused = apply_owner_answers(agent, answers)
    assert refused["status"] == 403
    assert refused["code"] == "ACCESS_DENIED"
    with db.connect() as conn:
        assert int(conn.execute(text("SELECT COUNT(*) FROM ledger_splits")).scalar_one()) == splits_before
    calls = {"n": 0}
    real = owner.categorize_rows

    def counting(payload: dict) -> dict:
        calls["n"] += 1
        return real(payload)

    owner.categorize_rows = counting
    filed = apply_owner_answers(
        owner,
        {
            "answers": [
                {"id": ids[0], "category": "Fuel"},
                {"id": ids[1], "category": "Fuel"},
            ]
        },
    )
    assert calls["n"] == 1
    assert filed["ok"] is True
    assert filed["changed"] == 2
    assert filed["writes"] == 2
    token = client.post(
        "/api/agent/auth",
        json={"agent_secret": "test-agent-shared-secret-32chars"},
    ).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    for entry_id in ids:
        entry = client.get(f"/api/mcp/ledger/{entry_id}", headers=headers)
        assert entry.status_code == 200, entry.text
        assert entry.json()["splits"] == [{"category": "Fuel", "amount": entry.json()["splits"][0]["amount"]}]
        assert entry.json()["splits"][0]["category"] == "Fuel"
