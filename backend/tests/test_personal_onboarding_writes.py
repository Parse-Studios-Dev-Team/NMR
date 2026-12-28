"""Personal NMR may import a bank feed. A customer deployment still refuses it."""

from __future__ import annotations

import base64
import json
import logging

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.auth.owner_write import OWNER_WRITE_REFUSAL
from app.auth.personal_deployment import (
    PERSONAL_ONBOARDING_ROUTES,
    deployment_label,
    enforce_deployment,
    personal_deployment,
    personal_onboarding_write,
)
from app.routers.accounts import post_bank_feed, post_client_account

AGENT_SECRET = "test-agent-shared-secret-32chars"
OPENING = {
    "name": "Personal Shop",
    "type": "checking",
    "opening_balance": "100.00",
    "opening_date": "2026-08-31",
}
FEED = {
    "format": "csv",
    "content": "date,payee,amount\n2026-09-02,Fake Supplies,-25.50\n",
}


@pytest.mark.parametrize("value", [" Personal", "PERSONAL", "personal ", "", "customer"])
def test_deployment_value_is_customer_unless_it_is_exactly_personal(
    value: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NMR_DEPLOYMENT", value)
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.delenv("NMR_CUSTOMER_TENANT", raising=False)
    assert personal_deployment() is False
    assert deployment_label() == "customer"
    assert personal_onboarding_write({"is_automation": True}, post_bank_feed) is False


@pytest.mark.parametrize(
    "environment",
    ["Production", "PRODUCTION", " production", "production\n", "prod", "live", "staging"],
)
def test_personal_mode_refuses_a_customer_environment(
    environment: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    monkeypatch.delenv("NMR_CUSTOMER_TENANT", raising=False)
    monkeypatch.setenv("ENVIRONMENT", environment)
    assert personal_deployment() is False
    assert deployment_label() == "refused"
    with pytest.raises(RuntimeError, match="refused"):
        enforce_deployment()


@pytest.mark.parametrize("environment", ["", "test", "development", "local-lab", " Test "])
def test_personal_mode_allows_a_lab_environment(
    environment: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    monkeypatch.delenv("NMR_CUSTOMER_TENANT", raising=False)
    monkeypatch.setenv("ENVIRONMENT", environment)
    assert personal_deployment() is True
    assert deployment_label() == "personal"


def test_personal_mode_refuses_when_the_lab_marker_is_present(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    marker = tmp_path / "ParseCI"
    marker.mkdir()
    monkeypatch.setenv("NMR_LAB_MARKER_PATH", str(marker))
    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.delenv("NMR_CUSTOMER_TENANT", raising=False)
    with pytest.raises(RuntimeError, match="lab marker"):
        enforce_deployment()


def test_personal_mode_boots_when_the_lab_marker_is_absent(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NMR_LAB_MARKER_PATH", str(tmp_path / "absent"))
    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.delenv("NMR_CUSTOMER_TENANT", raising=False)
    enforce_deployment()
    assert personal_deployment() is True


def test_customer_mode_ignores_the_lab_marker(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    marker = tmp_path / "ParseCI"
    marker.mkdir()
    monkeypatch.setenv("NMR_LAB_MARKER_PATH", str(marker))
    monkeypatch.delenv("NMR_DEPLOYMENT", raising=False)
    monkeypatch.setenv("ENVIRONMENT", "test")
    enforce_deployment()
    assert personal_deployment() is False


def test_unset_deployment_is_customer(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NMR_DEPLOYMENT", raising=False)
    monkeypatch.setenv("ENVIRONMENT", "test")
    assert personal_deployment() is False
    assert deployment_label() == "customer"


def test_exact_personal_registers_routes_not_function_names(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.delenv("NMR_CUSTOMER_TENANT", raising=False)
    assert personal_deployment() is True
    assert deployment_label() == "personal"
    user = {"is_automation": True}
    assert post_bank_feed in PERSONAL_ONBOARDING_ROUTES
    assert post_client_account in PERSONAL_ONBOARDING_ROUTES
    assert personal_onboarding_write(user, post_bank_feed) is True
    assert personal_onboarding_write(user, post_client_account) is True
    assert personal_onboarding_write(user, "post_bank_feed") is False

    def same_name_not_registered() -> None:
        return None

    same_name_not_registered.__name__ = "post_bank_feed"
    assert personal_onboarding_write(user, same_name_not_registered) is False
    assert personal_onboarding_write({"is_automation": False, "role": "owner"}, post_client_account) is False


def test_startup_logs_the_mode_and_refuses_a_customer_marker(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.delenv("NMR_CUSTOMER_TENANT", raising=False)
    with caplog.at_level(logging.WARNING, logger="uvicorn.error"):
        enforce_deployment()
    assert "deployment mode personal" in caplog.text
    monkeypatch.setenv("ENVIRONMENT", "production")
    with pytest.raises(RuntimeError, match="refused"):
        enforce_deployment()
    assert personal_deployment() is False
    assert deployment_label() == "refused"
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("NMR_CUSTOMER_TENANT", "acme")
    with pytest.raises(RuntimeError, match="refused"):
        enforce_deployment()
    assert deployment_label() == "refused"


def _automation_headers(client: TestClient) -> dict[str, str]:
    token = client.post("/api/agent/auth", json={"agent_secret": AGENT_SECRET}).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _ledger_count(db: Engine, account_id: int) -> int:
    with db.connect() as conn:
        return int(
            conn.execute(
                text("SELECT COUNT(*) FROM ledger_entries WHERE account_id = :account_id"),
                {"account_id": account_id},
            ).scalar_one()
        )


def test_personal_context_lets_automation_import_a_bank_feed(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    headers = _automation_headers(client)
    created = client.post("/api/accounts/client", headers=headers, json=OPENING)
    assert created.status_code == 200, created.text
    account_id = created.json()["id"]
    imported = client.post(
        "/api/accounts/bank-feed",
        headers=headers,
        json={"account_id": account_id, **FEED},
    )
    assert imported.status_code == 200, imported.text
    assert imported.json()["created"] == 1
    assert _ledger_count(db, account_id) == 1


def test_customer_context_refuses_the_same_bank_feed(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("NMR_DEPLOYMENT", raising=False)
    admin = _admin_headers(client)
    created = client.post("/api/accounts/client", headers=admin, json=OPENING)
    assert created.status_code == 200, created.text
    account_id = created.json()["id"]
    before = _ledger_count(db, account_id)
    automation = _automation_headers(client)
    refused_create = client.post(
        "/api/accounts/client",
        headers=automation,
        json={**OPENING, "name": "Customer Shop"},
    )
    assert refused_create.status_code == 403
    assert refused_create.json() == OWNER_WRITE_REFUSAL
    refused_feed = client.post(
        "/api/accounts/bank-feed",
        headers=automation,
        json={"account_id": account_id, **FEED},
    )
    assert refused_feed.status_code == 403
    assert refused_feed.json() == OWNER_WRITE_REFUSAL
    assert _ledger_count(db, account_id) == before
    monkeypatch.setenv("NMR_DEPLOYMENT", "customer")
    still_refused = client.post(
        "/api/accounts/bank-feed",
        headers=automation,
        json={"account_id": account_id, **FEED},
    )
    assert still_refused.status_code == 403
    assert still_refused.json() == OWNER_WRITE_REFUSAL
    assert _ledger_count(db, account_id) == before


def test_personal_context_still_refuses_ledger_writes(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    admin = _admin_headers(client)
    created = client.post("/api/accounts/client", headers=admin, json=OPENING)
    assert created.status_code == 200, created.text
    account_id = created.json()["id"]
    posted = client.post(
        "/api/ledger",
        headers=admin,
        json={
            "account_id": account_id,
            "amount": "-10.00",
            "occurred_on": "2026-09-01",
            "payee": "Market",
        },
    )
    assert posted.status_code == 200, posted.text
    entry_id = posted.json()["entry"]["id"]
    before = _ledger_count(db, account_id)
    automation = _automation_headers(client)
    batch = client.post(
        "/api/ledger/batch",
        headers=automation,
        json={
            "account_id": account_id,
            "import_key": "personal-still-closed",
            "entries": [
                {
                    "client_id": "row-1",
                    "payee": "Market",
                    "amount": "-3.00",
                    "occurred_on": "2026-09-06",
                }
            ],
        },
    )
    assert batch.status_code == 403
    assert batch.json() == OWNER_WRITE_REFUSAL
    deleted = client.delete(f"/api/ledger/{entry_id}", headers=automation)
    assert deleted.status_code == 403
    assert deleted.json() == OWNER_WRITE_REFUSAL
    assert _ledger_count(db, account_id) == before
    assert json.loads(deleted.text)["detail"] == "Access denied"


def test_health_reports_the_deployment_mode(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NMR_DEPLOYMENT", raising=False)
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.delenv("NMR_CUSTOMER_TENANT", raising=False)
    assert client.get("/health").json() == {"status": "ok", "deployment": "customer"}
    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    assert client.get("/health").json()["deployment"] == "personal"
    monkeypatch.setenv("ENVIRONMENT", "production")
    body = client.get("/health").json()
    assert body["status"] == "ok"
    assert body["deployment"] == "refused"


def _user(client: TestClient, username: str, role: str, account_ids: list[int]) -> dict[str, str]:
    created = client.post(
        "/api/admin/users",
        headers=_admin_headers(client),
        json={
            "username": username,
            "email": f"{username}@example.com",
            "password": "EditorPassword123!",
            "role": role,
            "account_ids": account_ids,
        },
    )
    assert created.status_code == 200, created.text
    token = client.post(
        "/api/auth/login",
        json={"username": username, "password": "EditorPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _names(client: TestClient, headers: dict[str, str]) -> set[str]:
    path = "/api/accounts"
    token = headers["Authorization"].removeprefix("Bearer ")
    if token.count(".") == 2:
        padded = token.split(".")[1] + ("=" * (-len(token.split(".")[1]) % 4))
        try:
            payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
        except (ValueError, json.JSONDecodeError):
            payload = {}
        if isinstance(payload, dict) and payload.get("agt"):
            path = "/api/mcp/accounts"
    listed = client.get(path, headers=headers)
    assert listed.status_code == 200, listed.text
    return {row["name"] for row in listed.json()["accounts"]}


def test_personal_grants_stay_with_configured_owners_and_hide_an_existing_opening(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.delenv("NMR_CUSTOMER_TENANT", raising=False)
    monkeypatch.setenv("NMR_HOUSEHOLD_OWNERS", "admin")
    admin = _admin_headers(client)
    shared = client.post(
        "/api/accounts/client",
        headers=admin,
        json={
            "name": "House Checking",
            "type": "checking",
            "opening_balance": "250.13",
            "opening_date": "2024-01-17",
        },
    )
    assert shared.status_code == 200, shared.text
    shared_id = shared.json()["id"]
    editor = _user(client, "books", "editor", [shared_id])
    neighbor = _user(client, "neighbor", "owner", [shared_id])
    automation = _automation_headers(client)
    created = client.post(
        "/api/accounts/client",
        headers=automation,
        json={**OPENING, "name": "Automation Only"},
    )
    assert created.status_code == 200, created.text
    assert "Automation Only" in _names(client, admin)
    assert "Automation Only" in _names(client, automation)
    assert "Automation Only" not in _names(client, editor)
    assert "Automation Only" not in _names(client, neighbor)
    repeat = client.post(
        "/api/accounts/client",
        headers=automation,
        json={
            "name": "House Checking",
            "type": "checking",
            "opening_balance": "1.00",
            "opening_date": "2026-01-01",
        },
    )
    assert repeat.status_code == 200, repeat.text
    body = repeat.json()
    assert body["created"] is False
    assert body["opening_balance"] is None
    assert body["opening_date"] is None
    assert "250.13" not in repeat.text
    assert "2024-01-17" not in repeat.text


def _processing_row(db: Engine, account_id: int, client_id: str, amount: str) -> int:
    with db.begin() as conn:
        return int(
            conn.execute(
                text(
                    """
                    INSERT INTO ledger_entries (
                        account_id, amount, occurred_on, posted_on, payee,
                        status, source, import_key, client_id, pending_transaction_id,
                        processing_flag
                    )
                    VALUES (
                        :account_id, :amount, '2026-09-05', NULL, 'FAKE PENDING',
                        'planned', 'import', 'seed-feed', :client_id, :client_id, true
                    )
                    RETURNING id
                    """
                ),
                {"account_id": account_id, "amount": amount, "client_id": client_id},
            ).scalar_one()
        )


def _amount(db: Engine, entry_id: int) -> str:
    with db.connect() as conn:
        return str(
            conn.execute(
                text("SELECT amount FROM ledger_entries WHERE id = :id"),
                {"id": entry_id},
            ).scalar_one()
        )


def test_personal_feed_removed_does_not_delete_a_processing_row(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.delenv("NMR_CUSTOMER_TENANT", raising=False)
    admin = _admin_headers(client)
    created = client.post("/api/accounts/client", headers=admin, json=OPENING)
    assert created.status_code == 200, created.text
    account_id = created.json()["id"]
    entry_id = _processing_row(db, account_id, "fake-gone-1", "-8.00")
    before = _ledger_count(db, account_id)
    refused = client.post(
        "/api/accounts/bank-feed",
        headers=_automation_headers(client),
        json={
            "account_id": account_id,
            "format": "plaid_json",
            "content": json.dumps(
                {
                    "transactions": [
                        {
                            "transaction_id": "new-1",
                            "amount": "1.00",
                            "date": "2026-09-07",
                            "name": "NEW",
                            "pending": False,
                        }
                    ],
                    "removed": [{"transaction_id": "fake-gone-1"}],
                }
            ),
        },
    )
    assert refused.status_code == 403
    assert refused.json() == OWNER_WRITE_REFUSAL
    assert _ledger_count(db, account_id) == before
    assert _amount(db, entry_id) == "-8.00"


def test_personal_feed_pending_id_does_not_rewrite_a_processing_amount(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.delenv("NMR_CUSTOMER_TENANT", raising=False)
    admin = _admin_headers(client)
    created = client.post("/api/accounts/client", headers=admin, json=OPENING)
    assert created.status_code == 200, created.text
    account_id = created.json()["id"]
    entry_id = _processing_row(db, account_id, "pend-1", "-8.00")
    refused = client.post(
        "/api/accounts/bank-feed",
        headers=_automation_headers(client),
        json={
            "account_id": account_id,
            "format": "plaid_json",
            "content": json.dumps(
                {
                    "transactions": [
                        {
                            "transaction_id": "posted-1",
                            "amount": "25.50",
                            "date": "2026-09-06",
                            "name": "FAKE POSTED",
                            "pending": False,
                            "pending_transaction_id": "pend-1",
                        }
                    ]
                }
            ),
        },
    )
    assert refused.status_code == 403
    assert refused.json() == OWNER_WRITE_REFUSAL
    assert _amount(db, entry_id) == "-8.00"
    assert _ledger_count(db, account_id) == 1


def test_personal_feed_does_not_fulfill_planned_or_pending_rows(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.delenv("NMR_CUSTOMER_TENANT", raising=False)
    admin = _admin_headers(client)
    created = client.post("/api/accounts/client", headers=admin, json=OPENING)
    assert created.status_code == 200, created.text
    account_id = created.json()["id"]
    planned = client.post(
        "/api/ledger",
        headers=admin,
        json={
            "account_id": account_id,
            "amount": "-25.50",
            "occurred_on": "2026-09-05",
            "payee": "Fake Supplies",
            "status": "planned",
        },
    )
    assert planned.status_code == 200, planned.text
    planned_id = planned.json()["entry"]["id"]
    pending_id = _processing_row(db, account_id, "pending-supplies", "-25.50")
    with db.begin() as conn:
        conn.execute(
            text(
                """
                UPDATE ledger_entries
                SET payee = 'Fake Supplies', occurred_on = '2026-09-04', amount = -25.50
                WHERE id = :id
                """
            ),
            {"id": pending_id},
        )
    imported = client.post(
        "/api/accounts/bank-feed",
        headers=_automation_headers(client),
        json={
            "account_id": account_id,
            "format": "csv",
            "content": "date,payee,amount\n2026-09-05,Fake Supplies,-25.50\n",
        },
    )
    assert imported.status_code == 200, imported.text
    with db.connect() as conn:
        rows = conn.execute(
            text("SELECT id, status FROM ledger_entries WHERE account_id = :account_id"),
            {"account_id": account_id},
        ).mappings().all()
    by_id = {int(row["id"]): row["status"] for row in rows}
    assert by_id[planned_id] == "planned"
    assert by_id[pending_id] == "planned"
    assert _ledger_count(db, account_id) == 3
