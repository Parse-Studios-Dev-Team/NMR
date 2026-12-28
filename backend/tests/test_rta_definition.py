"""Ready to assign counts planned income, and says how much (2026-10-27)."""

from datetime import date
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.domain.budget_math import business_today


def _admin(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login", json={"username": "admin", "password": "AdminPassword123!"}
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_ready_to_assign_counts_planned_income_and_shows_the_split(client: TestClient, db: Engine) -> None:
    today = business_today()
    month_start = date(today.year, today.month, 1)
    month = month_start.strftime("%Y-%m")
    with db.begin() as conn:
        account_id = conn.execute(
            text("INSERT INTO accounts (name, type, active) VALUES ('Fake Checking', 'checking', true) RETURNING id")
        ).scalar_one()
        admin_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        conn.execute(
            text("INSERT INTO user_accounts (user_id, account_id) VALUES (:u, :a)"),
            {"u": admin_id, "a": account_id},
        )
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (account_id, occurred_on, payee, amount, status, source)
                VALUES (:a, :d, 'FAKE PAYCHECK', 1000.00, 'cleared', 'manual'),
                       (:a, :d2, 'FAKE PAYCHECK 2', 500.00, 'planned', 'manual')
                """
            ),
            {"a": account_id, "d": month_start, "d2": date(month_start.year, month_start.month, 28)},
        )
    headers = _admin(client)

    summary = client.get(f"/api/accounts/{account_id}/month-summary", headers=headers, params={"month": month})
    assert summary.status_code == 200, summary.text
    body = summary.json()
    assert body["ready_to_assign"] == "1500.00"
    assert body["ready_to_assign_parts"] == {
        "from_last_month": "0.00",
        "cleared_income": "1000.00",
        "planned_income": "500.00",
        "assigned_and_adjustments": "0.00",
    }
    assert body["ready_to_assign_without_planned_income"] == "1000.00"

    budget = client.get("/api/envelopes", headers=headers, params={"account_id": account_id, "month": month})
    assert budget.status_code == 200, budget.text
    assert Decimal(budget.json()["ready_to_assign"]) == Decimal(body["ready_to_assign"])
    assert budget.json()["planned_income_in_ready_to_assign"] == "500.00"
