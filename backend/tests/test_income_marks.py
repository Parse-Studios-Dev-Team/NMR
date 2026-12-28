"""Salary and Direct deposit are payroll, on a new schedule and on a stored one."""

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.schema import apply_schema
from tests.test_statements import _admin_headers, _seed_account


def test_salary_and_direct_deposit_suggest_payroll(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    cases = [
        ("Salary", None),
        ("Acme", "Salary"),
        ("Direct deposit", None),
        ("Acme", "Direct deposit"),
    ]
    for payee, category in cases:
        payload = {
            "account_id": account_id,
            "payee": payee,
            "amount": "2000.00",
            "cadence": "monthly",
            "next_date": "2026-09-15",
        }
        if category:
            payload["category"] = category
        created = client.post("/api/scheduled", headers=headers, json=payload)
        assert created.status_code == 200, created.text
        assert created.json()["income_type"] == "payroll", (payee, category, created.text)

    side = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Side gig",
            "amount": "15.00",
            "cadence": "monthly",
            "next_date": "2026-09-20",
        },
    )
    assert side.status_code == 200, side.text
    assert side.json()["income_type"] == "other"


def _income_types(db: Engine, account_id: int) -> dict[str, str | None]:
    with db.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT payee, income_type
                FROM scheduled
                WHERE account_id = :account_id
                ORDER BY id
                """
            ),
            {"account_id": account_id},
        ).mappings().all()
    return {row["payee"]: row["income_type"] for row in rows}


def test_unclassified_salary_backfills_once_and_a_later_other_stays(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    with db.begin() as conn:
        conn.execute(
            text("DELETE FROM schema_flags WHERE name = 'salary_direct_deposit_payroll_backfill'")
        )
        deposit_category = conn.execute(
            text("INSERT INTO categories (name) VALUES ('Direct deposit') RETURNING id")
        ).scalar_one()
        salary_category = conn.execute(
            text("INSERT INTO categories (name) VALUES ('Salary') RETURNING id")
        ).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO scheduled (account_id, payee, category_id, amount, cadence, active, income_type)
                VALUES
                    (:account_id, 'Salary', NULL, 2000.00, 'monthly', true, 'other'),
                    (:account_id, 'Acme', :deposit_category, 2000.00, 'monthly', true, NULL),
                    (:account_id, 'Salary share', :salary_category, 1200.00, 'monthly', true, 'shared_bill'),
                    (:account_id, 'Side gig', NULL, 15.00, 'monthly', true, 'other')
                """
            ),
            {
                "account_id": account_id,
                "deposit_category": deposit_category,
                "salary_category": salary_category,
            },
        )
    apply_schema(db)
    kinds = _income_types(db, account_id)
    assert kinds["Salary"] == "payroll"
    assert kinds["Acme"] == "payroll"
    assert kinds["Salary share"] == "shared_bill"
    assert kinds["Side gig"] == "other"

    with db.begin() as conn:
        conn.execute(
            text(
                """
                UPDATE scheduled
                SET income_type = 'other'
                WHERE account_id = :account_id AND payee = 'Salary'
                """
            ),
            {"account_id": account_id},
        )
    apply_schema(db)
    again = _income_types(db, account_id)
    assert again["Salary"] == "other"
    assert again["Acme"] == "payroll"
    assert again["Salary share"] == "shared_bill"
    assert again["Side gig"] == "other"
