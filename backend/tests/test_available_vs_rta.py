"""NMR-303 / NMR-432: Available and Ready to Assign are different piles.

Walkthrough-shaped books (Home showed $500.00 next to $9,500.00):
month income including a future planned paycheck feeds RTA. That paycheck
does not raise available until it posts, but projected (the forecast) counts
it once the day is ahead. Next From last month
copies prior projected cash while that month-end is still ahead (NMR-436).
Inflow "Income" splits do not become envelopes (NMR-300).

Both numbers are correct. They are not the same pile of money.
"""

from datetime import date
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.domain.balance import available, projected
from app.domain.budget_math import ready_to_assign
from tests.test_budget_month_lifecycle import _freeze_business_today

AS_OF = date(2026, 9, 3)
MONTH_START = date(2026, 9, 1)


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
    return account_id


def _post_entry(client: TestClient, headers: dict[str, str], payload: dict) -> None:
    response = client.post("/api/ledger", headers=headers, json=payload)
    assert response.status_code == 200, response.text


def test_walkthrough_available_and_rta_are_both_correct_and_different(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _freeze_business_today(monkeypatch, AS_OF)
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _post_entry(
        client,
        headers,
        {
            "account_id": account_id,
            "amount": "1000.00",
            "occurred_on": "2026-09-01",
            "payee": "Demo Cash In",
            "status": "cleared",
            "splits": [{"category": "Income", "amount": "1000.00"}],
        },
    )
    _post_entry(
        client,
        headers,
        {
            "account_id": account_id,
            "amount": "1500.00",
            "occurred_on": "2026-09-02",
            "payee": "Pat Lee",
            "status": "cleared",
            "splits": [{"category": "Income", "amount": "1500.00"}],
        },
    )
    _post_entry(
        client,
        headers,
        {
            "account_id": account_id,
            "amount": "7000.00",
            "occurred_on": "2026-09-04",
            "payee": "ACME PAYROLL",
            "status": "planned",
            "splits": [{"category": "Income", "amount": "7000.00"}],
        },
    )
    _post_entry(
        client,
        headers,
        {
            "account_id": account_id,
            "amount": "-2000.00",
            "occurred_on": "2026-09-02",
            "payee": "Uncategorized spend",
            "status": "cleared",
        },
    )

    balance = client.get(
        f"/api/accounts/{account_id}/balance",
        headers=headers,
        params={"as_of": AS_OF.isoformat()},
    )
    assert balance.status_code == 200, balance.text
    envelopes = client.get(
        "/api/envelopes",
        headers=headers,
        params={"account_id": account_id, "month": "2026-09"},
    )
    assert envelopes.status_code == 200, envelopes.text

    with db.connect() as conn:
        domain_available = available(conn, account_id, AS_OF, today=AS_OF)
        domain_rta = ready_to_assign(conn, account_id, MONTH_START)

    assert domain_available == Decimal("500.00")
    assert domain_rta == Decimal("9500.00")
    assert Decimal(str(balance.json()["available"])) == domain_available
    assert Decimal(str(envelopes.json()["ready_to_assign"])) == domain_rta
    assert envelopes.json()["envelopes"] == []
    assert domain_available != domain_rta
    october = client.get(
        "/api/envelopes",
        headers=headers,
        params={"account_id": account_id, "month": "2026-10"},
    )
    assert october.status_code == 200, october.text
    month_end = date(2026, 9, 30)
    with db.connect() as conn:
        september_end_projected = projected(conn, account_id, month_end, today=AS_OF)
    assert Decimal(str(october.json()["from_last_month"])) == september_end_projected
    assert september_end_projected == Decimal("7500.00")
