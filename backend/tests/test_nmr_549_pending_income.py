"""NMR-549: a processing credit is available. Posting does not count it twice.

A future planned credit that is not processing stays out of available until it posts. Due planned income counts.
Pending debits still count. Synthetic amounts only.
"""

from __future__ import annotations

import os
from datetime import date, timedelta
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.domain.balance import business_today, forecast_counts, unposted_counts
from app.domain.safe_to_assign import held_for_next_rent
from client import NmrHttpClient
from tools import forward_runway


def test_flagged_and_stale_processing_credits_count_and_plain_credits_do_not(monkeypatch) -> None:
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-for-testing-only-minimum-32-chars")
    monkeypatch.setenv("DATABASE_URL", os.environ["TEST_DATABASE_URL"])
    today = date(2026, 11, 13)
    flagged = {
        "amount": Decimal("500.00"),
        "status": "planned",
        "source": "manual",
        "posted_on": None,
        "import_key": None,
        "processing": True,
        "occurred_on": today,
    }
    old_flagged = {
        **flagged,
        "amount": Decimal("80.00"),
        "occurred_on": today - timedelta(days=20),
    }
    stale_import = {
        "amount": Decimal("800.00"),
        "status": "planned",
        "source": "import",
        "posted_on": None,
        "import_key": "checking-sync",
        "processing_flag": False,
        "occurred_on": today - timedelta(days=20),
    }
    fresh_import = {
        **stale_import,
        "amount": Decimal("15.00"),
        "occurred_on": today,
    }
    plain = {
        "amount": Decimal("200.00"),
        "status": "planned",
        "source": "manual",
        "posted_on": None,
        "import_key": None,
        "processing": False,
        "occurred_on": today,
    }
    pending_debit = {
        "amount": Decimal("-40.00"),
        "status": "planned",
        "source": "manual",
        "posted_on": None,
        "occurred_on": today - timedelta(days=30),
    }
    copied = {
        "amount": Decimal("10.00"),
        "status": "planned",
        "source": "import",
        "posted_on": None,
        "import_key": "v1-migrate",
        "processing": False,
        "occurred_on": today,
    }

    assert unposted_counts(flagged, today) is True
    assert unposted_counts(old_flagged, today) is True
    # An old import with the flag off stays out. That is the stuck-deposit guard.
    assert unposted_counts(stale_import, today) is False
    assert unposted_counts(fresh_import, today) is True
    assert unposted_counts(plain, today) is True
    assert unposted_counts(pending_debit, today) is True
    assert unposted_counts(copied, today) is False
    # Already inside available, so the forecast must not add it again.
    assert forecast_counts(flagged, today) is False
    assert forecast_counts(plain, today) is False
    assert forecast_counts({**flagged, "status": "cleared", "posted_on": today}, today) is False


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _seed_account(engine: Engine, ending: str = "1000.00") -> int:
    period_end = business_today() - timedelta(days=40)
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
                VALUES (:account_id, :period_end, :ending)
                """
            ),
            {"account_id": account_id, "period_end": period_end, "ending": ending},
        )
    return int(account_id)


def _balance(client: TestClient, headers: dict[str, str], account_id: int) -> dict:
    response = client.get(
        f"/api/accounts/{account_id}/balance",
        headers=headers,
        params={"as_of": business_today().isoformat()},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_pending_credits_count_in_available_and_pending_debits_still_do(
    client: TestClient, db: Engine
) -> None:
    """Bank-like available includes processing income and every unposted charge.

    A typed-in paycheck dated today counts once its due date arrives.
    """
    today = business_today()
    account_id = _seed_account(db, ending="1000.00")
    headers = _admin_headers(client)
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source, import_key, client_id
                )
                VALUES (
                    :account_id, 800.00, :occurred_on, 'DEMO PAYROLL ACH',
                    'planned', 'import', 'checking-sync', 'stale-payroll'
                )
                """
            ),
            {"account_id": account_id, "occurred_on": today - timedelta(days=20)},
        )
    flagged = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "500.00",
            "occurred_on": today.isoformat(),
            "payee": "Demo Payroll",
            "status": "planned",
            "processing": True,
        },
    )
    assert flagged.status_code == 200, flagged.text
    plain = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "200.00",
            "occurred_on": today.isoformat(),
            "payee": "Demo Expected Pay",
            "status": "planned",
        },
    )
    assert plain.status_code == 200, plain.text
    debit = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "-40.00",
            "occurred_on": today.isoformat(),
            "payee": "Demo Bill",
            "status": "planned",
        },
    )
    assert debit.status_code == 200, debit.text

    body = _balance(client, headers, account_id)
    # 1000 + 500 flagged + 200 due planned income - 40 debit. The stale import stays out.
    assert Decimal(body["available"]) == Decimal("1660.00")
    assert Decimal(body["projected"]) == Decimal("1660.00")


def test_posting_a_processing_credit_does_not_count_it_twice(
    client: TestClient, db: Engine
) -> None:
    today = business_today()
    account_id = _seed_account(db, ending="1000.00")
    headers = _admin_headers(client)
    created = client.post(
        "/api/ledger/batch",
        headers=headers,
        json={
            "account_id": account_id,
            "import_key": "checking-sync",
            "default_status": "planned",
            "entries": [
                {
                    "client_id": "pending-payroll",
                    "payee": "DEMO PAYROLL",
                    "amount": "400.00",
                    "occurred_on": (today - timedelta(days=20)).isoformat(),
                    "processing": True,
                }
            ],
        },
    )
    assert created.status_code == 200, created.text
    entry_id = created.json()["created"][0]["id"]
    pending = _balance(client, headers, account_id)
    assert Decimal(pending["available"]) == Decimal("1400.00")

    posted = client.post(
        "/api/ledger/batch",
        headers=headers,
        json={
            "account_id": account_id,
            "import_key": "checking-sync",
            "default_status": "cleared",
            "entries": [
                {
                    "client_id": "pending-payroll",
                    "payee": "DEMO PAYROLL",
                    "amount": "400.00",
                    "occurred_on": (today - timedelta(days=20)).isoformat(),
                    "posted_on": today.isoformat(),
                }
            ],
        },
    )
    assert posted.status_code == 200, posted.text
    assert posted.json()["created"] == []
    assert [row["id"] for row in posted.json()["updated"]] == [entry_id]
    cleared = _balance(client, headers, account_id)
    assert Decimal(cleared["available"]) == Decimal("1400.00")
    rows = client.get("/api/ledger", headers=headers, params={"account_id": account_id}).json()["entries"]
    assert len(rows) == 1
    assert rows[0]["status"] == "cleared"
    assert rows[0]["processing"] is False


def test_removed_or_unflagged_processing_credit_drops_out(
    client: TestClient, db: Engine
) -> None:
    today = business_today()
    account_id = _seed_account(db, ending="1000.00")
    headers = _admin_headers(client)
    pending = client.post(
        "/api/ledger/batch",
        headers=headers,
        json={
            "account_id": account_id,
            "import_key": "checking-sync",
            "default_status": "planned",
            "entries": [
                {
                    "client_id": "pending-drop",
                    "payee": "DEMO PAYROLL",
                    "amount": "250.00",
                    "occurred_on": today.isoformat(),
                }
            ],
        },
    )
    assert pending.status_code == 200, pending.text
    flagged = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "100.00",
            "occurred_on": today.isoformat(),
            "payee": "Demo Side Income",
            "status": "planned",
            "processing": True,
        },
    )
    assert flagged.status_code == 200, flagged.text
    flagged_id = flagged.json()["entry"]["id"]
    assert Decimal(_balance(client, headers, account_id)["available"]) == Decimal("1350.00")

    removed = client.post(
        "/api/ledger/batch",
        headers=headers,
        json={
            "account_id": account_id,
            "import_key": "checking-sync",
            "entries": [],
            "removed_pending_ids": ["pending-drop"],
        },
    )
    assert removed.status_code == 200, removed.text
    assert Decimal(_balance(client, headers, account_id)["available"]) == Decimal("1100.00")

    cleared_flag = client.patch(
        f"/api/ledger/{flagged_id}",
        headers=headers,
        json={"processing": False},
    )
    assert cleared_flag.status_code == 200, cleared_flag.text
    # Clearing the flag does not drop due planned income; the date has arrived.
    assert Decimal(_balance(client, headers, account_id)["available"]) == Decimal("1100.00")


def test_pending_credit_lifts_safe_to_assign_hold_low_point_and_runway(
    client: TestClient, db: Engine
) -> None:
    """The credit is spendable: Safe to assign, the rent hold, and the runway use it once."""
    today = business_today()
    account_id = _seed_account(db, ending="100.00")
    headers = _admin_headers(client)
    created = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "400.00",
            "occurred_on": today.isoformat(),
            "payee": "Demo Payroll",
            "status": "planned",
            "processing": True,
        },
    )
    assert created.status_code == 200, created.text
    bill_on = today + timedelta(days=4)
    rent_on = today + timedelta(days=6)
    bill = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "-120.00",
            "occurred_on": bill_on.isoformat(),
            "payee": "Demo Electric",
            "status": "planned",
        },
    )
    assert bill.status_code == 200, bill.text
    scheduled = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Acme Property",
            "amount": "-1.00",
            "cadence": "monthly",
            "next_date": rent_on.isoformat(),
            "category": "Housing",
        },
    )
    assert scheduled.status_code == 200, scheduled.text

    balance = _balance(client, headers, account_id)
    assert Decimal(balance["available"]) == Decimal("500.00")
    assert Decimal(balance["projected"]) == Decimal("500.00")

    month = today.strftime("%Y-%m")
    envelopes = client.get(
        "/api/envelopes",
        headers=headers,
        params={"account_id": account_id, "month": month},
    )
    assert envelopes.status_code == 200, envelopes.text
    body = envelopes.json()
    safe = body["safe_to_assign"]
    # 500 today, 380 after the bill, 379 after rent. Ready is the $100 statement
    # carried in plus the $400 credit, once. The floor holds all of it.
    assert safe["low_point"] == {"date": rent_on.isoformat(), "projected": "379.00"}
    assert safe["floor"] == "1000.00"
    assert safe["amount"] == "0.00"
    assert Decimal(body["ready_to_assign"]) == Decimal("500.00")
    assert Decimal(body["planned_income_in_ready_to_assign"]) == Decimal("400.00")
    assert body["held_for_next_rent"] == held_for_next_rent(
        Decimal(body["ready_to_assign"]),
        Decimal(safe["amount"]),
    )
    assert body["held_for_next_rent"] == "500.00"

    projection = client.get(
        "/api/projection",
        headers=headers,
        params={"account_id": account_id, "to": rent_on.isoformat()},
    )
    assert projection.status_code == 200, projection.text
    assert projection.json()["summary"]["low_point"]["projected"] == "379.00"

    runway = client.get(
        "/api/runway",
        headers=headers,
        params={"account_id": account_id, "horizon_days": 30},
    )
    assert runway.status_code == 200, runway.text
    assert Decimal(runway.json()["starting_balance"]) == Decimal("500.00")
    assert Decimal(runway.json()["low_point"]["projected"]) == Decimal("379.00")


def test_agent_runway_and_safe_to_assign_stay_masked(client: TestClient, db: Engine) -> None:
    today = business_today()
    account_id = _seed_account(db, ending="100.00")
    headers = _admin_headers(client)
    created = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "400.00",
            "occurred_on": today.isoformat(),
            "payee": "Demo Payroll",
            "status": "planned",
            "processing": True,
        },
    )
    assert created.status_code == 200, created.text
    with db.begin() as conn:
        auto_id = conn.execute(text("SELECT id FROM users WHERE is_automation = true")).scalar_one()
        conn.execute(
            text("INSERT INTO user_accounts (user_id, account_id) VALUES (:user_id, :account_id)"),
            {"user_id": auto_id, "account_id": account_id},
        )
    token = client.post(
        "/api/agent/auth",
        json={"agent_secret": "test-agent-shared-secret-32chars"},
    ).json()["access_token"]
    agent_headers = {"Authorization": f"Bearer {token}"}
    month = today.strftime("%Y-%m")
    envelopes = client.get(
        "/api/envelopes",
        headers=agent_headers,
        params={"account_id": account_id, "month": month},
    )
    assert envelopes.status_code == 200, envelopes.text
    body = envelopes.json()
    safe = body["safe_to_assign"]
    assert ".00" not in str(safe["amount"])
    assert ".00" not in body["held_for_next_rent"]
    payday = body["payday"]
    assert ".00" not in str(payday["left_to_assign"])
    assert ".00" not in str(payday["cash_floor"])
    assert ".00" not in str(payday["next_dip"]["projected"])

    masked = forward_runway(NmrHttpClient(http=client, token=token), {"account_id": account_id})
    blob = str(masked)
    assert "400.00" not in blob
    assert "500.00" not in blob
    assert masked.get("starting_balance") != "500.00"
