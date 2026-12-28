"""NMR-576: one editor may write the accounts named for that user row.

Fake ids only. NMR_LEDGER_WRITE_CARVEOUT is username#user_id=account_id.
Both the name and users.id must match. A credential id is not a key.
"""

from __future__ import annotations

import os
from datetime import timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import bindparam, text
from sqlalchemy.engine import Engine

from app.auth.agent_credentials import revoke_agent_credential
from app.auth.jwt import create_access_token, token_credential_id
from app.auth.owner_write import OWNER_WRITE_REFUSAL
from app.domain.balance import business_today
from app.domain.ledger_write_carveout import configured_pairs, pair_allowed, parse_carveout
from app.migrations.business_account_flag import UPGRADE_STATEMENTS
from app.utils.account_access import household_account_ids

PASSWORD = "EditorPassword123!"
_SECRET = "test-secret-key-for-testing-only-minimum-32-chars"
_DATABASE = "postgresql://postgres:test-only-password@localhost:5432/nmr_v2_test"

# Bodies Louis's jobs send. account_id and next_date are filled with the
# fake rows the test creates.
PLANNED_POST = {
    "amount": "-42.18",
    "occurred_on": "2026-11-20",
    "payee": "Pending card",
    "status": "planned",
    "source": "manual",
    "processing": False,
}
PROCESSING_PATCH = {"processing": True}
SCHEDULED_EDIT = {
    "payee": "Gym",
    "amount": "-48.00",
    "cadence": "monthly",
    "category": "Health",
}
TEMPLATE_RESTORE = {"active": True}
PLAID_BOOKING = {
    "format": "plaid_json",
    "import_key": "fake-plaid-booking",
    "content": (
        '{"transactions": [{"transaction_id": "fake-out-1", "amount": "12.50", '
        '"date": "2026-11-20", "authorized_date": "2026-11-20", "name": "FAKE CAFE", '
        '"merchant_name": "Fake Cafe", "pending": true}]}'
    ),
}
BATCH_POST = {
    "import_key": "fake-plaid-batch",
    "default_status": "planned",
    "entries": [
        {
            "client_id": "fake-batch-1",
            "payee": "FAKE MARKET",
            "amount": "-8.40",
            "occurred_on": "2026-11-21",
            "processing": True,
        }
    ],
}


def _settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SECRET_KEY", _SECRET)
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("DATABASE_URL", _DATABASE)
    monkeypatch.setenv("TEST_DATABASE_URL", _DATABASE)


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


def _grant(db: Engine, username: str, account_ids: list[int]) -> None:
    with db.begin() as conn:
        user_id = conn.execute(
            text("SELECT id FROM users WHERE username = :username"),
            {"username": username},
        ).scalar_one()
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


def _accounts(db: Engine) -> tuple[int, int]:
    with db.begin() as conn:
        personal = conn.execute(
            text(
                """
                INSERT INTO accounts (name, type, active)
                VALUES ('Personal Checking', 'checking', true)
                RETURNING id
                """
            )
        ).scalar_one()
        business = conn.execute(
            text(
                """
                INSERT INTO accounts (name, type, active)
                VALUES ('Business Checking', 'checking', true)
                RETURNING id
                """
            )
        ).scalar_one()
    return int(personal), int(business)


def _agent(client: TestClient, username: str) -> tuple[dict[str, str], str, int]:
    password = _user_headers(client, username)
    user_id = client.get("/api/auth/me", headers=password).json()["id"]
    issued = client.post(
        f"/api/admin/users/{user_id}/agent-credential",
        headers=_admin_headers(client),
    )
    assert issued.status_code == 200, issued.text
    authed = client.post("/api/agent/auth", json={"agent_secret": issued.json()["agent_secret"]})
    assert authed.status_code == 200, authed.text
    body = authed.json()
    return {"Authorization": f"Bearer {body['access_token']}"}, str(body["credential_id"]), int(user_id)


def _user_headers(client: TestClient, username: str) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": username, "password": PASSWORD},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _carve(monkeypatch: pytest.MonkeyPatch, identity: tuple[str, int], *account_ids: int) -> str:
    username, user_id = identity
    raw = ",".join(f"{username}#{user_id}={account_id}" for account_id in account_ids)
    monkeypatch.setenv("NMR_LEDGER_WRITE_CARVEOUT", raw)
    return raw


def _denied(response) -> None:
    assert response.status_code == 403, response.text
    assert response.json() == OWNER_WRITE_REFUSAL


def _invalid_token(response) -> None:
    """NMR-575 refusal. A dead credential is not a carve-out 403."""
    assert response.status_code == 401, response.text
    assert response.json() == {"detail": "Invalid token"}
    assert b"revok" not in response.content.lower()


def _ledger(db: Engine) -> list[tuple]:
    with db.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT id, account_id, payee, status, processing_flag, amount
                FROM ledger_entries
                ORDER BY id
                """
            )
        ).all()
    return [tuple(row) for row in rows]


def _debt_balance(db: Engine, debt_id: int) -> str:
    with db.connect() as conn:
        value = conn.execute(
            text("SELECT current_balance FROM debts WHERE id = :id"),
            {"id": debt_id},
        ).scalar_one()
    return f"{value:.2f}"


def _editor_on(
    client: TestClient, db: Engine, username: str = "books"
) -> tuple[int, int, dict[str, str], dict[str, str], tuple[str, int]]:
    personal, business = _accounts(db)
    owner = _user(client, "house", "owner", [personal, business])
    _user(client, username, "editor", [personal, business])
    _grant(db, "house", [personal, business])
    _grant(db, username, [personal, business])
    agent, _credential_id, user_id = _agent(client, username)
    return personal, business, owner, agent, (username, user_id)


def test_parse_grants_exact_pairs_and_fails_closed() -> None:
    assert parse_carveout(None) == ()
    assert parse_carveout("") == ()
    assert parse_carveout("   ") == ()
    assert parse_carveout("*") == ()
    assert parse_carveout("15=*") == ()
    assert parse_carveout("*=11") == ()
    assert parse_carveout("15=11,*") == ()
    assert parse_carveout("15=11,nope") == ()
    assert parse_carveout("15=11,") == ()
    assert parse_carveout(" 15=11") == ()
    assert parse_carveout("15=11 ") == ()
    assert parse_carveout("15 =11") == ()
    assert parse_carveout("15=011") == ()
    assert parse_carveout("15=11.0") == ()
    assert parse_carveout("louis=11") == ()
    assert parse_carveout("louis#=11") == ()
    assert parse_carveout("#15=11") == ()
    assert parse_carveout("louis#15") == ()
    assert parse_carveout("louis#15=") == ()
    assert parse_carveout("louis#015=11") == ()
    assert parse_carveout("louis#15=011") == ()
    assert parse_carveout("louis#15=11,louis#15") == ()
    assert parse_carveout("louis#15=11,louis#15=12") == (("louis", 15, 11), ("louis", 15, 12))
    pairs = parse_carveout("louis#15=11")
    assert pair_allowed("louis", 15, 11, pairs) is True
    assert pair_allowed("Louis", 15, 11, pairs) is False
    assert pair_allowed("lou", 15, 11, pairs) is False
    assert pair_allowed("louis", 16, 11, pairs) is False
    assert pair_allowed("louis", 15, 12, pairs) is False
    assert pair_allowed("louis", "15", 11, pairs) is False
    assert pair_allowed("louis", True, 11, pairs) is False
    other = parse_carveout("AbC#7=11,AbC#8=11")
    assert pair_allowed("AbC", 7, 11, other) is True
    assert pair_allowed("abc", 7, 11, other) is False
    assert pair_allowed("Ab", 7, 11, other) is False
    assert pair_allowed("AbCextra", 7, 11, other) is False
    assert pair_allowed(" AbC", 7, 11, other) is False
    assert pair_allowed("AbC ", 7, 11, other) is False
    assert pair_allowed("AbC", 8, 11, other) is True
    assert pair_allowed("15", 15, 11, parse_carveout("15#15=11,150#15=11")) is True
    assert pair_allowed("150", 15, 11, parse_carveout("15#15=11,150#15=11")) is True
    assert pair_allowed("15", 15, 11, parse_carveout("150#15=11")) is False


def test_configured_pairs_come_from_settings_only(monkeypatch: pytest.MonkeyPatch) -> None:
    _settings(monkeypatch)
    monkeypatch.delenv("NMR_LEDGER_WRITE_CARVEOUT", raising=False)
    assert configured_pairs() == ()
    monkeypatch.setenv("NMR_LEDGER_WRITE_CARVEOUT", "")
    assert configured_pairs() == ()
    monkeypatch.setenv("NMR_LEDGER_WRITE_CARVEOUT", "louis#15=11,louis#15=12")
    assert configured_pairs() == (("louis", 15, 11), ("louis", 15, 12))
    monkeypatch.setenv("NMR_LEDGER_WRITE_CARVEOUT", "louis=11")
    assert configured_pairs() == ()
    monkeypatch.setenv("NMR_LEDGER_WRITE_CARVEOUT", "*")
    assert configured_pairs() == ()
    monkeypatch.setenv("NMR_LEDGER_WRITE_CARVEOUT", "15=11,nope")
    assert configured_pairs() == ()


def test_carved_editor_replays_louis_call_shapes(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    personal, business, owner, agent, credential_id = _editor_on(client, db)
    _carve(monkeypatch, credential_id, personal, business)
    next_date = (business_today() + timedelta(days=4)).isoformat()

    planned = client.post(
        "/api/ledger",
        headers=agent,
        json={"account_id": personal, **PLANNED_POST},
    )
    assert planned.status_code == 200, planned.text
    entry = planned.json()["entry"]
    assert entry["status"] == "planned"
    assert entry["processing"] is False
    assert entry["payee"] == "Pending card"
    assert entry["account_id"] == personal

    processing = client.patch(
        f"/api/ledger/{entry['id']}",
        headers=agent,
        json=PROCESSING_PATCH,
    )
    assert processing.status_code == 200, processing.text
    assert processing.json()["entry"]["processing"] is True
    assert processing.json()["entry"]["status"] == "planned"

    created = client.post(
        "/api/scheduled",
        headers=owner,
        json={
            "account_id": personal,
            "payee": "Gym draft",
            "amount": "-45.00",
            "cadence": "monthly",
            "next_date": next_date,
            "category": "Health",
        },
    )
    assert created.status_code == 200, created.text
    scheduled_id = created.json()["id"]
    edited = client.patch(
        f"/api/scheduled/{scheduled_id}",
        headers=agent,
        json={**SCHEDULED_EDIT, "next_date": next_date},
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["payee"] == "Gym"
    assert edited.json()["amount"] == "-48.00"
    assert edited.json()["category"] == "Health"
    assert edited.json()["active"] is True

    paused = client.patch(
        f"/api/scheduled/{scheduled_id}",
        headers=owner,
        json={"active": False},
    )
    assert paused.status_code == 200, paused.text
    assert paused.json()["occurrences"] == []
    restored = client.patch(
        f"/api/scheduled/{scheduled_id}",
        headers=agent,
        json=TEMPLATE_RESTORE,
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["active"] is True
    assert restored.json()["occurrences"]

    booked = client.post(
        "/api/accounts/bank-feed",
        headers=agent,
        json={"account_id": personal, **PLAID_BOOKING},
    )
    assert booked.status_code == 200, booked.text
    assert booked.json()["created"] == 1

    batched = client.post(
        "/api/ledger/batch",
        headers=agent,
        json={"account_id": personal, **BATCH_POST},
    )
    assert batched.status_code == 200, batched.text
    assert len(batched.json()["created"]) == 1


def test_owner_session_and_owner_agent_ignore_the_carveout(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    personal, business, owner, _editor, credential_id = _editor_on(client, db)
    owner_agent, _owner_cid, _owner_id = _agent(client, "house")
    monkeypatch.setenv("NMR_LEDGER_WRITE_CARVEOUT", "not-a-pair")
    for headers in (owner, owner_agent):
        created = client.post(
            "/api/ledger",
            headers=headers,
            json={"account_id": personal, **PLANNED_POST, "payee": "Owner row"},
        )
        assert created.status_code == 200, created.text
        patched = client.patch(
            f"/api/ledger/{created.json()['entry']['id']}",
            headers=headers,
            json={"payee": "Owner edited", "account_id": business},
        )
        assert patched.status_code == 200, patched.text
    _carve(monkeypatch, credential_id, personal)
    again = client.post(
        "/api/ledger",
        headers=owner,
        json={"account_id": business, **PLANNED_POST, "payee": "Owner other account"},
    )
    assert again.status_code == 200, again.text


def test_unlisted_account_is_the_uniform_denial(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    personal, business, _owner, agent, credential_id = _editor_on(client, db)
    _carve(monkeypatch, credential_id, personal)
    before = _ledger(db)
    posted = client.post(
        "/api/ledger",
        headers=agent,
        json={"account_id": business, **PLANNED_POST},
    )
    _denied(posted)
    assert _ledger(db) == before
    queried = client.post(
        "/api/ledger",
        headers=agent,
        params={"account_id": business},
        json={"account_id": personal, **PLANNED_POST},
    )
    _denied(queried)
    assert _ledger(db) == before


def test_patch_cannot_reassign_to_another_account(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    personal, business, owner, agent, credential_id = _editor_on(client, db)
    _carve(monkeypatch, credential_id, personal, business)
    created = client.post(
        "/api/ledger",
        headers=owner,
        json={"account_id": personal, **PLANNED_POST},
    )
    assert created.status_code == 200, created.text
    entry_id = created.json()["entry"]["id"]
    before = _ledger(db)
    moved = client.patch(
        f"/api/ledger/{entry_id}",
        headers=agent,
        json={"account_id": business, "payee": "Moved"},
    )
    _denied(moved)
    assert _ledger(db) == before


def test_patch_cannot_move_an_unlisted_row_onto_a_listed_account(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    personal, business, owner, agent, credential_id = _editor_on(client, db)
    _carve(monkeypatch, credential_id, personal)
    created = client.post(
        "/api/ledger",
        headers=owner,
        json={"account_id": business, **PLANNED_POST, "payee": "Vendor"},
    )
    assert created.status_code == 200, created.text
    entry_id = created.json()["entry"]["id"]
    before = _ledger(db)
    moved = client.patch(
        f"/api/ledger/{entry_id}",
        headers=agent,
        json={"account_id": personal, "payee": "Moved"},
    )
    _denied(moved)
    assert _ledger(db) == before
    missing = client.patch("/api/ledger/999999999", headers=agent, json={"payee": "Moved"})
    _denied(missing)
    assert missing.content == moved.content


def test_transfer_counterpart_must_be_listed(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    personal, business, owner, agent, credential_id = _editor_on(client, db)
    _carve(monkeypatch, credential_id, personal)
    before = _ledger(db)
    posted = client.post(
        "/api/ledger",
        headers=agent,
        json={"account_id": personal, **PLANNED_POST, "transfer_account_id": business},
    )
    _denied(posted)
    assert _ledger(db) == before
    created = client.post(
        "/api/ledger",
        headers=owner,
        json={
            "account_id": personal,
            "amount": "-12.00",
            "occurred_on": "2026-11-20",
            "payee": "Transfer",
            "transfer_account_id": business,
        },
    )
    assert created.status_code == 200, created.text
    entry_id = created.json()["entry"]["id"]
    before = _ledger(db)
    patched = client.patch(
        f"/api/ledger/{entry_id}",
        headers=agent,
        json={"status": "cleared"},
    )
    _denied(patched)
    assert _ledger(db) == before


def test_split_leg_on_an_unlisted_account_is_denied(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    personal, business, _owner, agent, credential_id = _editor_on(client, db)
    _carve(monkeypatch, credential_id, personal)
    before = _ledger(db)
    posted = client.post(
        "/api/ledger",
        headers=agent,
        json={
            "account_id": personal,
            "amount": "-10.00",
            "occurred_on": "2026-11-20",
            "payee": "Split",
            "status": "planned",
            "splits": [
                {"category": "Food", "amount": "4.00", "account_id": personal},
                {"category": "Fun", "amount": "6.00", "account_id": business},
            ],
        },
    )
    _denied(posted)
    assert _ledger(db) == before


def test_debt_funded_from_an_unlisted_account_cannot_move(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    personal, business, owner, agent, credential_id = _editor_on(client, db)
    _carve(monkeypatch, credential_id, personal)
    created = client.post(
        "/api/debts",
        headers=owner,
        json={
            "name": "Chase Sapphire",
            "type": "credit_card",
            "current_balance": "4200.00",
            "apr": "22.90",
            "minimum_payment": "95.00",
            "due_day": 18,
            "funding_account_id": business,
        },
    )
    assert created.status_code == 200, created.text
    debt_id = created.json()["id"]
    with db.begin() as conn:
        editor_id = conn.execute(text("SELECT id FROM users WHERE username = 'books'")).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO user_debts (user_id, debt_id)
                VALUES (:user_id, :debt_id)
                ON CONFLICT DO NOTHING
                """
            ),
            {"user_id": editor_id, "debt_id": debt_id},
        )
    entry = client.post(
        "/api/ledger",
        headers=owner,
        json={
            "account_id": personal,
            "amount": "-250.00",
            "occurred_on": "2026-11-20",
            "payee": "Chase payment",
            "status": "cleared",
            "splits": [{"category": "Debt", "amount": "250.00"}],
        },
    )
    assert entry.status_code == 200, entry.text
    before = _ledger(db)
    assert _debt_balance(db, debt_id) == "4200.00"
    posted = client.post(
        "/api/ledger",
        headers=agent,
        json={
            "account_id": personal,
            "amount": "-250.00",
            "occurred_on": "2026-11-21",
            "payee": "Chase payment",
            "status": "cleared",
            "debt_id": debt_id,
            "splits": [{"category": "Debt", "amount": "250.00"}],
        },
    )
    patched = client.patch(
        f"/api/ledger/{entry.json()['entry']['id']}",
        headers=agent,
        json={"debt_id": debt_id},
    )
    direct = client.patch(
        f"/api/debts/{debt_id}",
        headers=agent,
        json={"current_balance": "0.00"},
    )
    _denied(posted)
    _denied(patched)
    _denied(direct)
    assert posted.content == patched.content == direct.content
    assert _ledger(db) == before
    assert _debt_balance(db, debt_id) == "4200.00"


def test_listed_funding_account_can_record_the_payment(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    personal, _business, owner, agent, credential_id = _editor_on(client, db)
    _carve(monkeypatch, credential_id, personal)
    created = client.post(
        "/api/debts",
        headers=owner,
        json={
            "name": "Local card",
            "type": "credit_card",
            "current_balance": "100.00",
            "apr": "10.00",
            "minimum_payment": "10.00",
            "due_day": 4,
            "funding_account_id": personal,
        },
    )
    assert created.status_code == 200, created.text
    debt_id = created.json()["id"]
    with db.begin() as conn:
        editor_id = conn.execute(text("SELECT id FROM users WHERE username = 'books'")).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO user_debts (user_id, debt_id)
                VALUES (:user_id, :debt_id)
                ON CONFLICT DO NOTHING
                """
            ),
            {"user_id": editor_id, "debt_id": debt_id},
        )
    posted = client.post(
        "/api/ledger",
        headers=agent,
        json={
            "account_id": personal,
            "amount": "-25.00",
            "occurred_on": "2026-11-21",
            "payee": "Card payment",
            "status": "cleared",
            "debt_id": debt_id,
            "splits": [{"category": "Debt", "amount": "25.00"}],
        },
    )
    assert posted.status_code == 200, posted.text
    assert _debt_balance(db, debt_id) == "75.00"


def test_other_editor_and_a_copied_cid_are_denied(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    personal, _business, _owner, louis, louis_cid = _editor_on(client, db, username="louis")
    _user(client, "other", "editor", [personal])
    _grant(db, "other", [personal])
    other, other_cid, other_id = _agent(client, "other")
    _carve(monkeypatch, louis_cid, personal)
    before = _ledger(db)
    refused = client.post(
        "/api/ledger",
        headers=other,
        json={"account_id": personal, **PLANNED_POST},
    )
    _denied(refused)
    real_cid = token_credential_id(louis["Authorization"].split(" ", 1)[1])
    assert isinstance(real_cid, str) and real_cid.isdecimal()
    forged = create_access_token(other_id, agent=True, credential_id=real_cid)
    copied = client.post(
        "/api/ledger",
        headers={"Authorization": f"Bearer {forged}"},
        json={"account_id": personal, **PLANNED_POST},
    )
    _invalid_token(copied)
    assert _ledger(db) == before
    assert other_cid != real_cid
    allowed = client.post(
        "/api/ledger",
        headers=louis,
        json={"account_id": personal, **PLANNED_POST},
    )
    assert allowed.status_code == 200, allowed.text


def test_claim_is_not_the_carveout_key(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    personal, _business, _owner, agent, credential_id = _editor_on(client, db)
    user_id = client.get("/api/auth/me", headers=agent).json()["id"]
    monkeypatch.setenv("NMR_LEDGER_WRITE_CARVEOUT", f"999999={personal}")
    forged = create_access_token(user_id, agent=True, credential_id="999999")
    before = _ledger(db)
    refused = client.post(
        "/api/ledger",
        headers={"Authorization": f"Bearer {forged}"},
        json={"account_id": personal, **PLANNED_POST},
    )
    _invalid_token(refused)
    assert _ledger(db) == before
    _carve(monkeypatch, credential_id, personal)
    allowed = client.post(
        "/api/ledger",
        headers=agent,
        json={"account_id": personal, **PLANNED_POST},
    )
    assert allowed.status_code == 200, allowed.text


def test_revoked_carved_credential_is_refused(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A carved credential that is later revoked is the NMR-575 invalid token."""
    personal, _business, _owner, agent, credential_id = _editor_on(client, db)
    user_id = client.get("/api/auth/me", headers=agent).json()["id"]
    _carve(monkeypatch, credential_id, personal)
    wrote = client.post(
        "/api/ledger",
        headers=agent,
        json={"account_id": personal, **PLANNED_POST, "payee": "Before revoke"},
    )
    assert wrote.status_code == 200, wrote.text
    with db.begin() as conn:
        assert revoke_agent_credential(conn, user_id) is True
    before = _ledger(db)
    refused = client.post(
        "/api/ledger",
        headers=agent,
        json={"account_id": personal, **PLANNED_POST},
    )
    missing = create_access_token(user_id, agent=True, credential_id="999999999")
    unknown = client.post(
        "/api/ledger",
        headers={"Authorization": f"Bearer {missing}"},
        json={"account_id": personal, **PLANNED_POST},
    )
    _invalid_token(refused)
    assert refused.content == unknown.content
    assert _ledger(db) == before


def test_empty_unset_and_malformed_config_grant_nothing(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    personal, _business, _owner, agent, identity = _editor_on(client, db)
    name, user_id = identity
    body = {"account_id": personal, **PLANNED_POST}
    before = _ledger(db)
    monkeypatch.delenv("NMR_LEDGER_WRITE_CARVEOUT", raising=False)
    unset = client.post("/api/ledger", headers=agent, json=body)
    monkeypatch.setenv("NMR_LEDGER_WRITE_CARVEOUT", "")
    empty = client.post("/api/ledger", headers=agent, json=body)
    monkeypatch.setenv("NMR_LEDGER_WRITE_CARVEOUT", "   ")
    blank = client.post("/api/ledger", headers=agent, json=body)
    monkeypatch.setenv("NMR_LEDGER_WRITE_CARVEOUT", "*")
    wildcard = client.post("/api/ledger", headers=agent, json=body)
    monkeypatch.setenv("NMR_LEDGER_WRITE_CARVEOUT", f"{name}#{user_id}={personal},nope")
    malformed = client.post("/api/ledger", headers=agent, json=body)
    monkeypatch.setenv("NMR_LEDGER_WRITE_CARVEOUT", f" {name}#{user_id}={personal}")
    spaced = client.post("/api/ledger", headers=agent, json=body)
    monkeypatch.setenv("NMR_LEDGER_WRITE_CARVEOUT", f"{name}#{user_id}=0{personal}")
    padded = client.post("/api/ledger", headers=agent, json=body)
    monkeypatch.setenv("NMR_LEDGER_WRITE_CARVEOUT", f"{name}={personal}")
    partial = client.post("/api/ledger", headers=agent, json=body)
    for response in (unset, empty, blank, wildcard, malformed, spaced, padded, partial):
        _denied(response)
    assert unset.content == malformed.content == wildcard.content
    assert _ledger(db) == before


def test_request_cannot_set_or_widen_the_carveout(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    personal, _business, _owner, agent, identity = _editor_on(client, db)
    name, user_id = identity
    monkeypatch.delenv("NMR_LEDGER_WRITE_CARVEOUT", raising=False)
    before = _ledger(db)
    grant = f"{name}#{user_id}={personal}"
    refused = client.post(
        "/api/ledger",
        headers={**agent, "NMR_LEDGER_WRITE_CARVEOUT": grant},
        json={
            "account_id": personal,
            **PLANNED_POST,
            "NMR_LEDGER_WRITE_CARVEOUT": grant,
        },
    )
    _denied(refused)
    assert _ledger(db) == before
    assert os.environ.get("NMR_LEDGER_WRITE_CARVEOUT") in (None, "")


def test_carved_but_unlinked_account_is_denied(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    personal, business = _accounts(db)
    _user(client, "house", "owner", [personal, business])
    _user(client, "books", "editor", [personal])
    _grant(db, "house", [personal, business])
    _grant(db, "books", [personal])
    agent, credential_id, _user_id = _agent(client, "books")
    monkeypatch.setenv("NMR_LEDGER_WRITE_CARVEOUT", f"{credential_id}={personal}")
    before = _ledger(db)
    by_old_id = client.post(
        "/api/ledger",
        headers=agent,
        json={"account_id": personal, **PLANNED_POST},
    )
    _denied(by_old_id)
    assert _ledger(db) == before
    _carve(monkeypatch, ("books", _user_id), personal, business)
    refused = client.post(
        "/api/ledger",
        headers=agent,
        json={"account_id": business, **PLANNED_POST},
    )
    _denied(refused)
    assert _ledger(db) == before


def test_batch_import_and_template_on_an_unlisted_account_are_denied(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    personal, business, owner, agent, credential_id = _editor_on(client, db)
    _carve(monkeypatch, credential_id, personal)
    seeded = client.post(
        "/api/ledger/batch",
        headers=owner,
        json={"account_id": personal, **BATCH_POST, "import_key": "fake-kept"},
    )
    assert seeded.status_code == 200, seeded.text
    with db.begin() as conn:
        other = conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source
                )
                VALUES (:account_id, 12.50, '2026-11-20', 'FAKE CAFE', 'planned', 'manual')
                RETURNING id
                """
            ),
            {"account_id": business},
        ).scalar_one()
        conn.execute(
            text("UPDATE ledger_entries SET linked_entry_id = :other WHERE client_id = 'fake-batch-1'"),
            {"other": other},
        )
    before = _ledger(db)
    batch = client.post(
        "/api/ledger/batch",
        headers=agent,
        json={
            "account_id": personal,
            "import_key": "fake-kept",
            "removed_pending_ids": ["fake-batch-1"],
            "entries": [],
        },
    )
    removed = client.post(
        "/api/ledger/import-batch/remove",
        headers=agent,
        json={"account_id": business, "import_key": "fake-kept"},
    )
    feed = client.post(
        "/api/accounts/bank-feed",
        headers=agent,
        json={"account_id": business, **PLAID_BOOKING},
    )
    template = client.post(
        "/api/scheduled",
        headers=agent,
        json={
            "account_id": business,
            "payee": "Gym",
            "amount": "-48.00",
            "cadence": "monthly",
            "next_date": (business_today() + timedelta(days=4)).isoformat(),
        },
    )
    _denied(batch)
    _denied(removed)
    _denied(feed)
    _denied(template)
    assert batch.content == removed.content == feed.content
    assert _ledger(db) == before


def test_import_remove_refuses_an_unlisted_counterpart(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    personal, business, owner, agent, credential_id = _editor_on(client, db)
    _carve(monkeypatch, credential_id, personal)
    seeded = client.post(
        "/api/ledger/batch",
        headers=owner,
        json={"account_id": personal, **BATCH_POST, "import_key": "fake-kept"},
    )
    assert seeded.status_code == 200, seeded.text
    with db.begin() as conn:
        other = conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source
                )
                VALUES (:account_id, 12.50, '2026-11-20', 'FAKE CAFE', 'planned', 'manual')
                RETURNING id
                """
            ),
            {"account_id": business},
        ).scalar_one()
        conn.execute(
            text("UPDATE ledger_entries SET linked_entry_id = :other WHERE client_id = 'fake-batch-1'"),
            {"other": other},
        )
    before = _ledger(db)
    removed = client.post(
        "/api/ledger/import-batch/remove",
        headers=agent,
        json={"account_id": personal, "import_key": "fake-kept", "confirm": True},
    )
    _denied(removed)
    assert _ledger(db) == before


def test_categorize_and_schedule_delete_stay_denied_for_a_carved_editor(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    personal, _business, owner, agent, credential_id = _editor_on(client, db)
    _carve(monkeypatch, credential_id, personal)
    created = client.post(
        "/api/ledger",
        headers=owner,
        json={"account_id": personal, **PLANNED_POST},
    )
    assert created.status_code == 200, created.text
    entry_id = created.json()["entry"]["id"]
    before = _ledger(db)
    preview = client.delete(f"/api/ledger/{entry_id}", headers=agent)
    assert preview.status_code == 200, preview.text
    assert preview.json()["dry_run"] is True
    assert preview.json()["confirm_required"] is True
    categorized = client.post(
        "/api/ledger/categorize",
        headers=agent,
        json={"rows": [{"id": entry_id, "category": "Food"}]},
    )
    stopped = client.delete(f"/api/scheduled/1/future", headers=agent, params={"confirm": "true"})
    _denied(categorized)
    _denied(stopped)
    assert _ledger(db) == before


def test_template_restore_on_an_unlisted_account_is_denied(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    personal, business, owner, agent, credential_id = _editor_on(client, db)
    _carve(monkeypatch, credential_id, personal)
    next_date = (business_today() + timedelta(days=4)).isoformat()
    created = client.post(
        "/api/scheduled",
        headers=owner,
        json={
            "account_id": business,
            "payee": "Gym",
            "amount": "-48.00",
            "cadence": "monthly",
            "next_date": next_date,
        },
    )
    assert created.status_code == 200, created.text
    scheduled_id = created.json()["id"]
    paused = client.patch(
        f"/api/scheduled/{scheduled_id}",
        headers=owner,
        json={"active": False},
    )
    assert paused.status_code == 200, paused.text
    before = _ledger(db)
    restored = client.patch(
        f"/api/scheduled/{scheduled_id}",
        headers=agent,
        json=TEMPLATE_RESTORE,
    )
    missing = client.patch("/api/scheduled/999999999", headers=agent, json=TEMPLATE_RESTORE)
    _denied(restored)
    _denied(missing)
    assert restored.content == missing.content
    assert _ledger(db) == before
    listed = client.get("/api/scheduled", headers=owner, params={"account_id": business})
    assert listed.json()["scheduled"][0]["active"] is False


def _reissue(client: TestClient, user_id: int) -> dict[str, str]:
    issued = client.post(
        f"/api/admin/users/{user_id}/agent-credential",
        headers=_admin_headers(client),
    )
    assert issued.status_code == 200, issued.text
    authed = client.post("/api/agent/auth", json={"agent_secret": issued.json()["agent_secret"]})
    assert authed.status_code == 200, authed.text
    return {"Authorization": f"Bearer {authed.json()['access_token']}"}


def test_reissued_credential_still_writes_and_the_old_one_is_refused(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    personal, _business, _owner, old, username = _editor_on(client, db, username="louis")
    user_id = client.get("/api/auth/me", headers=old).json()["id"]
    _carve(monkeypatch, username, personal)
    first = client.post(
        "/api/ledger",
        headers=old,
        json={"account_id": personal, **PLANNED_POST, "payee": "First secret"},
    )
    assert first.status_code == 200, first.text
    renewed = _reissue(client, user_id)
    before = _ledger(db)
    stale = client.post(
        "/api/ledger",
        headers=old,
        json={"account_id": personal, **PLANNED_POST, "payee": "Old secret"},
    )
    _invalid_token(stale)
    assert _ledger(db) == before
    wrote = client.post(
        "/api/ledger",
        headers=renewed,
        json={"account_id": personal, **PLANNED_POST, "payee": "New secret"},
    )
    assert wrote.status_code == 200, wrote.text


def test_deactivate_then_reactivate_keeps_the_user_and_drops_the_old_credential(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    personal, _business, _owner, old, username = _editor_on(client, db, username="louis")
    user_id = client.get("/api/auth/me", headers=old).json()["id"]
    _carve(monkeypatch, username, personal)
    first = client.post(
        "/api/ledger",
        headers=old,
        json={"account_id": personal, **PLANNED_POST, "payee": "While active"},
    )
    assert first.status_code == 200, first.text
    admin = _admin_headers(client)
    deactivated = client.patch(
        f"/api/admin/users/{user_id}",
        headers=admin,
        json={"is_active": False},
    )
    assert deactivated.status_code == 200, deactivated.text
    before = _ledger(db)
    while_inactive = client.post(
        "/api/ledger",
        headers=old,
        json={"account_id": personal, **PLANNED_POST, "payee": "While inactive"},
    )
    assert while_inactive.status_code == 401, while_inactive.text
    assert _ledger(db) == before
    reactivated = client.patch(
        f"/api/admin/users/{user_id}",
        headers=admin,
        json={"is_active": True},
    )
    assert reactivated.status_code == 200, reactivated.text
    renewed = _reissue(client, user_id)
    before = _ledger(db)
    stale = client.post(
        "/api/ledger",
        headers=old,
        json={"account_id": personal, **PLANNED_POST, "payee": "Old after reactivation"},
    )
    _invalid_token(stale)
    assert _ledger(db) == before
    wrote = client.post(
        "/api/ledger",
        headers=renewed,
        json={"account_id": personal, **PLANNED_POST, "payee": "After reactivation"},
    )
    assert wrote.status_code == 200, wrote.text


def test_another_users_live_credential_is_refused(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    personal, _business, _owner, louis, username = _editor_on(client, db, username="louis")
    _user(client, "other", "editor", [personal])
    _grant(db, "other", [personal])
    other, _other_cid, _other_id = _agent(client, "other")
    _carve(monkeypatch, username, personal)
    before = _ledger(db)
    refused = client.post(
        "/api/ledger",
        headers=other,
        json={"account_id": personal, **PLANNED_POST},
    )
    _denied(refused)
    assert _ledger(db) == before
    wrote = client.post(
        "/api/ledger",
        headers=louis,
        json={"account_id": personal, **PLANNED_POST, "payee": "Louis only"},
    )
    assert wrote.status_code == 200, wrote.text


def _post_planned(client: TestClient, headers: dict[str, str], account_id: int, payee: str):
    return client.post(
        "/api/ledger",
        headers=headers,
        json={"account_id": account_id, **PLANNED_POST, "payee": payee},
    )


def test_renaming_the_carved_user_drops_the_grant(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    personal, _business, _owner, louis, identity = _editor_on(client, db, username="louis")
    name, user_id = identity
    _carve(monkeypatch, identity, personal)
    assert _post_planned(client, louis, personal, "Before rename").status_code == 200
    with db.begin() as conn:
        conn.execute(
            text("UPDATE users SET username = 'louis-renamed' WHERE id = :id"),
            {"id": user_id},
        )
    before = _ledger(db)
    renamed = _post_planned(client, louis, personal, "After rename")
    _denied(renamed)
    assert _ledger(db) == before
    with db.begin() as conn:
        conn.execute(
            text("UPDATE users SET username = :name WHERE id = :id"),
            {"name": name, "id": user_id},
        )
    restored = _post_planned(client, louis, personal, "Name restored")
    assert restored.status_code == 200, restored.text


def test_renaming_another_user_to_louis_does_not_inherit_the_grant(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    personal, _business, _owner, louis, identity = _editor_on(client, db, username="louis")
    name, user_id = identity
    _user(client, "other", "editor", [personal])
    _grant(db, "other", [personal])
    other, _cid, other_id = _agent(client, "other")
    _carve(monkeypatch, identity, personal)
    with db.begin() as conn:
        conn.execute(
            text("UPDATE users SET username = 'louis-retired' WHERE id = :id"),
            {"id": user_id},
        )
        conn.execute(
            text("UPDATE users SET username = :name WHERE id = :id"),
            {"name": name, "id": other_id},
        )
    before = _ledger(db)
    stolen = _post_planned(client, other, personal, "Stolen name")
    original = _post_planned(client, louis, personal, "Renamed original")
    _denied(stolen)
    _denied(original)
    assert stolen.content == original.content
    assert _ledger(db) == before


def test_recreated_louis_does_not_inherit_the_grant(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    personal, business, _owner, louis, identity = _editor_on(client, db, username="louis")
    _name, user_id = identity
    _carve(monkeypatch, identity, personal)
    assert _post_planned(client, louis, personal, "Original louis").status_code == 200
    with db.begin() as conn:
        conn.execute(text("ALTER TABLE audit_log DISABLE TRIGGER audit_log_append_only"))
        conn.execute(text("DELETE FROM audit_log WHERE user_id = :id"), {"id": user_id})
        conn.execute(text("DELETE FROM users WHERE id = :id"), {"id": user_id})
        conn.execute(text("ALTER TABLE audit_log ENABLE TRIGGER audit_log_append_only"))
    recreated = _user(client, "louis", "editor", [personal, business])
    _grant(db, "louis", [personal, business])
    new_agent, _cid, new_id = _agent(client, "louis")
    assert new_id != user_id
    assert client.get("/api/auth/me", headers=recreated).json()["id"] == new_id
    before = _ledger(db)
    refused = _post_planned(client, new_agent, personal, "Recreated louis")
    _denied(refused)
    assert _ledger(db) == before
    _carve(monkeypatch, ("louis", new_id), personal)
    wrote = _post_planned(client, new_agent, personal, "Config updated")
    assert wrote.status_code == 200, wrote.text


def _pair_state(db: Engine) -> list[tuple]:
    with db.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT id, account_id, amount, status, linked_entry_id, client_id
                FROM ledger_entries
                ORDER BY id
                """
            )
        ).all()
    return [tuple(row) for row in rows]


def _seed_import_transfer(
    client: TestClient, db: Engine, owner: dict[str, str], personal: int, business: int
) -> None:
    created = client.post(
        "/api/ledger",
        headers=owner,
        json={
            "account_id": personal,
            "amount": "-30.00",
            "occurred_on": "2026-11-20",
            "payee": "Transfer out",
            "status": "planned",
            "transfer_account_id": business,
        },
    )
    assert created.status_code == 200, created.text
    entry_id = created.json()["entry"]["id"]
    with db.begin() as conn:
        conn.execute(
            text(
                """
                UPDATE ledger_entries
                SET source = 'import',
                    import_key = 'fake-plaid',
                    client_id = 'pend-30',
                    pending_transaction_id = 'pend-30',
                    processing_flag = true,
                    status = 'planned',
                    posted_on = NULL
                WHERE id = :id
                """
            ),
            {"id": entry_id},
        )


def test_bank_feed_removed_does_not_delete_an_uncarved_counterpart(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    personal, business, owner, agent, identity = _editor_on(client, db)
    _carve(monkeypatch, identity, personal)
    _seed_import_transfer(client, db, owner, personal, business)
    before = _pair_state(db)
    assert len(before) == 2
    removed = client.post(
        "/api/accounts/bank-feed",
        headers=agent,
        json={
            "account_id": personal,
            "format": "plaid_json",
            "import_key": "fake-plaid",
            "content": '{"removed":[{"transaction_id":"pend-30"}]}',
        },
    )
    _denied(removed)
    assert _pair_state(db) == before


def test_pending_transaction_id_promotion_does_not_unbalance_the_pair(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    personal, business, owner, agent, identity = _editor_on(client, db)
    _carve(monkeypatch, identity, personal)
    _seed_import_transfer(client, db, owner, personal, business)
    before = _pair_state(db)
    promoted = client.post(
        "/api/ledger/batch",
        headers=agent,
        json={
            "account_id": personal,
            "import_key": "fake-plaid-settle",
            "default_status": "cleared",
            "entries": [
                {
                    "client_id": "settled-55",
                    "payee": "Transfer out",
                    "amount": "-55.00",
                    "occurred_on": "2026-11-20",
                    "posted_on": "2026-11-21",
                    "pending_transaction_id": "pend-30",
                }
            ],
        },
    )
    _denied(promoted)
    assert _pair_state(db) == before


def test_bank_feed_added_row_promotion_does_not_unbalance_the_pair(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    personal, business, owner, agent, identity = _editor_on(client, db)
    _carve(monkeypatch, identity, personal)
    _seed_import_transfer(client, db, owner, personal, business)
    before = _pair_state(db)
    promoted = client.post(
        "/api/accounts/bank-feed",
        headers=agent,
        json={
            "account_id": personal,
            "format": "plaid_json",
            "import_key": "fake-plaid",
            "content": (
                '{"added":[{"transaction_id":"settled-66","pending_transaction_id":"pend-30",'
                '"amount":"66.00","date":"2026-11-21","authorized_date":"2026-11-20",'
                '"name":"TRANSFER","pending":false}]}'
            ),
        },
    )
    _denied(promoted)
    assert _pair_state(db) == before


def test_import_key_client_id_promotion_does_not_unbalance_the_pair(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    personal, business, owner, agent, identity = _editor_on(client, db)
    _carve(monkeypatch, identity, personal)
    _seed_import_transfer(client, db, owner, personal, business)
    before = _pair_state(db)
    promoted = client.post(
        "/api/ledger/batch",
        headers=agent,
        json={
            "account_id": personal,
            "import_key": "fake-plaid",
            "default_status": "cleared",
            "entries": [
                {
                    "client_id": "pend-30",
                    "payee": "Transfer out",
                    "amount": "-77.00",
                    "occurred_on": "2026-11-20",
                    "posted_on": "2026-11-21",
                }
            ],
        },
    )
    _denied(promoted)
    assert _pair_state(db) == before


def _account_counts(db: Engine) -> dict[int, int]:
    with db.connect() as conn:
        rows = conn.execute(
            text("SELECT account_id, count(*) FROM ledger_entries GROUP BY account_id")
        ).all()
    return {int(account_id): int(count) for account_id, count in rows}


def test_schedule_prune_does_not_delete_an_uncarved_transfer_leg(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An inactive or archived transfer's planned leg on the uncarved account survives a carved schedule write."""
    personal, business, owner, agent, identity = _editor_on(client, db)
    _carve(monkeypatch, identity, personal)
    next_date = (business_today() + timedelta(days=4)).isoformat()
    gym = client.post(
        "/api/scheduled",
        headers=owner,
        json={
            "account_id": personal,
            "payee": "Gym",
            "amount": "-48.00",
            "cadence": "monthly",
            "next_date": next_date,
            "category": "Health",
        },
    )
    assert gym.status_code == 200, gym.text
    gym_id = gym.json()["id"]
    with db.begin() as conn:
        scheduled_id = conn.execute(
            text(
                """
                INSERT INTO scheduled (
                    account_id, payee, amount, cadence, day_of_month, next_date, active,
                    transfer_account_id, archived_at
                )
                VALUES (
                    :account_id, 'Inactive transfer', -30.00, 'monthly', :day, :next_date,
                    false, :transfer_account_id, now()
                )
                RETURNING id
                """
            ),
            {
                "account_id": personal,
                "day": int(next_date[8:10]),
                "next_date": next_date,
                "transfer_account_id": business,
            },
        ).scalar_one()
        source_id = conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source, scheduled_id
                )
                VALUES (
                    :account_id, -30.00, :occurred_on, 'Inactive transfer', 'planned',
                    'manual', :scheduled_id
                )
                RETURNING id
                """
            ),
            {"account_id": personal, "occurred_on": next_date, "scheduled_id": scheduled_id},
        ).scalar_one()
        dest_id = conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source
                )
                VALUES (:account_id, 30.00, :occurred_on, 'Transfer in', 'planned', 'manual')
                RETURNING id
                """
            ),
            {"account_id": business, "occurred_on": next_date},
        ).scalar_one()
        conn.execute(
            text("UPDATE ledger_entries SET linked_entry_id = :dest WHERE id = :source"),
            {"dest": dest_id, "source": source_id},
        )
        conn.execute(
            text("UPDATE ledger_entries SET linked_entry_id = :source WHERE id = :dest"),
            {"source": source_id, "dest": dest_id},
        )
    before_counts = _account_counts(db)
    before_rows = _pair_state(db)
    assert before_counts[personal] >= 1
    assert before_counts[business] >= 1
    patched = client.patch(
        f"/api/scheduled/{gym_id}",
        headers=agent,
        json={"payee": "Gym renamed"},
    )
    posted = client.post(
        "/api/scheduled",
        headers=agent,
        json={
            "account_id": personal,
            "payee": "Extra",
            "amount": "-12.00",
            "cadence": "monthly",
            "next_date": next_date,
        },
    )
    _denied(patched)
    _denied(posted)
    assert patched.content == posted.content
    assert _account_counts(db) == before_counts
    assert _pair_state(db) == before_rows


def _open_account(db: Engine, name: str) -> int:
    with db.begin() as conn:
        account_id = conn.execute(
            text(
                """
                INSERT INTO accounts (name, type, active)
                VALUES (:name, 'checking', true)
                RETURNING id
                """
            ),
            {"name": name},
        ).scalar_one()
    return int(account_id)


def _transfer_template(db: Engine, personal: int, dest: int, payee: str, next_date: str) -> int:
    with db.begin() as conn:
        scheduled_id = conn.execute(
            text(
                """
                INSERT INTO scheduled (
                    account_id, payee, amount, cadence, day_of_month, next_date, active,
                    transfer_account_id
                )
                VALUES (
                    :account_id, :payee, -7.00, 'monthly', :day, :next_date,
                    true, :transfer_account_id
                )
                RETURNING id
                """
            ),
            {
                "account_id": personal,
                "payee": payee,
                "day": int(next_date[8:10]),
                "next_date": next_date,
                "transfer_account_id": dest,
            },
        ).scalar_one()
    return int(scheduled_id)


def _template_marker(db: Engine, scheduled_id: int) -> tuple:
    with db.connect() as conn:
        row = conn.execute(
            text(
                """
                SELECT s.next_date::text,
                       s.bank_payee_alias,
                       (SELECT count(*) FROM ledger_entries WHERE scheduled_id = s.id)
                FROM scheduled s
                WHERE s.id = :id
                """
            ),
            {"id": scheduled_id},
        ).one()
    return (row[0], row[1], int(row[2]))


def _template_legs(db: Engine, scheduled_id: int) -> list[tuple]:
    with db.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT e.account_id, e.amount, c.account_id, c.amount
                FROM ledger_entries e
                LEFT JOIN ledger_entries c ON c.id = e.linked_entry_id
                WHERE e.scheduled_id = :id
                ORDER BY e.id
                """
            ),
            {"id": scheduled_id},
        ).all()
    return [tuple(row) for row in rows]


def test_schedule_materialize_skips_transfer_templates_outside_the_carveout(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A carved editor materializes 11<->12 and leaves 13, 1, and 2 for the owner."""
    personal, _business, owner, agent, identity = _editor_on(client, db)
    inside = _open_account(db, "Ally Savings")
    owned_far = _open_account(db, "Joint Cash")
    owned_near = _open_account(db, "Wallet Cash")
    unowned = _open_account(db, "Other Checking")
    _grant(db, "house", [inside, owned_far, owned_near, unowned])
    _grant(db, identity[0], [inside, owned_far, owned_near])
    _carve(monkeypatch, identity, personal, inside)
    next_date = (business_today() + timedelta(days=4)).isoformat()
    gym = client.post(
        "/api/scheduled",
        headers=owner,
        json={
            "account_id": personal,
            "payee": "Gym",
            "amount": "-48.00",
            "cadence": "monthly",
            "next_date": next_date,
            "category": "Health",
        },
    )
    assert gym.status_code == 200, gym.text
    gym_id = gym.json()["id"]
    skipped = {
        "far": _transfer_template(db, personal, owned_far, "Transfer far", next_date),
        "near": _transfer_template(db, personal, owned_near, "Transfer near", next_date),
        "unowned": _transfer_template(db, personal, unowned, "Transfer unowned", next_date),
    }
    kept = _transfer_template(db, personal, inside, "Transfer inside", next_date)
    markers = {key: _template_marker(db, scheduled_id) for key, scheduled_id in skipped.items()}
    outside_counts = _account_counts(db)
    for account_id in (owned_far, owned_near, unowned):
        assert account_id not in outside_counts

    rescheduled = client.patch(
        f"/api/scheduled/{gym_id}",
        headers=agent,
        json={"next_date": (business_today() + timedelta(days=6)).isoformat()},
    )
    assert rescheduled.status_code == 200, rescheduled.text
    posted = client.post(
        "/api/scheduled",
        headers=agent,
        json={
            "account_id": personal,
            "payee": "Extra",
            "amount": "-12.00",
            "cadence": "monthly",
            "next_date": next_date,
        },
    )
    assert posted.status_code == 200, posted.text
    after_editor = _account_counts(db)
    for account_id in (owned_far, owned_near, unowned):
        assert account_id not in after_editor
    for key, scheduled_id in skipped.items():
        assert _template_marker(db, scheduled_id) == markers[key]
        assert _template_legs(db, scheduled_id) == []
    kept_legs = _template_legs(db, kept)
    assert kept_legs == [(personal, Decimal("-7.00"), inside, Decimal("7.00"))]

    owner_run = client.patch(
        f"/api/scheduled/{gym_id}",
        headers=owner,
        json={"payee": "Gym"},
    )
    assert owner_run.status_code == 200, owner_run.text
    assert _template_legs(db, skipped["far"]) == [
        (personal, Decimal("-7.00"), owned_far, Decimal("7.00"))
    ]
    assert _template_legs(db, skipped["near"]) == [
        (personal, Decimal("-7.00"), owned_near, Decimal("7.00"))
    ]
    assert _template_legs(db, skipped["unowned"]) == [
        (personal, Decimal("-7.00"), unowned, Decimal("7.00"))
    ]


def _split_names(db: Engine, entry_id: int) -> list[str]:
    with db.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT c.name
                FROM ledger_splits s
                JOIN categories c ON c.id = s.category_id
                WHERE s.entry_id = :entry_id
                ORDER BY c.name
                """
            ),
            {"entry_id": entry_id},
        ).all()
    return [str(row[0]) for row in rows]


def _seed_row(client: TestClient, owner: dict[str, str], account_id: int, payee: str) -> int:
    created = client.post(
        "/api/ledger",
        headers=owner,
        json={
            "account_id": account_id,
            "amount": "-18.40",
            "occurred_on": "2030-04-08",
            "payee": payee,
            "status": "planned",
            "source": "manual",
            "processing": False,
        },
    )
    assert created.status_code == 200, created.text
    return int(created.json()["entry"]["id"])


def _insert_account_outside(db: Engine, name: str, *, business: bool) -> int:
    with db.begin() as conn:
        return _insert_account(conn, name, business=business)


def _insert_account(conn, name: str, *, business: bool, account_id: int | None = None) -> int:
    if account_id is None:
        return int(
            conn.execute(
                text(
                    """
                    INSERT INTO accounts (name, type, active, business)
                    VALUES (:name, 'checking', true, :business)
                    RETURNING id
                    """
                ),
                {"name": name, "business": business},
            ).scalar_one()
        )
    conn.execute(
        text(
            """
            INSERT INTO accounts (id, name, type, active, business)
            VALUES (:id, :name, 'checking', true, :business)
            """
        ),
        {"id": account_id, "name": name, "business": business},
    )
    conn.execute(text("SELECT setval('accounts_id_seq', (SELECT MAX(id) FROM accounts))"))
    return account_id


def test_household_allow_list_rejects_unicode_digits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NMR_HOUSEHOLD_ACCOUNT_IDS", "11,\u00b2")
    assert household_account_ids() == frozenset()
    monkeypatch.setenv("NMR_HOUSEHOLD_ACCOUNT_IDS", "\u0661\u0661")
    assert household_account_ids() == frozenset()
    monkeypatch.setenv("NMR_HOUSEHOLD_ACCOUNT_IDS", "011,12")
    assert household_account_ids() == frozenset({11, 12})


def test_louis_can_categorize_household_accounts_and_not_the_others(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Accounts are created here, so the household ids are not 11 and 12.

    Account 13 is inserted explicitly. Louis is not in NMR_LEDGER_WRITE_CARVEOUT.
    A business flag closes the account. A lookalike name does not.
    """
    lookalike = "\u0412usiness Checking"
    hidden_name = "Fixture Workshop"
    shelf_name = "Hidden Shelf"
    archived_name = "Old Jar"
    with db.begin() as conn:
        personal = _insert_account(conn, "Fictional Checking", business=False)
        private = _insert_account(conn, "Private Jar", business=False)
        biz_checking = _insert_account(conn, "Biz Checking", business=False)
        lookalike_id = _insert_account(conn, lookalike, business=False)
        flagged = _insert_account(conn, "Side Counter Books", business=True)
        side_counter = _insert_account(conn, "Side Counter", business=False, account_id=13)
    linked = [personal, private, biz_checking, lookalike_id, flagged, side_counter]
    owner = _user(client, "house", "owner", linked)
    _user(client, "louis", "editor", linked)
    _user(client, "books", "editor", linked)
    _grant(db, "house", linked)
    _grant(db, "louis", linked)
    _grant(db, "books", linked)
    louis_agent, _louis_credential, _louis_id = _agent(client, "louis")
    books_agent, _books_credential, _books_id = _agent(client, "books")
    monkeypatch.delenv("NMR_LEDGER_WRITE_CARVEOUT", raising=False)
    monkeypatch.setenv(
        "NMR_HOUSEHOLD_ACCOUNT_IDS",
        f"{personal},{biz_checking},{lookalike_id},{flagged},{side_counter}",
    )
    personal_row = _seed_row(client, owner, personal, "Pinetop Grocery")
    private_row = _seed_row(client, owner, private, "Hidden Kiosk")
    biz_row = _seed_row(client, owner, biz_checking, "Cedar Market")
    lookalike_row = _seed_row(client, owner, lookalike_id, "Pinetop Grocery")
    flagged_row = _seed_row(client, owner, flagged, "Fictional Workshop")
    side_row = _seed_row(client, owner, side_counter, "Hidden Kiosk")

    books_call = client.post(
        "/api/ledger/categorize",
        headers=books_agent,
        json={"rows": [{"id": personal_row, "category": "Groceries"}]},
    )
    _denied(books_call)
    assert _split_names(db, personal_row) == []
    password = _user_headers(client, "louis")
    password_call = client.post(
        "/api/ledger/categorize",
        headers=password,
        json={"rows": [{"id": personal_row, "category": "Groceries"}]},
    )
    _denied(password_call)
    assert _split_names(db, personal_row) == []

    categorized = client.post(
        "/api/ledger/categorize",
        headers=louis_agent,
        json={"rows": [{"id": personal_row, "category": "Groceries"}]},
    )
    assert categorized.status_code == 200, categorized.text
    assert categorized.json()["results"][0]["category"] == "Groceries"
    assert _split_names(db, personal_row) == ["Groceries"]
    patched = client.patch(
        f"/api/ledger/{personal_row}",
        headers=louis_agent,
        json={"category": "Transit"},
    )
    assert patched.status_code == 200, patched.text
    assert _split_names(db, personal_row) == ["Transit"]
    books_patch = client.patch(
        f"/api/ledger/{personal_row}",
        headers=books_agent,
        json={"category": "Groceries"},
    )
    _denied(books_patch)
    assert _split_names(db, personal_row) == ["Transit"]
    groceries_id = categorized.json()["results"][0]["category_id"]
    by_id = client.patch(
        f"/api/ledger/{personal_row}",
        headers=louis_agent,
        json={"category_id": groceries_id},
    )
    assert by_id.status_code == 200, by_id.text
    assert _split_names(db, personal_row) == ["Groceries"]

    for entry_id, category_name in ((biz_row, "Picnic"), (lookalike_row, "Day Trip")):
        opened = client.post(
            "/api/ledger/categorize",
            headers=louis_agent,
            json={"rows": [{"id": entry_id, "category": category_name}]},
        )
        assert opened.status_code == 200, opened.text
        assert opened.json()["results"][0]["category"] == category_name
        assert _split_names(db, entry_id) == [category_name]

    for entry_id in (private_row, flagged_row, side_row):
        categorized = client.post(
            "/api/ledger/categorize",
            headers=louis_agent,
            json={"rows": [{"id": entry_id, "category": "Groceries"}]},
        )
        _denied(categorized)
        patched = client.patch(
            f"/api/ledger/{entry_id}",
            headers=louis_agent,
            json={"category": "Groceries"},
        )
        _denied(patched)
        assert _split_names(db, entry_id) == []

    hidden = client.post(
        "/api/ledger/categorize",
        headers=owner,
        json={"rows": [{"id": flagged_row, "category": hidden_name}]},
    )
    assert hidden.status_code == 200, hidden.text
    hidden_id = hidden.json()["results"][0]["category_id"]
    shelf = client.post(
        "/api/ledger/categorize",
        headers=owner,
        json={"rows": [{"id": side_row, "category": shelf_name}]},
    )
    assert shelf.status_code == 200, shelf.text
    shelf_id = shelf.json()["results"][0]["category_id"]
    with db.begin() as conn:
        archived_id = int(
            conn.execute(
                text(
                    """
                    INSERT INTO categories (name, archived)
                    VALUES (:name, true)
                    RETURNING id
                    """
                ),
                {"name": archived_name},
            ).scalar_one()
        )
    refusals = []
    for payload in (
        {"category_id": hidden_id},
        {"category_id": shelf_id},
        {"category_id": archived_id},
        {"category_id": 999999},
        {"category": hidden_name},
        {"category": archived_name},
        {"category_id": groceries_id, "category": hidden_name},
        {"id": 999998, "category": "Groceries"},
    ):
        refused = client.post(
            "/api/ledger/categorize",
            headers=louis_agent,
            json={"rows": [payload if "id" in payload else {"id": personal_row, **payload}]},
        )
        _denied(refused)
        refusals.append(refused.json())
        assert hidden_name not in refused.text
        assert shelf_name not in refused.text
        assert archived_name not in refused.text
        assert "not found" not in refused.text.lower()
        assert "999999" not in refused.text
        assert "999998" not in refused.text
        assert str(hidden_id) not in refused.text
    assert refusals == [OWNER_WRITE_REFUSAL] * len(refusals)
    assert _split_names(db, personal_row) == ["Groceries"]

    split = client.patch(
        f"/api/ledger/{personal_row}",
        headers=louis_agent,
        json={"splits": [{"category": "Picnic", "amount": "18.40"}]},
    )
    _denied(split)
    payee = client.patch(
        f"/api/ledger/{personal_row}",
        headers=louis_agent,
        json={"payee": "Other Shop"},
    )
    _denied(payee)
    deleted = client.delete(
        f"/api/ledger/{personal_row}",
        headers=louis_agent,
        params={"confirm": "true"},
    )
    _denied(deleted)
    imported = client.post(
        "/api/ledger/batch",
        headers=louis_agent,
        json={"account_id": personal, **BATCH_POST, "import_key": "louis-import"},
    )
    _denied(imported)
    created = client.post(
        "/api/ledger",
        headers=louis_agent,
        json={
            "account_id": personal,
            "amount": "-4.20",
            "occurred_on": "2030-04-09",
            "payee": "Other Shop",
            "status": "planned",
            "source": "manual",
            "processing": False,
        },
    )
    _denied(created)
    assert _split_names(db, personal_row) == ["Groceries"]
    with db.connect() as conn:
        stored_payee = conn.execute(
            text("SELECT payee FROM ledger_entries WHERE id = :id"),
            {"id": personal_row},
        ).scalar_one()
    assert stored_payee == "Pinetop Grocery"

    owner_call = client.post(
        "/api/ledger/categorize",
        headers=owner,
        json={"rows": [{"id": private_row, "category": "Groceries"}]},
    )
    assert owner_call.status_code == 200, owner_call.text
    assert _split_names(db, private_row) == ["Groceries"]

    named = _insert_account_outside(db, "Business Checking", business=False)
    plain_flagged = _insert_account_outside(db, "Cedar Jar", business=True)
    _grant(db, "house", [named, plain_flagged])
    _grant(db, "louis", [named, plain_flagged])
    monkeypatch.setenv(
        "NMR_HOUSEHOLD_ACCOUNT_IDS",
        f"{personal},{biz_checking},{lookalike_id},{flagged},{side_counter},{named},{plain_flagged}",
    )
    named_row = _seed_row(client, owner, named, "Pinetop Grocery")
    plain_row = _seed_row(client, owner, plain_flagged, "Cedar Market")
    for entry_id in (named_row, plain_row):
        refused = client.post(
            "/api/ledger/categorize",
            headers=louis_agent,
            json={"rows": [{"id": entry_id, "category": "Day Hike"}]},
        )
        _denied(refused)
        assert "Business Checking" not in refused.text
        assert _split_names(db, entry_id) == []


def test_business_name_backfill_marks_matching_accounts_and_leaves_the_rest(
    db: Engine,
) -> None:
    """The deployer still has to check the real database after this runs."""
    with db.begin() as conn:
        conn.execute(
            text("DELETE FROM schema_flags WHERE name = :name"),
            {"name": "business_account_flag_backfill"},
        )
        plain = _insert_account(conn, "Cedar Jar", business=False)
        named = _insert_account(conn, "Business Checking", business=False)
        studio = _insert_account(conn, "Fixture Studios", business=False)
        for statement in UPGRADE_STATEMENTS:
            conn.execute(text(statement))
        flags = {
            int(row[0]): bool(row[1])
            for row in conn.execute(
                text("SELECT id, business FROM accounts WHERE id IN :ids").bindparams(
                    bindparam("ids", expanding=True)
                ),
                {"ids": [plain, named, studio]},
            ).all()
        }
    assert flags[plain] is False
    assert flags[named] is True
    assert flags[studio] is True


def test_carved_editors_share_one_category_id_denial(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A carved editor and louis get the same body for every invisible category id.

    Missing, hidden, other-account, and archived do not say which id exists
    and do not echo a name. A visible id on this account still applies.
    """
    hidden_name = "Hidden Shelf"
    other_name = "Other Jar"
    archived_name = "Old Jar"
    with db.begin() as conn:
        personal = _insert_account(conn, "Fictional Checking", business=False)
        other = _insert_account(conn, "Cedar Jar", business=False)
        hidden = _insert_account(conn, "Private Shelf", business=False)
    owner = _user(client, "house", "owner", [personal, other, hidden])
    _user(client, "books", "editor", [personal, other])
    _user(client, "louis", "editor", [personal, other])
    _grant(db, "house", [personal, other, hidden])
    _grant(db, "books", [personal, other])
    _grant(db, "louis", [personal, other])
    books_agent, _books_credential, books_id = _agent(client, "books")
    louis_agent, _louis_credential, _louis_id = _agent(client, "louis")
    _carve(monkeypatch, ("books", books_id), personal, other)
    monkeypatch.setenv("NMR_HOUSEHOLD_ACCOUNT_IDS", f"{personal},{other}")
    personal_row = _seed_row(client, owner, personal, "Pinetop Grocery")
    other_row = _seed_row(client, owner, other, "Cedar Market")
    hidden_row = _seed_row(client, owner, hidden, "Hidden Kiosk")
    other_call = client.post(
        "/api/ledger/categorize",
        headers=owner,
        json={"rows": [{"id": other_row, "category": other_name}]},
    )
    assert other_call.status_code == 200, other_call.text
    other_id = other_call.json()["results"][0]["category_id"]
    hidden_call = client.post(
        "/api/ledger/categorize",
        headers=owner,
        json={"rows": [{"id": hidden_row, "category": hidden_name}]},
    )
    assert hidden_call.status_code == 200, hidden_call.text
    hidden_id = hidden_call.json()["results"][0]["category_id"]
    with db.begin() as conn:
        archived_id = int(
            conn.execute(
                text(
                    """
                    INSERT INTO categories (name, archived)
                    VALUES (:name, true)
                    RETURNING id
                    """
                ),
                {"name": archived_name},
            ).scalar_one()
        )
    cases = (
        ("missing", 999999),
        ("hidden", hidden_id),
        ("other-account", other_id),
        ("archived", archived_id),
    )
    bodies: list[bytes] = []
    for label, category_id in cases:
        books_call = client.patch(
            f"/api/ledger/{personal_row}",
            headers=books_agent,
            json={"memo": "fixture note", "category_id": category_id},
        )
        louis_call = client.patch(
            f"/api/ledger/{personal_row}",
            headers=louis_agent,
            json={"category_id": category_id},
        )
        for response in (books_call, louis_call):
            assert response.status_code == 403, (label, response.text)
            assert hidden_name.encode() not in response.content
            assert other_name.encode() not in response.content
            assert archived_name.encode() not in response.content
            assert b"not found" not in response.content.lower()
            assert b"999999" not in response.content
            bodies.append(response.content)
    assert len(set(bodies)) == 1
    assert _split_names(db, personal_row) == []
    with db.connect() as conn:
        memo = conn.execute(
            text("SELECT memo FROM ledger_entries WHERE id = :id"),
            {"id": personal_row},
        ).scalar_one()
    assert memo in (None, "")

    visible = client.post(
        "/api/ledger/categorize",
        headers=owner,
        json={"rows": [{"id": personal_row, "category": "Groceries"}]},
    )
    assert visible.status_code == 200, visible.text
    groceries_id = visible.json()["results"][0]["category_id"]
    applied = client.patch(
        f"/api/ledger/{personal_row}",
        headers=books_agent,
        json={"memo": "fixture note", "category_id": groceries_id},
    )
    assert applied.status_code == 200, applied.text
    assert applied.json()["entry"]["splits"][0]["category"] == "Groceries"
    assert "Groceries" in applied.text

