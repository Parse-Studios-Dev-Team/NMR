"""NMR-430: first_ledger_month is MIN(occurred_on) as YYYY-MM. Empty account is null."""

from datetime import date

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _seed_account(engine: Engine, name: str = "Checking") -> int:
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
    return account_id


def _insert_ledger(engine: Engine, account_id: int, occurred_on: date) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source
                )
                VALUES (
                    :account_id, '-10.00', :occurred_on, 'seed', 'cleared', 'manual'
                )
                """
            ),
            {"account_id": account_id, "occurred_on": occurred_on},
        )


def test_first_ledger_month_is_null_when_account_has_no_rows(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)

    listed = client.get("/api/accounts", headers=headers)
    assert listed.status_code == 200, listed.text
    row = next(item for item in listed.json()["accounts"] if item["id"] == account_id)
    assert row["first_ledger_month"] is None

    one = client.get(f"/api/accounts/{account_id}", headers=headers)
    assert one.status_code == 200, one.text
    assert one.json()["first_ledger_month"] is None


def test_first_ledger_month_is_earliest_occurred_on_month(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    _insert_ledger(db, account_id, date(2025, 3, 15))
    _insert_ledger(db, account_id, date(2025, 1, 8))
    headers = _admin_headers(client)

    listed = client.get("/api/accounts", headers=headers)
    assert listed.status_code == 200, listed.text
    row = next(item for item in listed.json()["accounts"] if item["id"] == account_id)
    assert row["first_ledger_month"] == "2025-01"

    one = client.get(f"/api/accounts/{account_id}", headers=headers)
    assert one.status_code == 200, one.text
    assert one.json()["first_ledger_month"] == "2025-01"
