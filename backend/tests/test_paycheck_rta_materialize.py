"""NMR-435: biweekly Fridays and twice-monthly Acme Payroll both mint their paydays.

NMR-407 capped every inflow to one leftover per month so a 14-day step
could not jump Ready to assign. Yearbook months then booked half a month
of pay. Biweekly income keeps every Friday. Two monthly templates with
the same payee (15th + last day) both stay.
"""

from datetime import date, timedelta
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from tests.test_budget_month_lifecycle import _assign_category, _close_month
from tests.projection_apply import confirmed_apply
from tests.test_envelopes import _admin_headers, _envelopes, _seed_account


TODAY = date(2026, 9, 17)
OCTOBER = "2026-10"
OCT_15 = date(2026, 10, 15)
OCT_29 = date(2026, 10, 29)
OCT_31 = date(2026, 10, 31)
NOV_12 = date(2026, 11, 12)


def _freeze_today(monkeypatch, day: date) -> None:
    monkeypatch.setattr("app.domain.balance.business_today", lambda: day)
    monkeypatch.setattr("app.domain.budget_math.business_today", lambda: day)
    monkeypatch.setattr("app.domain.scheduled.business_today", lambda: day)
    monkeypatch.setattr("app.domain.projection.business_today", lambda: day)


def _planned_paycheck_dates(engine: Engine, account_id: int, payee: str = "Paycheck") -> list[str]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT occurred_on::text
                FROM ledger_entries
                WHERE account_id = :account_id
                  AND payee = :payee
                  AND status = 'planned'
                ORDER BY occurred_on, id
                """
            ),
            {"account_id": account_id, "payee": payee},
        ).scalars().all()
    return list(rows)


def _schedule_biweekly_paycheck(client: TestClient, headers: dict[str, str], account_id: int) -> int:
    created = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Paycheck",
            "amount": "3200.00",
            "cadence": "every_2_weeks",
            "next_date": OCT_15.isoformat(),
            "category": "Income",
        },
    )
    assert created.status_code == 200, created.text
    return int(created.json()["id"])


def test_biweekly_paycheck_mints_both_october_fridays(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _freeze_today(monkeypatch, TODAY)
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    scheduled_id = _schedule_biweekly_paycheck(client, headers, account_id)

    applied = confirmed_apply(
        client,
        headers,
        {"account_id": account_id, "to": (TODAY + timedelta(days=90)).isoformat()},
    )
    assert applied.status_code == 200, applied.text
    year = client.get(
        "/api/projection",
        headers=headers,
        params={"account_id": account_id, "to": "2026-12-31"},
    )
    assert year.status_code == 200, year.text
    dates = _planned_paycheck_dates(db, account_id)
    assert OCT_15.isoformat() in dates
    assert OCT_29.isoformat() in dates
    assert NOV_12.isoformat() in dates

    october = _envelopes(client, headers, account_id, OCTOBER)
    assert Decimal(str(october["month_income"])) == Decimal("6400.00")
    _assign_category(client, headers, account_id, OCTOBER, "Housing", "1650.00")
    after_housing = _envelopes(client, headers, account_id, OCTOBER)
    assert Decimal(str(after_housing["month_income"])) == Decimal("6400.00")
    assert Decimal(str(after_housing["ready_to_assign"])) == Decimal("4750.00")
    _assign_category(client, headers, account_id, OCTOBER, "Housing", "900.00")
    after_trim = _envelopes(client, headers, account_id, OCTOBER)
    assert Decimal(str(after_trim["month_income"])) == Decimal("6400.00")
    assert Decimal(str(after_trim["ready_to_assign"])) == Decimal("5500.00")

    listed = client.get("/api/scheduled", headers=headers, params={"account_id": account_id})
    assert listed.status_code == 200, listed.text
    paycheck = next(row for row in listed.json()["scheduled"] if row["id"] == scheduled_id)
    assert paycheck["next_date"] == OCT_15.isoformat()


def test_materialize_keeps_second_same_month_planned_paycheck(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _freeze_today(monkeypatch, TODAY)
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    scheduled_id = _schedule_biweekly_paycheck(client, headers, account_id)
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source, scheduled_id
                )
                VALUES (
                    :account_id, 3200.00, :occurred_on, 'Paycheck', 'planned', 'manual',
                    :scheduled_id
                )
                """
            ),
            {
                "account_id": account_id,
                "occurred_on": OCT_29,
                "scheduled_id": scheduled_id,
            },
        )
    assert OCT_29.isoformat() in _planned_paycheck_dates(db, account_id)

    _assign_category(client, headers, account_id, "2026-09", "Housing", "1650.00")
    _close_month(client, headers, account_id, "2026-09")
    refresh = client.get("/api/scheduled", headers=headers, params={"account_id": account_id})
    assert refresh.status_code == 200, refresh.text
    dates = _planned_paycheck_dates(db, account_id)
    assert OCT_15.isoformat() in dates
    assert OCT_29.isoformat() in dates
    october = _envelopes(client, headers, account_id, OCTOBER)
    assert Decimal(str(october["month_income"])) == Decimal("6400.00")


def test_two_monthly_same_payee_keep_fifteenth_and_last_day(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _freeze_today(monkeypatch, TODAY)
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    fifteenth = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Acme Demo Payroll",
            "amount": "1800.00",
            "cadence": "monthly",
            "next_date": OCT_15.isoformat(),
            "category": "Income",
        },
    )
    last_day = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Acme Demo Payroll",
            "amount": "1800.00",
            "cadence": "monthly",
            "next_date": OCT_31.isoformat(),
            "category": "Income",
        },
    )
    assert fifteenth.status_code == 200, fifteenth.text
    assert last_day.status_code == 200, last_day.text

    applied = confirmed_apply(
        client,
        headers,
        {"account_id": account_id, "to": "2026-11-30"},
    )
    assert applied.status_code == 200, applied.text
    year = client.get(
        "/api/projection",
        headers=headers,
        params={"account_id": account_id, "to": "2026-11-30"},
    )
    assert year.status_code == 200, year.text
    refresh = client.get("/api/scheduled", headers=headers, params={"account_id": account_id})
    assert refresh.status_code == 200, refresh.text
    dates = _planned_paycheck_dates(db, account_id, "Acme Demo Payroll")
    assert OCT_15.isoformat() in dates
    assert OCT_31.isoformat() in dates
    october = _envelopes(client, headers, account_id, OCTOBER)
    assert Decimal(str(october["month_income"])) == Decimal("3600.00")
