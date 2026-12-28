"""NMR-296: assign_envelope overwrites assigned and appends history."""

from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.auth.password import hash_password
from tests.test_envelopes import _admin_headers, _assign, _envelopes, _income, _seed_account


def _history(
    client: TestClient,
    headers: dict[str, str],
    account_id: int,
    month: str,
    category: str | None = None,
) -> dict:
    params: dict[str, str | int] = {"account_id": account_id, "month": month}
    if category is not None:
        params["category"] = category
    response = client.get("/api/envelopes/history", headers=headers, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def test_assign_overwrite_appends_history(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income(client, headers, account_id, "2026-08-01")
    _assign(client, headers, account_id, "2026-08", "800.00")
    _assign(client, headers, account_id, "2026-08", "1400.00")

    body = _envelopes(client, headers, account_id, "2026-08")
    groceries = next(row for row in body["envelopes"] if row["category"] == "Groceries")
    assert Decimal(str(groceries["assigned"])) == Decimal("1400.00")
    assert Decimal(str(groceries["originally_budgeted"])) == Decimal("800.00")
    assert Decimal(str(groceries["added_mid_month"])) == Decimal("600.00")

    with db.connect() as conn:
        envelope_count = conn.execute(
            text(
                """
                SELECT COUNT(*)
                FROM budget_envelopes e
                INNER JOIN budget_months m ON m.id = e.budget_month_id
                INNER JOIN categories c ON c.id = e.category_id
                WHERE m.account_id = :account_id AND m.month = '2026-08-01'
                  AND c.name = 'Groceries'
                """
            ),
            {"account_id": account_id},
        ).scalar_one()
        assert envelope_count == 1
        current = conn.execute(
            text(
                """
                SELECT e.assigned
                FROM budget_envelopes e
                INNER JOIN budget_months m ON m.id = e.budget_month_id
                INNER JOIN categories c ON c.id = e.category_id
                WHERE m.account_id = :account_id AND m.month = '2026-08-01'
                  AND c.name = 'Groceries'
                """
            ),
            {"account_id": account_id},
        ).scalar_one()
        assert Decimal(str(current)) == Decimal("1400.00")

    listed = _history(client, headers, account_id, "2026-08", "Groceries")
    assert listed["account_id"] == account_id
    assert listed["month"] == "2026-08"
    rows = listed["history"]
    assert len(rows) == 2
    assert Decimal(str(rows[0]["previous_assigned"])) == Decimal("0")
    assert Decimal(str(rows[0]["new_assigned"])) == Decimal("800.00")
    assert rows[0]["category"] == "Groceries"
    assert rows[0]["account_id"] == account_id
    assert rows[0]["month"] == "2026-08"
    assert rows[0]["changed_by"] == "admin"
    assert rows[0]["changed_at"]
    assert Decimal(str(rows[1]["previous_assigned"])) == Decimal("800.00")
    assert Decimal(str(rows[1]["new_assigned"])) == Decimal("1400.00")
    assert rows[1]["changed_by"] == "admin"
    assert rows[0]["id"] < rows[1]["id"]


def test_same_assigned_does_not_append_history(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income(client, headers, account_id, "2026-08-01")
    _assign(client, headers, account_id, "2026-08", "800.00")
    _assign(client, headers, account_id, "2026-08", "800.00")
    listed = _history(client, headers, account_id, "2026-08")
    assert len(listed["history"]) == 1
    assert Decimal(str(listed["history"][0]["new_assigned"])) == Decimal("800.00")


def test_assignment_history_idor(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _assign(client, headers, account_id, "2026-08", "800.00")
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
    listed = client.get(
        "/api/envelopes/history",
        headers=stranger,
        params={"account_id": account_id, "month": "2026-08"},
    )
    assert listed.status_code == 403
