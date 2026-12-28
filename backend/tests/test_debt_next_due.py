"""NMR-467: Next due rolls forward once the cycle is paid or its due date has passed."""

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


def _seed_owned_account(engine: Engine) -> int:
    with engine.begin() as conn:
        account_id = conn.execute(
            text(
                """
                INSERT INTO accounts (name, type, active)
                VALUES ('Personal Checking', 'checking', true)
                RETURNING id
                """
            )
        ).scalar_one()
        user_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        conn.execute(
            text("INSERT INTO user_accounts (user_id, account_id) VALUES (:user_id, :account_id)"),
            {"user_id": user_id, "account_id": account_id},
        )
    return account_id


def _chase_payload(account_id: int, **overrides: object) -> dict[str, object]:
    body: dict[str, object] = {
        "name": "Chase Sapphire",
        "type": "credit_card",
        "current_balance": "4120.00",
        "apr": "21.99",
        "minimum_payment": "95.00",
        "due_day": 15,
        "funding_account_id": account_id,
    }
    body.update(overrides)
    return body


def _freeze_today(monkeypatch, day: date) -> None:
    monkeypatch.setattr("app.domain.balance.business_today", lambda: day)
    monkeypatch.setattr("app.domain.scheduled.business_today", lambda: day)
    monkeypatch.setattr("app.domain.debt_schedule.business_today", lambda: day)
    monkeypatch.setattr("app.domain.debts.business_today", lambda: day)


def _pay(client: TestClient, headers: dict[str, str], debt_id: int, account_id: int, amount: str, occurred_on: str) -> None:
    paid = client.post(
        f"/api/debts/{debt_id}/payments",
        headers=headers,
        json={"amount": amount, "account_id": account_id, "occurred_on": occurred_on, "idempotency_key": occurred_on},
    )
    assert paid.status_code == 200, paid.text


def test_next_due_rolls_to_next_month_when_due_day_passed_and_min_is_paid(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _freeze_today(monkeypatch, date(2026, 9, 25))
    account_id = _seed_owned_account(db)
    headers = _admin_headers(client)
    created = client.post("/api/debts", headers=headers, json=_chase_payload(account_id))
    assert created.status_code == 200, created.text
    debt_id = created.json()["id"]
    _pay(client, headers, debt_id, account_id, "95.00", "2026-09-01")

    fetched = client.get(f"/api/debts/{debt_id}", headers=headers)
    assert fetched.status_code == 200, fetched.text
    body = fetched.json()
    assert body["schedule_status"] == "on_track"
    assert body["minimum_covered"] is True
    assert body["next_due_on"] == "2026-10-15"

    listed = client.get("/api/debts", headers=headers)
    assert listed.json()["debts"][0]["next_due_on"] == "2026-10-15"


def test_next_due_stays_on_missed_cycle_when_behind(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _freeze_today(monkeypatch, date(2026, 9, 25))
    account_id = _seed_owned_account(db)
    headers = _admin_headers(client)
    created = client.post("/api/debts", headers=headers, json=_chase_payload(account_id))
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["schedule_status"] == "behind"
    assert body["minimum_covered"] is False
    assert body["next_due_on"] == "2026-09-15"


def test_next_due_rolls_when_min_is_paid_before_the_due_day(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _freeze_today(monkeypatch, date(2026, 9, 10))
    account_id = _seed_owned_account(db)
    headers = _admin_headers(client)
    created = client.post("/api/debts", headers=headers, json=_chase_payload(account_id))
    debt_id = created.json()["id"]
    assert created.json()["next_due_on"] == "2026-09-15"
    _pay(client, headers, debt_id, account_id, "95.00", "2026-09-02")

    fetched = client.get(f"/api/debts/{debt_id}", headers=headers)
    assert fetched.json()["schedule_status"] == "on_track"
    assert fetched.json()["next_due_on"] == "2026-10-15"


def test_partial_min_does_not_roll_next_due(client: TestClient, db: Engine, monkeypatch) -> None:
    _freeze_today(monkeypatch, date(2026, 9, 10))
    account_id = _seed_owned_account(db)
    headers = _admin_headers(client)
    created = client.post("/api/debts", headers=headers, json=_chase_payload(account_id))
    debt_id = created.json()["id"]
    _pay(client, headers, debt_id, account_id, "10.00", "2026-09-02")

    fetched = client.get(f"/api/debts/{debt_id}", headers=headers)
    assert fetched.json()["minimum_covered"] is False
    assert fetched.json()["next_due_on"] == "2026-09-15"


def test_upcoming_first_due_does_not_roll_from_an_earlier_month_payment(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _freeze_today(monkeypatch, date(2026, 9, 25))
    account_id = _seed_owned_account(db)
    headers = _admin_headers(client)
    created = client.post(
        "/api/debts",
        headers=headers,
        json=_chase_payload(account_id, due_day=9, first_due_on="2026-10-09"),
    )
    assert created.status_code == 200, created.text
    debt_id = created.json()["id"]
    _pay(client, headers, debt_id, account_id, "95.00", "2026-09-01")

    fetched = client.get(f"/api/debts/{debt_id}", headers=headers)
    assert fetched.json()["schedule_status"] == "on_track"
    assert fetched.json()["next_due_on"] == "2026-10-09"


def test_next_due_clamps_month_end_and_rolls_december_into_january() -> None:
    from app.domain.debt_schedule import next_due_on

    assert next_due_on(31, date(2026, 9, 25), minimum_covered=False) == date(2026, 9, 30)
    assert next_due_on(31, date(2026, 4, 30), minimum_covered=False) == date(2026, 4, 30)
    assert next_due_on(31, date(2026, 4, 30), minimum_covered=True) == date(2026, 5, 31)
    assert next_due_on(31, date(2026, 1, 31), minimum_covered=True) == date(2026, 2, 28)
    assert next_due_on(31, date(2024, 1, 31), minimum_covered=True) == date(2024, 2, 29)
    assert next_due_on(15, date(2026, 12, 25), minimum_covered=True) == date(2027, 1, 15)
    assert next_due_on(31, date(2026, 12, 31), minimum_covered=True) == date(2027, 1, 31)
    assert next_due_on(15, date(2026, 12, 25), minimum_covered=False, on_track=False) == date(2026, 12, 15)
    assert next_due_on(
        15,
        date(2026, 12, 25),
        minimum_covered=False,
        on_track=True,
    ) == date(2027, 1, 15)
    assert next_due_on(
        9,
        date(2026, 10, 1),
        first_due=date(2026, 10, 9),
        minimum_covered=True,
    ) == date(2026, 11, 9)
    assert next_due_on(
        9,
        date(2026, 9, 25),
        first_due=date(2026, 10, 9),
        minimum_covered=True,
    ) == date(2026, 10, 9)
