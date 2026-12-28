"""AD-108: payday money is banded for a customer deployment and a non-owner.

The walk is not a list of known keys. Any numeric or money-shaped leaf inside
payday, including a field added later, fails the test until it is a dollar band.
Dates and booleans are not money. Agent envelopes and MCP forward_runway are
both checked. The hybrid seal is not part of this test.
"""

from __future__ import annotations

import re
from datetime import timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.auth.personal_deployment import deployment_label
from app.domain.balance import business_today
from client import NmrHttpClient
from tools import forward_runway

_EXACT_MONEY = re.compile(
    r"^[-\u2212]?\$?\s?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,2})?$"
)
_BAND = re.compile(
    r"^-?(?:0-10|10-50|50-100|100-500|500-1000|1000-5000|5000-10000|"
    r"10000-50000|50000-100000|100000\+)$"
)
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_REQUIRED = (
    "payday.left_to_assign",
    "payday.cash_floor",
    "payday.next_dip.projected",
)


def unbanded_money_fields(value: object, path: str = "payday") -> list[str]:
    """Paths of numeric or money-shaped leaves that are not dollar bands."""
    if isinstance(value, dict):
        found: list[str] = []
        for key, child in value.items():
            found.extend(unbanded_money_fields(child, f"{path}.{key}"))
        return found
    if isinstance(value, list):
        found = []
        for index, child in enumerate(value):
            found.extend(unbanded_money_fields(child, f"{path}[{index}]"))
        return found
    if isinstance(value, bool) or value is None:
        return []
    if isinstance(value, (int, float, Decimal)):
        return [path]
    if isinstance(value, str):
        text = value.strip()
        if _ISO_DATE.fullmatch(text) or _BAND.fullmatch(text):
            return []
        if _EXACT_MONEY.fullmatch(text):
            return [path]
    return []


def _assert_banded(payday: object) -> None:
    assert isinstance(payday, dict), payday
    leaks = unbanded_money_fields(payday)
    assert leaks == [], leaks
    flat = _leaves(payday, "payday")
    for path in _REQUIRED:
        assert path in flat, sorted(flat)
        assert _BAND.fullmatch(str(flat[path]).strip()), (path, flat[path])


def _leaves(value: object, path: str) -> dict[str, object]:
    if isinstance(value, dict):
        found: dict[str, object] = {}
        for key, child in value.items():
            found.update(_leaves(child, f"{path}.{key}"))
        return found
    if isinstance(value, list):
        found = {}
        for index, child in enumerate(value):
            found.update(_leaves(child, f"{path}[{index}]"))
        return found
    return {path: value}


def test_walker_flags_every_unbanded_money_leaf_and_ignores_bands() -> None:
    """A new field is caught. The check is not limited to today's key names."""
    payday = {
        "left_to_assign": "1000-5000",
        "cash_floor": "1000.00",
        "next_dip": {"date": "2027-01-04", "projected": "-400.50"},
        "ok_until_payday": False,
        "next_payday": "2026-12-15",
        "surplus": "$15.50",
        "buffer": {"cents": 40},
        "notes": ["hold", {"extra": "1,600.00"}],
    }
    assert unbanded_money_fields(payday) == [
        "payday.cash_floor",
        "payday.next_dip.projected",
        "payday.surplus",
        "payday.buffer.cents",
        "payday.notes[1].extra",
    ]


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _seed_account(engine: Engine) -> int:
    period_end = business_today() - timedelta(days=1)
    with engine.begin() as conn:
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
        conn.execute(
            text(
                """
                INSERT INTO statements (account_id, period_end, ending_balance)
                VALUES (:account_id, :period_end, '2500.00')
                """
            ),
            {"account_id": account_id, "period_end": period_end},
        )
    return int(account_id)


def _link(engine: Engine, user_id: int, account_id: int) -> None:
    with engine.begin() as conn:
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


def test_customer_and_non_owner_payday_has_no_unbanded_money(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Agent envelopes and MCP forward_runway band every payday money field."""
    monkeypatch.delenv("NMR_DEPLOYMENT", raising=False)
    assert deployment_label() == "customer"
    today = business_today()
    account_id = _seed_account(db)
    owner = _admin_headers(client)
    planned = client.post(
        "/api/ledger",
        headers=owner,
        json={
            "account_id": account_id,
            "amount": "-2500.00",
            "occurred_on": (today + timedelta(days=10)).isoformat(),
            "payee": "Demo Rent",
            "status": "planned",
        },
    )
    assert planned.status_code == 200, planned.text
    month = today.strftime("%Y-%m")
    owner_body = client.get(
        "/api/envelopes",
        headers=owner,
        params={"account_id": account_id, "month": month},
    )
    assert owner_body.status_code == 200, owner_body.text
    owner_payday = owner_body.json()["payday"]
    exact = unbanded_money_fields(owner_payday)
    assert "payday.left_to_assign" in exact
    assert "payday.cash_floor" in exact
    assert "payday.next_dip.projected" in exact

    with db.begin() as conn:
        auto_id = conn.execute(text("SELECT id FROM users WHERE is_automation = true")).scalar_one()
    _link(db, int(auto_id), account_id)
    agent_token = client.post(
        "/api/agent/auth",
        json={"agent_secret": "test-agent-shared-secret-32chars"},
    ).json()["access_token"]
    agent_headers = {"Authorization": f"Bearer {agent_token}"}
    agent_me = client.get("/api/auth/me", headers=agent_headers)
    assert agent_me.status_code == 200, agent_me.text
    assert agent_me.json()["is_automation"] is True
    assert agent_me.json()["role"] not in {"owner", "admin", "super_admin"}
    agent_envelopes = client.get(
        "/api/envelopes",
        headers=agent_headers,
        params={"account_id": account_id, "month": month},
    )
    assert agent_envelopes.status_code == 200, agent_envelopes.text
    _assert_banded(agent_envelopes.json()["payday"])

    created = client.post(
        "/api/admin/users",
        headers=owner,
        json={
            "username": "editor-payday",
            "email": "editor-payday@example.com",
            "password": "EditorPassword123!",
            "role": "editor",
            "account_ids": [],
        },
    )
    assert created.status_code == 200, created.text
    editor_id = created.json()["id"]
    _link(db, int(editor_id), account_id)
    editor_token = client.post(
        "/api/auth/login",
        json={"username": "editor-payday", "password": "EditorPassword123!"},
    ).json()["access_token"]
    editor_me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {editor_token}"})
    assert editor_me.json()["role"] == "editor"
    monkeypatch.delenv("NMR_SESSION_AUDIENCE", raising=False)

    for token, who in ((agent_token, "agent"), (editor_token, "editor")):
        masked = forward_runway(NmrHttpClient(http=client, token=token), {"account_id": account_id})
        assert isinstance(masked, dict), (who, masked)
        assert "payday" in masked, (who, masked)
        _assert_banded(masked["payday"])
