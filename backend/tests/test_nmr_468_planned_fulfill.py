"""NMR-468: one shared payee word must not fulfill, and import must not sweep."""

from datetime import date, timedelta
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.domain.balance import business_today
from app.domain.scheduled import payees_agree, planned_matches_cleared
from tests.projection_apply import confirmed_apply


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
                VALUES ('Personal checking', 'checking', true)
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
                VALUES (:account_id, '2026-08-01', '5000.00')
                """
            ),
            {"account_id": account_id},
        )
    return int(account_id)


def _admin_id(engine: Engine) -> int:
    with engine.connect() as conn:
        return int(conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one())


def test_one_shared_payee_word_is_not_a_match() -> None:
    assert not payees_agree("Device Plan North", "Warranty Plan South")
    assert not payees_agree("Device Plan East", "Warranty Plan West")
    assert not payees_agree("Device Plan North", "Warranty Plan West")
    day = date(2026, 9, 26)
    amount = Decimal("-10.00")
    assert not planned_matches_cleared(
        amount,
        day,
        "Device Plan North",
        amount,
        day,
        "Warranty Plan South",
        bank_payee_alias="Sam",
        alias_shared=True,
    )
    assert not planned_matches_cleared(
        amount,
        day,
        "Device Plan East",
        amount,
        day,
        "Warranty Plan West",
        planned_scheduled_id=57,
        cleared_scheduled_id=55,
        bank_payee_alias="Sam",
    )


def test_same_schedule_id_matches_inside_amount_and_date_window() -> None:
    day = date(2026, 9, 26)
    amount = Decimal("-10.00")
    assert planned_matches_cleared(
        amount,
        day,
        "Device Plan North",
        amount,
        day,
        "Warranty Plan South",
        planned_scheduled_id=55,
        cleared_scheduled_id=55,
    )
    assert planned_matches_cleared(
        amount,
        day,
        "Device Plan North",
        amount,
        day,
        "Device Plan North",
    )
    assert not planned_matches_cleared(
        amount,
        day,
        "Device Plan North",
        amount,
        day + timedelta(days=10),
        "Device Plan North",
        planned_scheduled_id=55,
        cleared_scheduled_id=55,
    )


def test_transfer_batch_does_not_delete_unrelated_device_plan_planned(
    client: TestClient, db: Engine
) -> None:
    """A transfer batch must not delete unrelated subscription rows."""
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    today = business_today()
    with db.begin() as conn:
        alex_schedule = conn.execute(
            text(
                """
                INSERT INTO scheduled (
                    account_id, payee, amount, cadence, day_of_month, next_date,
                    active, is_estimate, bank_payee_alias
                )
                VALUES (
                    :account_id, 'Device Plan North', -10.00, 'monthly', :day, :today,
                    true, false, 'Sam'
                )
                RETURNING id
                """
            ),
            {"account_id": account_id, "day": today.day, "today": today},
        ).scalar_one()
        jordan_schedule = conn.execute(
            text(
                """
                INSERT INTO scheduled (
                    account_id, payee, amount, cadence, day_of_month, next_date,
                    active, is_estimate, bank_payee_alias
                )
                VALUES (
                    :account_id, 'Device Plan East', -10.00, 'monthly', :day, :today,
                    true, false, 'Sam'
                )
                RETURNING id
                """
            ),
            {"account_id": account_id, "day": today.day, "today": today},
        ).scalar_one()
        planned_ids = []
        for schedule_id, payee in (
            (alex_schedule, "Device Plan North"),
            (jordan_schedule, "Device Plan East"),
        ):
            planned_ids.append(
                conn.execute(
                    text(
                        """
                        INSERT INTO ledger_entries (
                            account_id, amount, occurred_on, payee, status, source, scheduled_id
                        )
                        VALUES (
                            :account_id, -10.00, :occurred_on, :payee, 'planned', 'manual',
                            :scheduled_id
                        )
                        RETURNING id
                        """
                    ),
                    {
                        "account_id": account_id,
                        "occurred_on": today,
                        "payee": payee,
                        "scheduled_id": schedule_id,
                    },
                ).scalar_one()
            )
        for payee, client_id in (
            ("Warranty Plan South", "device-plan-sam"),
            ("Warranty Plan West", "device-plan-riley"),
        ):
            conn.execute(
                text(
                    """
                    INSERT INTO ledger_entries (
                        account_id, amount, occurred_on, payee, status, source, import_key, client_id
                    )
                    VALUES (
                        :account_id, -10.00, :occurred_on, :payee, 'cleared', 'manual',
                        'manual-device-plan', :client_id
                    )
                    """
                ),
                {
                    "account_id": account_id,
                    "occurred_on": today,
                    "payee": payee,
                    "client_id": client_id,
                },
            )

    response = client.post(
        "/api/ledger/batch",
        headers=headers,
        json={
            "account_id": account_id,
            "import_key": "transfers-2026-09-26",
            "default_status": "planned",
            "entries": [
                {
                    "client_id": "xfer-1",
                    "payee": "Transfer",
                    "amount": "-100.00",
                    "occurred_on": today.isoformat(),
                },
                {
                    "client_id": "xfer-2",
                    "payee": "Transfer",
                    "amount": "-40.00",
                    "occurred_on": today.isoformat(),
                },
            ],
        },
    )
    assert response.status_code == 200, response.text
    listed = client.get("/api/ledger", headers=headers, params={"account_id": account_id})
    assert listed.status_code == 200, listed.text
    entries = listed.json()["entries"]
    surviving = {row["id"] for row in entries}
    assert planned_ids[0] in surviving
    assert planned_ids[1] in surviving
    planned_payees = {row["payee"] for row in entries if row["status"] == "planned"}
    assert "Device Plan North" in planned_payees
    assert "Device Plan East" in planned_payees
    assert Decimal(response.json()["snapshot"]["projected"]) == Decimal("4820.00")

    swept = confirmed_apply(client, headers, {"account_id": account_id})
    assert swept.status_code == 200, swept.text
    after = client.get("/api/ledger", headers=headers, params={"account_id": account_id})
    still = {row["id"] for row in after.json()["entries"]}
    assert planned_ids[0] in still
    assert planned_ids[1] in still


def test_same_schedule_fulfill_writes_audit(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    today = business_today()
    created = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Device Plan North",
            "amount": "-10.00",
            "cadence": "monthly",
            "next_date": today.isoformat(),
        },
    )
    assert created.status_code == 200, created.text
    scheduled_id = created.json()["id"]
    listed = client.get(
        "/api/ledger",
        headers=headers,
        params={"account_id": account_id, "status": "planned", "payee": "Device Plan North"},
    )
    planned = [row for row in listed.json()["entries"] if row["occurred_on"] == today.isoformat()]
    assert planned
    planned_id = planned[0]["id"]
    with db.connect() as conn:
        planned_schedule = conn.execute(
            text("SELECT scheduled_id FROM ledger_entries WHERE id = :id"),
            {"id": planned_id},
        ).scalar_one()
    assert planned_schedule == scheduled_id

    imported = client.post(
        "/api/ledger/batch",
        headers=headers,
        json={
            "account_id": account_id,
            "import_key": "nmr-468-device-plan-alex",
            "default_status": "cleared",
            "entries": [
                {
                    "client_id": "device-plan-alex-cleared",
                    "payee": "Device Plan North",
                    "amount": "-10.00",
                    "occurred_on": today.isoformat(),
                }
            ],
        },
    )
    assert imported.status_code == 200, imported.text
    cleared_id = imported.json()["created"][0]["id"]
    remaining = client.get("/api/ledger", headers=headers, params={"account_id": account_id})
    remaining_ids = {row["id"] for row in remaining.json()["entries"]}
    assert planned_id not in remaining_ids
    assert cleared_id in remaining_ids

    with db.connect() as conn:
        audit = conn.execute(
            text(
                """
                SELECT user_id, action, entity, entity_id, payload
                FROM audit_log
                WHERE entity = 'ledger_entry'
                  AND entity_id = :entity_id
                  AND action = 'delete'
                """
            ),
            {"entity_id": planned_id},
        ).mappings().one()
    payload = audit["payload"]
    assert audit["user_id"] == _admin_id(db)
    assert payload["actor"] == _admin_id(db)
    assert payload["payee"] == "Device Plan North"
    assert Decimal(payload["amount"]) == Decimal("-10.00")
    assert payload["account_id"] == account_id
    assert payload["reason"] == "fulfilled"
    assert payload["matched_entry_id"] == cleared_id
    assert payload["batch_id"] == "nmr-468-device-plan-alex"
