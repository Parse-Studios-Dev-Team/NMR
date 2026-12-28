"""NMR-262: ledger HTTP API. Write these first."""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from fastapi import HTTPException

from app.auth.password import hash_password
from app.domain.balance import business_today
from app.domain.ledger import create_entry


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _seed_owned_account(engine: Engine, name: str = "Checking") -> int:
    with engine.begin() as conn:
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
        admin_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        conn.execute(
            text("INSERT INTO user_accounts (user_id, account_id) VALUES (:user_id, :account_id)"),
            {"user_id": admin_id, "account_id": account_id},
        )
        conn.execute(
            text(
                """
                INSERT INTO statements (account_id, period_end, ending_balance)
                VALUES (:account_id, '2026-08-01', 1000.00)
                """
            ),
            {"account_id": account_id},
        )
    return account_id


def _money(value: object) -> Decimal:
    return Decimal(str(value))


def test_create_planned_expense_lists_and_leaves_available_unchanged(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_owned_account(db)
    headers = _admin_headers(client)
    tomorrow = (business_today() + timedelta(days=1)).isoformat()
    created = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "-12.50",
            "occurred_on": tomorrow,
            "payee": "Wawa",
        },
    )
    assert created.status_code == 200, created.text
    body = created.json()
    assert _money(body["entry"]["amount"]) == Decimal("-12.50")
    assert body["entry"]["status"] == "planned"
    assert body["entry"]["source"] == "manual"
    assert body["entry"]["occurred_on"] == tomorrow
    assert body["entry"]["posted_on"] is None
    assert _money(body["snapshot"]["available"]) == Decimal("1000.00")

    listed = client.get("/api/ledger", headers=headers, params={"account_id": account_id})
    assert listed.status_code == 200
    rows = listed.json()["entries"]
    assert len(rows) == 1
    assert rows[0]["id"] == body["entry"]["id"]
    assert rows[0]["payee"] == "Wawa"


def test_create_manual_planned_expense_today_reduces_available(
    client: TestClient, db: Engine
) -> None:
    """A planned charge dated today counts in available."""
    account_id = _seed_owned_account(db)
    headers = _admin_headers(client)
    today = business_today().isoformat()
    created = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "-999999.99",
            "occurred_on": today,
            "payee": "Peter huge oops",
            "status": "planned",
            "splits": [{"category": "Shopping", "amount": "999999.99"}],
        },
    )
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["entry"]["status"] == "planned"
    assert body["entry"]["source"] == "manual"
    assert _money(body["snapshot"]["available"]) == Decimal("-998999.99")


def test_create_rejects_zero_amount_and_stores_nothing(client: TestClient, db: Engine) -> None:
    """NMR-443: a bare zero is not a ledger row, and a later real amount still posts."""
    account_id = _seed_owned_account(db)
    headers = _admin_headers(client)
    today = business_today().isoformat()
    rejected = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "0",
            "occurred_on": today,
            "payee": "Dogfood zero check",
            "status": "planned",
        },
    )
    assert rejected.status_code == 400, rejected.text
    assert rejected.json()["detail"] == "Amount must not be zero"
    zero_cents = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "0.00",
            "occurred_on": today,
            "payee": "Dogfood zero cents",
            "status": "planned",
        },
    )
    assert zero_cents.status_code == 400, zero_cents.text
    assert zero_cents.json()["detail"] == "Amount must not be zero"
    too_fine = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "1.239",
            "occurred_on": today,
            "payee": "Dogfood fine check",
            "status": "planned",
        },
    )
    assert too_fine.status_code == 422, too_fine.text
    assert "2 decimal" in too_fine.text
    over_cap = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "1000000.01",
            "occurred_on": today,
            "payee": "Dogfood cap check",
            "status": "planned",
        },
    )
    assert over_cap.status_code == 422, over_cap.text
    assert "1,000,000.00" in over_cap.text
    blank_name = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "-12.34",
            "occurred_on": today,
            "payee": "   ",
            "status": "planned",
        },
    )
    assert blank_name.status_code == 422, blank_name.text
    assert "Enter a name" in blank_name.text

    with db.connect() as conn:
        stored = conn.execute(text("SELECT COUNT(*) FROM ledger_entries")).scalar_one()
    assert stored == 0

    created = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "-12.50",
            "occurred_on": today,
            "payee": "Wawa",
            "status": "planned",
        },
    )
    assert created.status_code == 200, created.text
    assert _money(created.json()["snapshot"]["available"]) == Decimal("987.50")
    listed = client.get("/api/ledger", headers=headers, params={"account_id": account_id})
    assert [row["payee"] for row in listed.json()["entries"]] == ["Wawa"]


def test_create_rejects_zero_category_split_and_non_numeric_amount(
    client: TestClient, db: Engine
) -> None:
    """NMR-443: categorized zero and non-numeric amounts stay out of the register."""
    account_id = _seed_owned_account(db)
    headers = _admin_headers(client)
    zero_split = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "0",
            "occurred_on": "2026-09-23",
            "payee": "Dogfood zero cleared",
            "status": "cleared",
            "splits": [{"category": "Dining", "amount": "0"}],
        },
    )
    assert zero_split.status_code == 400, zero_split.text
    assert zero_split.json()["detail"] == "Split amounts must be positive"
    nope = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "nope",
            "occurred_on": "2026-09-23",
            "payee": "Dogfood nope check",
            "status": "planned",
        },
    )
    assert nope.status_code == 422, nope.text
    with db.connect() as conn:
        stored = conn.execute(text("SELECT COUNT(*) FROM ledger_entries")).scalar_one()
    assert stored == 0


def test_import_processing_expense_drops_available(client: TestClient, db: Engine) -> None:
    account_id = _seed_owned_account(db)
    headers = _admin_headers(client)
    today = business_today().isoformat()
    created = client.post(
        "/api/ledger/batch",
        headers=headers,
        json={
            "account_id": account_id,
            "import_key": "demo-bank-checking-processing",
            "default_status": "planned",
            "entries": [
                {
                    "client_id": "demo-bp",
                    "payee": "MOBILE PURCHASE BP",
                    "amount": "-422.25",
                    "occurred_on": today,
                }
            ],
        },
    )
    assert created.status_code == 200, created.text
    body = created.json()
    assert len(body["created"]) == 1
    assert _money(body["snapshot"]["available"]) == Decimal("577.75")

def test_create_cleared_expense_drops_available(client: TestClient, db: Engine) -> None:
    account_id = _seed_owned_account(db)
    headers = _admin_headers(client)
    created = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "-12.50",
            "occurred_on": "2026-08-10",
            "payee": "Wawa",
            "status": "cleared",
        },
    )
    assert created.status_code == 200, created.text
    assert _money(created.json()["snapshot"]["available"]) == Decimal("987.50")


def test_splits_that_do_not_sum_return_400(client: TestClient, db: Engine) -> None:
    account_id = _seed_owned_account(db)
    response = client.post(
        "/api/ledger",
        headers=_admin_headers(client),
        json={
            "account_id": account_id,
            "amount": "-12.50",
            "occurred_on": "2026-08-10",
            "payee": "Costco",
            "splits": [
                {"category": "Groceries", "amount": "8.00"},
                {"category": "Household", "amount": "3.00"},
            ],
        },
    )
    assert response.status_code == 400
    assert "split" in response.json()["detail"].lower()


def test_splits_that_sum_persist_on_get(client: TestClient, db: Engine) -> None:
    account_id = _seed_owned_account(db)
    headers = _admin_headers(client)
    created = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "-12.50",
            "occurred_on": "2026-08-10",
            "payee": "Costco",
            "splits": [
                {"category": "Groceries", "amount": "8.00"},
                {"category": "Household", "amount": "4.50"},
            ],
        },
    )
    assert created.status_code == 200, created.text
    splits = created.json()["entry"]["splits"]
    assert {(s["category"], str(_money(s["amount"]))) for s in splits} == {
        ("Groceries", "8.00"),
        ("Household", "4.50"),
    }

    listed = client.get(
        "/api/ledger",
        headers=headers,
        params={"account_id": account_id, "category": "Groceries"},
    )
    assert listed.status_code == 200
    assert len(listed.json()["entries"]) == 1
    assert listed.json()["entries"][0]["splits"] == splits


def test_patch_category_date_and_amount(client: TestClient, db: Engine) -> None:
    account_id = _seed_owned_account(db)
    headers = _admin_headers(client)
    created = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "-12.50",
            "occurred_on": "2026-08-10",
            "payee": "Wawa",
            "splits": [{"category": "Gas", "amount": "12.50"}],
        },
    )
    entry_id = created.json()["entry"]["id"]
    patched = client.patch(
        f"/api/ledger/{entry_id}",
        headers=headers,
        json={
            "amount": "-20.00",
            "occurred_on": "2026-08-11",
            "splits": [{"category": "Auto", "amount": "20.00"}],
        },
    )
    assert patched.status_code == 200, patched.text
    entry = patched.json()["entry"]
    assert _money(entry["amount"]) == Decimal("-20.00")
    assert entry["occurred_on"] == "2026-08-11"
    assert entry["splits"] == [{"category": "Auto", "amount": "20.00"}]
    assert "snapshot" in patched.json()


def test_patch_amount_only_on_unlinked_split_still_400s(client: TestClient, db: Engine) -> None:
    account_id = _seed_owned_account(db)
    headers = _admin_headers(client)
    created = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "-12.50",
            "occurred_on": "2026-08-10",
            "payee": "Wawa",
            "splits": [{"category": "Gas", "amount": "12.50"}],
        },
    )
    entry_id = created.json()["entry"]["id"]
    patched = client.patch(
        f"/api/ledger/{entry_id}",
        headers=headers,
        json={"amount": "-20.00"},
    )
    assert patched.status_code == 400
    assert patched.json()["detail"] == "Splits must sum to abs(parent.amount)"
    listed = client.get("/api/ledger", headers=headers, params={"account_id": account_id})
    assert _money(listed.json()["entries"][0]["amount"]) == Decimal("-12.50")


def test_create_entry_uses_the_shared_amount_cap(client: TestClient, db: Engine) -> None:
    account_id = _seed_owned_account(db)
    headers = _admin_headers(client)
    with db.connect() as conn:
        user_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
    over = {
        "account_id": account_id,
        "amount": "1000000.01",
        "occurred_on": "2026-08-02",
        "payee": "Over the cap",
        "status": "cleared",
    }
    fine = {**over, "amount": "12.345", "payee": "Too many decimals"}
    with pytest.raises(HTTPException) as over_cap:
        with db.begin() as conn:
            create_entry(conn, int(user_id), over)
    assert over_cap.value.status_code == 400
    assert over_cap.value.detail == "Amount must be at most 1,000,000.00."
    with pytest.raises(HTTPException) as too_fine:
        with db.begin() as conn:
            create_entry(conn, int(user_id), fine)
    assert too_fine.value.status_code == 400
    assert too_fine.value.detail == "Use at most 2 decimal places."
    with db.begin() as conn:
        created = create_entry(
            conn,
            int(user_id),
            {**over, "amount": "1000000.00", "payee": "At the cap"},
        )
    assert Decimal(str(created["entry"]["amount"])) == Decimal("1000000.00")
    listed = client.get(
        "/api/ledger",
        headers=headers,
        params={"account_id": account_id, "limit": 50},
    )
    assert listed.status_code == 200, listed.text
    assert [row["payee"] for row in listed.json()["entries"]] == ["At the cap"]


def test_delete_removes_row_and_is_audited(client: TestClient, db: Engine) -> None:
    account_id = _seed_owned_account(db)
    headers = _admin_headers(client)
    created = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "-12.50",
            "occurred_on": "2026-08-10",
            "payee": "Wawa",
        },
    )
    entry_id = created.json()["entry"]["id"]
    deleted = client.delete(f"/api/ledger/{entry_id}", headers=headers, params={"confirm": "true"})
    assert deleted.status_code == 200, deleted.text
    assert "snapshot" in deleted.json()

    listed = client.get("/api/ledger", headers=headers, params={"account_id": account_id})
    assert listed.json()["entries"] == []

    with db.connect() as conn:
        rows = conn.execute(
            text("SELECT action, entity, entity_id FROM audit_log WHERE entity = 'ledger_entry'")
        ).mappings().all()
    actions = {row["action"] for row in rows}
    assert "create" in actions
    assert "delete" in actions
    assert any(row["entity_id"] == entry_id for row in rows)


def test_idor_user_cannot_read_patch_or_delete_foreign_entry(client: TestClient, db: Engine) -> None:
    account_id = _seed_owned_account(db)
    headers = _admin_headers(client)
    created = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "-12.50",
            "occurred_on": "2026-08-10",
            "payee": "Secret",
        },
    )
    entry_id = created.json()["entry"]["id"]

    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO users (username, email, password_hash, role, is_active)
                VALUES ('stranger', 'stranger@example.com', :password_hash, 'viewer', true)
                """
            ),
            {"password_hash": hash_password("StrangerPassword123!")},
        )
    stranger = {
        "Authorization": (
            "Bearer "
            + client.post(
                "/api/auth/login",
                json={"username": "stranger", "password": "StrangerPassword123!"},
            ).json()["access_token"]
        )
    }

    listed = client.get("/api/ledger", headers=stranger)
    assert listed.status_code == 200
    assert listed.json()["entries"] == []

    patched = client.patch(f"/api/ledger/{entry_id}", headers=stranger, json={"payee": "Nope"})
    assert patched.status_code in {403, 404}

    deleted = client.delete(f"/api/ledger/{entry_id}", headers=stranger, params={"confirm": "true"})
    assert deleted.status_code in {403, 404}

    still_there = client.get("/api/ledger", headers=headers, params={"account_id": account_id})
    assert still_there.json()["entries"][0]["payee"] == "Secret"


def test_ledger_date_on_effective_keeps_a_posted_row_dated_later(
    client: TestClient, db: Engine
) -> None:
    """Default list stays on occurred_on. date_on=effective uses the post date."""
    account_id = _seed_owned_account(db)
    headers = _admin_headers(client)
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, posted_on, payee, status, source
                )
                VALUES
                    (:account_id, -50.00, '2026-11-10', '2026-11-10', 'Grocer', 'cleared', 'import'),
                    (:account_id, -15.00, '2026-11-12', '2026-11-10', 'Future Fee', 'cleared', 'import')
                """
            ),
            {"account_id": account_id},
        )
    window = {
        "account_id": account_id,
        "date_from": "2026-11-01",
        "date_to": "2026-11-10",
        "status": "cleared",
        "limit": 100,
    }
    default = client.get("/api/ledger", headers=headers, params=window)
    assert default.status_code == 200, default.text
    default_payees = {row["payee"] for row in default.json()["entries"]}
    assert default_payees == {"Grocer"}
    effective = client.get("/api/ledger", headers=headers, params={**window, "date_on": "effective"})
    assert effective.status_code == 200, effective.text
    assert {row["payee"] for row in effective.json()["entries"]} == {"Grocer", "Future Fee"}
