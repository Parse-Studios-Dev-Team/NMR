"""NMR-265: list cap, dismiss pair, optional same-day/same-amount warning."""

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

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


def test_list_is_capped_at_fifty_and_says_so(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    entries = [
        {"client_id": f"row-{i}", "payee": f"Payee {i}", "amount": "-1.00", "occurred_on": "2026-08-10"}
        for i in range(51)
    ]
    created = client.post(
        "/api/ledger/batch",
        headers=headers,
        json={"account_id": account_id, "import_key": "cap", "default_status": "cleared", "entries": entries},
    )
    assert created.status_code == 200, created.text
    listed = client.get("/api/ledger", headers=headers, params={"account_id": account_id})
    assert listed.status_code == 200
    body = listed.json()
    assert body["limit"] == 50
    assert len(body["entries"]) == 50
    assert body["capped"] is True


def test_list_date_and_status_filters(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    client.post(
        "/api/ledger/batch",
        headers=headers,
        json={
            "account_id": account_id,
            "import_key": "filters",
            "default_status": "cleared",
            "entries": [
                {"client_id": "a", "payee": "Wawa", "amount": "-10.00", "occurred_on": "2026-08-10"},
                {"client_id": "b", "payee": "Apple", "amount": "-14.19", "occurred_on": "2026-08-20"},
            ],
        },
    )
    listed = client.get(
        "/api/ledger",
        headers=headers,
        params={"account_id": account_id, "date_from": "2026-08-15", "date_to": "2026-08-31", "status": "cleared"},
    )
    assert [row["payee"] for row in listed.json()["entries"]] == ["Apple"]


def test_dismiss_pair_is_idor_safe(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    created = client.post(
        "/api/ledger/batch",
        headers=headers,
        json={
            "account_id": account_id,
            "import_key": "pair",
            "default_status": "cleared",
            "entries": [
                {"client_id": "a", "payee": "Apple", "amount": "-14.19", "occurred_on": "2026-08-10"},
                {"client_id": "b", "payee": "Apple", "amount": "-14.19", "occurred_on": "2026-08-10"},
            ],
        },
    )
    ids = [row["id"] for row in created.json()["created"]]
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
    denied = client.post(
        "/api/ledger/dismiss-pair",
        headers=stranger,
        json={"id_a": ids[0], "id_b": ids[1]},
    )
    assert denied.status_code in {403, 404}
    with db.connect() as conn:
        count = conn.execute(text("SELECT COUNT(*) FROM dismissed_pairs")).scalar_one()
    assert count == 0
