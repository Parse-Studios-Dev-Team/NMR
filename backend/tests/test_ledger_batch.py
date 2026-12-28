"""NMR-264: POST /api/ledger/batch — all-or-nothing, import_key idempotency."""

from decimal import Decimal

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


def _batch(account_id: int, entries: list[dict], import_key: str = "demo-bank-checking-2026-08-stmt") -> dict:
    return {
        "account_id": account_id,
        "import_key": import_key,
        "default_status": "cleared",
        "entries": entries,
    }


def test_three_row_batch_creates_three_and_snapshot_matches_http(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    entries = [
        {"client_id": "a", "payee": "Wawa", "amount": "-10.00", "occurred_on": "2026-08-10"},
        {"client_id": "b", "payee": "Costco", "amount": "-20.00", "occurred_on": "2026-08-11"},
        {"client_id": "c", "payee": "Apple", "amount": "-30.00", "occurred_on": "2026-08-12"},
    ]
    response = client.post("/api/ledger/batch", headers=headers, json=_batch(account_id, entries))
    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["created"]) == 3
    assert body["existing"] == []
    assert body["errors"] == []
    assert Decimal(str(body["snapshot"]["available"])) == Decimal("940.00")

    http = client.get(f"/api/accounts/{account_id}/balance", headers=headers, params={"as_of": "2026-08-15"})
    assert Decimal(str(http.json()["available"])) == Decimal(str(body["snapshot"]["available"]))


def test_identical_batch_replay_creates_zero_rows(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    entries = [
        {"client_id": "a", "payee": "Wawa", "amount": "-10.00", "occurred_on": "2026-08-10"},
        {"client_id": "b", "payee": "Costco", "amount": "-20.00", "occurred_on": "2026-08-11"},
        {"client_id": "c", "payee": "Apple", "amount": "-30.00", "occurred_on": "2026-08-12"},
    ]
    first = client.post("/api/ledger/batch", headers=headers, json=_batch(account_id, entries)).json()
    second = client.post("/api/ledger/batch", headers=headers, json=_batch(account_id, entries))
    assert second.status_code == 200
    body = second.json()
    assert body["created"] == []
    assert [row["id"] for row in body["existing"]] == [row["id"] for row in first["created"]]
    listed = client.get("/api/ledger", headers=headers, params={"account_id": account_id})
    assert len(listed.json()["entries"]) == 3


def test_two_apple_charges_with_different_client_ids_both_persist(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    entries = [
        {"client_id": "2026-08-10|apple|-14.19|1", "payee": "Apple", "amount": "-14.19", "occurred_on": "2026-08-10"},
        {"client_id": "2026-08-10|apple|-14.19|2", "payee": "Apple", "amount": "-14.19", "occurred_on": "2026-08-10"},
    ]
    response = client.post("/api/ledger/batch", headers=headers, json=_batch(account_id, entries))
    assert response.status_code == 200, response.text
    assert len(response.json()["created"]) == 2
    listed = client.get("/api/ledger", headers=headers, params={"account_id": account_id, "payee": "Apple"})
    assert len(listed.json()["entries"]) == 2


def test_split_mismatch_is_all_or_nothing(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    entries = [
        {"client_id": "ok", "payee": "Wawa", "amount": "-10.00", "occurred_on": "2026-08-10"},
        {
            "client_id": "bad",
            "payee": "Costco",
            "amount": "-20.00",
            "occurred_on": "2026-08-11",
            "splits": [{"category": "Groceries", "amount": "5.00"}],
        },
    ]
    response = client.post("/api/ledger/batch", headers=headers, json=_batch(account_id, entries))
    assert response.status_code == 400
    listed = client.get("/api/ledger", headers=headers, params={"account_id": account_id})
    assert listed.json()["entries"] == []


def test_foreign_account_is_403_and_writes_nothing(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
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
    entries = [{"client_id": "a", "payee": "Wawa", "amount": "-10.00", "occurred_on": "2026-08-10"}]
    response = client.post("/api/ledger/batch", headers=stranger, json=_batch(account_id, entries))
    assert response.status_code == 403
    listed = client.get("/api/ledger", headers=_admin_headers(client), params={"account_id": account_id})
    assert listed.json()["entries"] == []


def test_v1_positive_expense_is_rejected(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    entries = [
        {
            "client_id": "v1",
            "payee": "Wawa",
            "amount": "32.96",
            "occurred_on": "2026-08-10",
            "expense": True,
        }
    ]
    response = client.post(
        "/api/ledger/batch",
        headers=_admin_headers(client),
        json=_batch(account_id, entries),
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "amount must be signed (negative = out)"


def test_batch_applies_rules_once_and_replay_does_not_retag(client: TestClient, db: Engine) -> None:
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
    payload = _batch(
        account_id,
        [{"client_id": "p1", "payee": "Publix", "amount": "-18.00", "occurred_on": "2026-08-10"}],
    )
    first = client.post("/api/ledger/batch", headers=headers, json=payload)
    assert first.status_code == 200, first.text
    listed = client.get("/api/ledger", headers=headers, params={"account_id": account_id})
    assert listed.json()["entries"][0]["splits"] == [{"category": "Groceries", "amount": "18.00"}]

    replay = client.post("/api/ledger/batch", headers=headers, json=payload)
    assert replay.status_code == 200
    assert replay.json()["created"] == []
    listed_again = client.get("/api/ledger", headers=headers, params={"account_id": account_id})
    assert listed_again.json()["entries"][0]["splits"] == [{"category": "Groceries", "amount": "18.00"}]
    assert len(listed_again.json()["entries"]) == 1


def test_batch_refuses_cleared_v1_twin_and_keeps_planned_v1_importable(
    client: TestClient, db: Engine
) -> None:
    """NMR-428 stretch: do not re-double cleared v1 history with a new boa key."""
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source, import_key, client_id
                )
                VALUES
                    (:account_id, 1600.00, '2026-08-07', 'CO ID:XXXXX00111', 'cleared',
                     'import', 'v1-migrate', 'v1-cleared'),
                    (:account_id, -800.00, '2026-08-20', 'Rent', 'planned',
                     'import', 'v1-migrate', 'v1-planned')
                """
            ),
            {"account_id": account_id},
        )
    overlap = client.post(
        "/api/ledger/batch",
        headers=headers,
        json=_batch(
            account_id,
            [
                {
                    "client_id": "demo-aug",
                    "payee": "CO ID:DEMO0001111",
                    "amount": "1600.00",
                    "occurred_on": "2026-08-07",
                }
            ],
            import_key="demo-checking-2024-01-to-2024-12",
        ),
    )
    assert overlap.status_code == 409, overlap.text
    detail = overlap.json()["detail"]
    assert "v1" in str(detail).lower()
    listed = client.get("/api/ledger", headers=headers, params={"account_id": account_id, "limit": 50})
    assert len(listed.json()["entries"]) == 2

    planned_ok = client.post(
        "/api/ledger/batch",
        headers=headers,
        json=_batch(
            account_id,
            [
                {
                    "client_id": "demo-rent",
                    "payee": "Harbor Flats",
                    "amount": "-800.00",
                    "occurred_on": "2026-08-20",
                }
            ],
            import_key="demo-checking-2026-08-20",
        ),
    )
    assert planned_ok.status_code == 200, planned_ok.text
    assert len(planned_ok.json()["created"]) == 1
