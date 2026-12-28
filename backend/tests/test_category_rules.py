"""NMR-287: category rules HTTP + IDOR + ledger apply."""

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.auth.owner_write import OWNER_WRITE_REFUSAL
from app.auth.password import hash_password


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _seed_account(engine: Engine) -> int:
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
                VALUES (:account_id, '2026-08-01', 1000.00)
                """
            ),
            {"account_id": account_id},
        )
    return account_id


def test_create_list_explain_and_pause(client: TestClient, db: Engine) -> None:
    headers = _admin_headers(client)
    created = client.post(
        "/api/category-rules",
        headers=headers,
        json={
            "match_text": "Publix",
            "category": "Groceries",
            "direction": "debit",
            "priority": 5,
            "is_global": True,
        },
    )
    assert created.status_code == 200, created.text
    rule = created.json()["rule"]
    assert rule["match_text"] == "Publix"
    assert rule["category"] == "Groceries"
    assert rule["enabled"] is True

    listed = client.get("/api/category-rules", headers=headers)
    assert listed.status_code == 200
    assert len(listed.json()["rules"]) == 1

    explained = client.post(
        "/api/category-rules/explain",
        headers=headers,
        json={"payee": "PUBLIX #88", "amount": "-42.10"},
    )
    assert explained.status_code == 200
    body = explained.json()
    assert body["category"] == "Groceries"
    assert body["rule_id"] == rule["id"]
    assert "Publix" in body["explanation"]

    paused = client.patch(
        f"/api/category-rules/{rule['id']}",
        headers=headers,
        json={"enabled": False},
    )
    assert paused.status_code == 200
    assert paused.json()["rule"]["enabled"] is False
    silent = client.post(
        "/api/category-rules/explain",
        headers=headers,
        json={"payee": "PUBLIX #88", "amount": "-42.10"},
    )
    assert silent.json()["category"] is None


def test_uncategorized_publix_gets_groceries_existing_split_stays(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    client.post(
        "/api/category-rules",
        headers=headers,
        json={
            "match_text": "Publix",
            "category": "Groceries",
            "direction": "debit",
            "account_id": account_id,
        },
    )
    created = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "-20.00",
            "occurred_on": "2026-08-10",
            "payee": "Publix Super Market",
            "status": "cleared",
        },
    )
    assert created.status_code == 200, created.text
    assert created.json()["entry"]["splits"] == [{"category": "Groceries", "amount": "20.00"}]

    kept = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "-12.50",
            "occurred_on": "2026-08-11",
            "payee": "Publix Super Market",
            "status": "cleared",
            "splits": [{"category": "Household", "amount": "12.50"}],
        },
    )
    assert kept.status_code == 200, kept.text
    assert kept.json()["entry"]["splits"] == [{"category": "Household", "amount": "12.50"}]


def test_cash_app_credit_does_not_take_debit_rule(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    client.post(
        "/api/category-rules",
        headers=headers,
        json={
            "match_text": "Cash App",
            "category": "Cash App Payback",
            "direction": "debit",
            "account_id": account_id,
        },
    )
    credit = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "40.00",
            "occurred_on": "2026-08-10",
            "payee": "Cash App* Friend",
            "status": "cleared",
        },
    )
    assert credit.status_code == 200, credit.text
    assert credit.json()["entry"]["splits"] == []


def test_explain_does_not_write_splits(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    client.post(
        "/api/category-rules",
        headers=headers,
        json={"match_text": "Wawa", "category": "Gas", "account_id": account_id},
    )
    created = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "-10.00",
            "occurred_on": "2026-08-10",
            "payee": "Unknown",
            "status": "cleared",
        },
    )
    entry_id = created.json()["entry"]["id"]
    client.post("/api/category-rules/explain", headers=headers, json={"payee": "Wawa", "amount": "-10.00"})
    listed = client.get("/api/ledger", headers=headers, params={"account_id": account_id})
    row = next(item for item in listed.json()["entries"] if item["id"] == entry_id)
    assert row["splits"] == []


def test_rules_are_user_scoped(client: TestClient, db: Engine) -> None:
    headers = _admin_headers(client)
    created = client.post(
        "/api/category-rules",
        headers=headers,
        json={"match_text": "Publix", "category": "Groceries", "is_global": True},
    )
    rule_id = created.json()["rule"]["id"]
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO users (username, email, password_hash, role, is_active)
                VALUES ('other', 'other@example.com', :password_hash, 'editor', true)
                """
            ),
            {"password_hash": hash_password("OtherPassword123!")},
        )
    other = client.post("/api/auth/login", json={"username": "other", "password": "OtherPassword123!"}).json()
    other_headers = {"Authorization": f"Bearer {other['access_token']}"}
    listed = client.get("/api/category-rules", headers=other_headers)
    assert listed.json()["rules"] == []
    patched = client.patch(
        f"/api/category-rules/{rule_id}",
        headers=other_headers,
        json={"enabled": False},
    )
    assert patched.status_code == 403, patched.text
    assert patched.json() == OWNER_WRITE_REFUSAL
    unchanged = client.get("/api/category-rules", headers=headers)
    rule = next(row for row in unchanged.json()["rules"] if row["id"] == rule_id)
    assert rule["enabled"] is True
    assert rule["match_text"] == "Publix"
    with db.connect() as conn:
        assert int(conn.execute(text("SELECT COUNT(*) FROM category_rules")).scalar_one()) == 1
