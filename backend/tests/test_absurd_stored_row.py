"""A row written past the amount cap must not take the book pages down."""

from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from tests.test_statements import _admin_headers, _seed_account


def test_absurd_stored_amount_still_loads_home_register_cash_flow_and_bills(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    absurd = Decimal("99999999999.99")
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, posted_on, payee, status, source
                )
                VALUES (
                    :account_id, :amount, '2026-08-02', '2026-08-02',
                    'Absurd stored row', 'cleared', 'manual'
                )
                """
            ),
            {"account_id": account_id, "amount": absurd},
        )
        conn.execute(
            text(
                """
                INSERT INTO scheduled (
                    account_id, payee, amount, cadence, day_of_month, next_date, active
                )
                VALUES (
                    :account_id, 'Absurd stored template', :amount, 'monthly', 2, '2026-08-02', true
                )
                """
            ),
            {"account_id": account_id, "amount": absurd},
        )
        debt_id = conn.execute(
            text(
                """
                INSERT INTO debts (
                    name, type, current_balance, original_balance, minimum_payment, due_day, status
                )
                VALUES (
                    'Absurd stored debt', 'loan', :amount, :amount, 12.34, 2, 'active'
                )
                RETURNING id
                """
            ),
            {"amount": absurd},
        ).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO user_debts (user_id, debt_id)
                SELECT id, :debt_id FROM users WHERE username = 'admin'
                """
            ),
            {"debt_id": debt_id},
        )
        category_id = conn.execute(
            text("INSERT INTO categories (name) VALUES ('Absurd envelope') RETURNING id")
        ).scalar_one()
        month_id = conn.execute(
            text(
                """
                INSERT INTO budget_months (account_id, month)
                VALUES (:account_id, '2026-08-01')
                RETURNING id
                """
            ),
            {"account_id": account_id},
        ).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO budget_envelopes (budget_month_id, category_id, assigned)
                VALUES (:month_id, :category_id, :amount)
                """
            ),
            {"month_id": month_id, "category_id": category_id, "amount": absurd},
        )
    checks = [
        ("/api/accounts/" + str(account_id) + "/balance", {"as_of": "2026-08-02"}),
        ("/api/ledger", {"account_id": account_id, "limit": 50}),
        (
            "/api/projection",
            {"account_id": account_id, "from": "2026-08-01", "to": "2026-08-31"},
        ),
        ("/api/runway", {"account_id": account_id, "horizon_days": 45, "step": "week"}),
        ("/api/envelopes", {"account_id": account_id, "month": "2026-08"}),
        ("/api/scheduled", {"account_id": account_id}),
        ("/api/debts", {"view": "active"}),
    ]
    for path, params in checks:
        response = client.get(path, headers=headers, params=params)
        assert response.status_code == 200, (path, response.text)
