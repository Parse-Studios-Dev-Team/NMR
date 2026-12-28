"""NMR-494: the Home chart floor stays flat at the opening.

Scheduled floor transfers are transfers out. They do not step the chart line.
The step helpers still cap a series when callers pass transfers in directly.
"""

from datetime import date
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.domain.export_layout import safe_to_spend
from app.domain.floor_line import (
    FloorTransfer,
    Paycheck,
    applied_floor_steps,
    current_pay_period_end,
    floor_is_solid,
    floor_on,
    is_paycheck,
    safe_to_spend_floor_amount,
)

OPENING = Decimal("50.00")
OPENING_ON = date(2026, 10, 1)
CAP = Decimal("1500.00")
STEP = Decimal("500.00")


def _transfer(transfer_id: int, day: date, amount: str = "500.00", status: str = "scheduled") -> FloorTransfer:
    return FloorTransfer(transfer_id, day, Decimal(amount), status)


def _october_steps() -> list[FloorTransfer]:
    return [
        _transfer(1, date(2026, 10, 16)),
        _transfer(2, date(2026, 10, 30)),
        _transfer(3, date(2026, 11, 16)),
        _transfer(4, date(2026, 11, 30)),
    ]


def _biweekly_paychecks(*, october_15_posted: bool) -> list[Paycheck]:
    return [
        Paycheck(date(2026, 9, 17), True),
        Paycheck(date(2026, 10, 1), True),
        Paycheck(date(2026, 10, 15), october_15_posted),
        Paycheck(date(2026, 10, 29), False),
        Paycheck(date(2026, 11, 12), False),
        Paycheck(date(2026, 11, 26), False),
    ]


def test_floor_caps_at_the_checking_threshold_and_later_transfers_do_not_raise_it() -> None:
    steps = applied_floor_steps(OPENING, OPENING_ON, _october_steps(), CAP)
    by_date = {step.day: step for step in steps}
    assert by_date[date(2026, 10, 16)].applied == Decimal("500.00")
    assert by_date[date(2026, 10, 16)].floor == Decimal("550.00")
    assert by_date[date(2026, 10, 30)].applied == Decimal("500.00")
    assert by_date[date(2026, 10, 30)].floor == Decimal("1050.00")
    assert by_date[date(2026, 11, 16)].applied == Decimal("450.00")
    assert by_date[date(2026, 11, 16)].floor == Decimal("1500.00")
    assert date(2026, 11, 30) not in by_date
    assert floor_on(date(2026, 10, 15), OPENING, OPENING_ON, _october_steps(), CAP) == OPENING
    assert floor_on(date(2026, 11, 30), OPENING, OPENING_ON, _october_steps(), CAP) == CAP
    assert floor_on(date(2026, 9, 30), OPENING, OPENING_ON, _october_steps(), CAP) == Decimal("0.00")


def test_sliding_a_transfer_moves_its_step() -> None:
    parked = [
        _transfer(1, date(2026, 10, 19)),
        _transfer(2, date(2026, 10, 30)),
    ]
    steps = applied_floor_steps(OPENING, OPENING_ON, parked, CAP)
    assert [step.day for step in steps] == [date(2026, 10, 19), date(2026, 10, 30)]
    assert floor_on(date(2026, 10, 16), OPENING, OPENING_ON, parked, CAP) == OPENING
    assert floor_on(date(2026, 10, 19), OPENING, OPENING_ON, parked, CAP) == Decimal("550.00")


def test_a_step_is_solid_only_after_the_matching_bank_row_is_imported() -> None:
    planned = [_transfer(1, date(2026, 10, 16), status="scheduled")]
    assert floor_is_solid(date(2026, 10, 16), OPENING, OPENING_ON, planned, CAP) is False
    assert floor_is_solid(date(2026, 10, 15), OPENING, OPENING_ON, planned, CAP) is False
    done = [_transfer(1, date(2026, 10, 16), status="done")]
    assert floor_is_solid(date(2026, 10, 16), OPENING, OPENING_ON, done, CAP) is True
    assert floor_is_solid(date(2026, 10, 15), OPENING, OPENING_ON, done, CAP) is False


def test_acme_payroll_is_a_paycheck_and_a_grocery_row_is_not() -> None:
    assert is_paycheck([], "Acme Payroll") is True
    assert is_paycheck([], "ACME PAYROLL ACH") is True
    assert is_paycheck(["Income"], "ACME CORP") is True
    assert is_paycheck(["Paycheck"], "City deposit") is True
    assert is_paycheck([], "Paycheck") is True
    assert is_paycheck([], "PAYCHECK ACME") is True
    assert is_paycheck([], "Salary") is True
    assert is_paycheck(["Salary"], "Acme") is True
    assert is_paycheck([], "Direct deposit") is True
    assert is_paycheck(["Direct deposit"], "Acme") is True
    assert is_paycheck(["Groceries"], "Starbucks") is False
    assert is_paycheck([], "Starbucks") is False
    assert is_paycheck(None, None) is False


def test_safe_to_spend_uses_the_floor_at_the_end_of_the_current_pay_period() -> None:
    transfers = _october_steps()
    waiting = _biweekly_paychecks(october_15_posted=False)
    assert current_pay_period_end(date(2026, 10, 1), waiting) == date(2026, 10, 15)
    today_floor = safe_to_spend_floor_amount(
        date(2026, 10, 1), OPENING, OPENING_ON, transfers, CAP, waiting
    )
    assert today_floor == Decimal("50.00")
    assert safe_to_spend(Decimal("737.05"), today_floor) == Decimal("687.05")

    funded = _biweekly_paychecks(october_15_posted=True)
    assert current_pay_period_end(date(2026, 10, 15), funded) == date(2026, 10, 29)
    assert current_pay_period_end(date(2026, 10, 16), funded) == date(2026, 10, 29)
    funded_floor = safe_to_spend_floor_amount(
        date(2026, 10, 16), OPENING, OPENING_ON, transfers, CAP, funded
    )
    assert funded_floor == Decimal("550.00")

    late = _biweekly_paychecks(october_15_posted=False)
    assert safe_to_spend_floor_amount(
        date(2026, 10, 20), OPENING, OPENING_ON, transfers, CAP, late
    ) == Decimal("50.00")


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _freeze(monkeypatch, day: date) -> None:
    monkeypatch.setattr("app.domain.floor_line.business_today", lambda: day)
    monkeypatch.setattr("app.domain.projection.business_today", lambda: day)
    monkeypatch.setattr("app.domain.balance.business_today", lambda: day)
    monkeypatch.setattr("app.domain.floor.business_today", lambda: day)


def _seed_personal(engine: Engine) -> int:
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
        admin_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        conn.execute(
            text("INSERT INTO user_accounts (user_id, account_id) VALUES (:user_id, :account_id)"),
            {"user_id": admin_id, "account_id": account_id},
        )
        conn.execute(
            text(
                """
                INSERT INTO statements (account_id, period_end, ending_balance)
                VALUES (:account_id, '2026-09-30', '2000.00')
                """
            ),
            {"account_id": account_id},
        )
    return int(account_id)


def _schedule_floor(client: TestClient, headers: dict[str, str], account_id: int, day: str, amount: str = "500.00") -> int:
    created = client.post(
        "/api/floor/transfers",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": amount,
            "scheduled_on": day,
            "label": "after paycheck",
            "payee": "Paycheck",
        },
    )
    assert created.status_code == 200, created.text
    return int(next(row["id"] for row in created.json()["transfers"] if row["scheduled_on"] == day))


def _line(client: TestClient, headers: dict[str, str], account_id: int, start: str, end: str) -> dict:
    response = client.get(
        "/api/floor/line",
        headers=headers,
        params={"account_id": account_id, "from": start, "to": end},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _floor_snapshot(engine: Engine) -> list[tuple]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT id, status, scheduled_on, matched_entry_id, amount
                FROM floor_transfers
                ORDER BY id
                """
            )
        ).all()
    return [tuple(row) for row in rows]


def test_chart_line_get_does_not_write_and_stays_at_the_opening(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _freeze(monkeypatch, date(2026, 10, 1))
    account_id = _seed_personal(db)
    headers = _admin_headers(client)
    for day in ("2026-10-16", "2026-10-30", "2026-11-16", "2026-11-30"):
        _schedule_floor(client, headers, account_id, day)
    client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Paycheck",
            "amount": "3200.00",
            "cadence": "every_2_weeks",
            "next_date": "2026-10-15",
        },
    )
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, posted_on, payee, status, source, import_key
                )
                VALUES (
                    :account_id, 3200.00, '2026-10-16', '2026-10-16', 'PAYCHECK ACME',
                    'cleared', 'import', 'would-match-floor'
                )
                """
            ),
            {"account_id": account_id},
        )
    before = _floor_snapshot(db)
    body = _line(client, headers, account_id, "2026-10-01", "2026-11-30")
    projection = client.get(
        "/api/projection",
        headers=headers,
        params={"account_id": account_id, "from": "2026-10-01", "to": "2026-11-30"},
    )
    assert projection.status_code == 200, projection.text
    assert _floor_snapshot(db) == before
    assert all(row[1] == "scheduled" for row in before)
    assert body["steps"] == []
    assert body["safe_to_spend_floor"] == "1000.00"
    assert body["points"]
    assert all(point["floor"] == "1000.00" for point in body["points"])


def test_sweep_lowers_the_balance_line_and_does_not_raise_the_floor(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _freeze(monkeypatch, date(2026, 10, 1))
    account_id = _seed_personal(db)
    headers = _admin_headers(client)
    _schedule_floor(client, headers, account_id, "2026-10-16")
    sweep = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "-500.00",
            "occurred_on": "2026-10-04",
            "payee": "Savings sweep",
            "status": "planned",
        },
    )
    assert sweep.status_code == 200, sweep.text
    projection = client.get(
        "/api/projection",
        headers=headers,
        params={"account_id": account_id, "from": "2026-10-01", "to": "2026-10-31"},
    )
    assert projection.status_code == 200, projection.text
    balances = {row["date"]: Decimal(row["projected"]) for row in projection.json()["points"]}
    assert balances["2026-10-04"] == balances["2026-10-03"] - Decimal("500.00")
    body = _line(client, headers, account_id, "2026-10-01", "2026-10-31")
    floors = {row["date"]: row["floor"] for row in body["points"]}
    assert floors["2026-10-03"] == floors["2026-10-04"] == floors["2026-10-05"] == "1000.00"
    assert body["steps"] == []
    floor = client.get(
        "/api/floor",
        headers=headers,
        params={"account_id": account_id, "month": "2026-10"},
    )
    assert floor.status_code == 200, floor.text
    reminder = floor.json()["sweep_reminder"]
    assert reminder == "$500 could go to X Money"
    assert "savings" not in reminder.lower()
    assert "high-yield" not in reminder.lower()


def test_sliding_a_transfer_leaves_the_chart_floor_flat(client: TestClient, db: Engine, monkeypatch) -> None:
    _freeze(monkeypatch, date(2026, 10, 1))
    account_id = _seed_personal(db)
    headers = _admin_headers(client)
    transfer_id = _schedule_floor(client, headers, account_id, "2026-10-16")
    before = _line(client, headers, account_id, "2026-10-01", "2026-10-31")
    assert before["steps"] == []
    assert all(point["floor"] == "1000.00" for point in before["points"])
    moved = client.patch(
        f"/api/floor/transfers/{transfer_id}",
        headers=headers,
        params={"month": "2026-10"},
        json={"scheduled_on": "2026-10-19", "note": "Paycheck late"},
    )
    assert moved.status_code == 200, moved.text
    after = _line(client, headers, account_id, "2026-10-01", "2026-10-31")
    assert after["steps"] == []
    floors = {row["date"]: row["floor"] for row in after["points"]}
    assert floors["2026-10-16"] == "1000.00"
    assert floors["2026-10-19"] == "1000.00"


def test_scheduled_floor_transfers_leave_every_october_point_at_the_opening(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _freeze(monkeypatch, date(2026, 10, 1))
    account_id = _seed_personal(db)
    headers = _admin_headers(client)
    _schedule_floor(client, headers, account_id, "2026-10-16")
    _schedule_floor(client, headers, account_id, "2026-10-30")
    body = _line(client, headers, account_id, "2026-10-01", "2026-10-31")
    assert body["steps"] == []
    assert body["safe_to_spend_floor"] == "1000.00"
    assert len(body["points"]) == 31
    assert [point["date"] for point in body["points"]] == [
        date(2026, 10, day).isoformat() for day in range(1, 32)
    ]
    assert all(point["floor"] == "1000.00" for point in body["points"])


def test_income_category_marks_a_paycheck_when_the_payee_does_not(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _freeze(monkeypatch, date(2026, 10, 1))
    account_id = _seed_personal(db)
    headers = _admin_headers(client)
    scheduled = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "City deposit",
            "amount": "3200.00",
            "cadence": "every_2_weeks",
            "next_date": "2026-10-15",
            "category": "Income",
        },
    )
    assert scheduled.status_code == 200, scheduled.text
    waiting = _line(client, headers, account_id, "2026-10-01", "2026-10-31")
    assert waiting["pay_period_end"] == "2026-10-15"


def test_acme_payroll_counts_as_a_paycheck_and_leaves_safe_to_spend_at_the_opening(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _freeze(monkeypatch, date(2026, 10, 1))
    account_id = _seed_personal(db)
    headers = _admin_headers(client)
    _schedule_floor(client, headers, account_id, "2026-10-16")
    _schedule_floor(client, headers, account_id, "2026-10-30")
    scheduled = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Acme Payroll",
            "amount": "1750.00",
            "cadence": "every_2_weeks",
            "next_date": "2026-10-15",
            "category": "Income",
        },
    )
    assert scheduled.status_code == 200, scheduled.text
    waiting = _line(client, headers, account_id, "2026-10-01", "2026-11-15")
    assert waiting["pay_period_end"] == "2026-10-15"
    assert waiting["safe_to_spend_floor"] == "1000.00"
    imported = client.post(
        "/api/ledger/batch",
        headers=headers,
        json={
            "account_id": account_id,
            "import_key": "acme-payroll",
            "default_status": "cleared",
            "entries": [
                {
                    "client_id": "acme-payroll",
                    "payee": "Acme Payroll",
                    "amount": "1750.00",
                    "occurred_on": "2026-10-15",
                    "posted_on": "2026-10-15",
                    "splits": [{"category": "Income", "amount": "1750.00"}],
                }
            ],
        },
    )
    assert imported.status_code == 200, imported.text
    _freeze(monkeypatch, date(2026, 10, 15))
    funded = _line(client, headers, account_id, "2026-10-01", "2026-11-15")
    assert funded["pay_period_end"] == "2026-10-29"
    assert funded["safe_to_spend_floor"] == "1000.00"
    assert funded["steps"] == []


def test_imported_paycheck_does_not_raise_the_chart_floor(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _freeze(monkeypatch, date(2026, 10, 1))
    account_id = _seed_personal(db)
    headers = _admin_headers(client)
    _schedule_floor(client, headers, account_id, "2026-10-16")
    _schedule_floor(client, headers, account_id, "2026-10-30")
    client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Paycheck",
            "amount": "3200.00",
            "cadence": "every_2_weeks",
            "next_date": "2026-10-15",
        },
    )
    planned = _line(client, headers, account_id, "2026-10-01", "2026-11-15")
    assert planned["safe_to_spend_floor"] == "1000.00"
    assert planned["steps"] == []
    imported = client.post(
        "/api/ledger/batch",
        headers=headers,
        json={
            "account_id": account_id,
            "import_key": "floor-line-paycheck",
            "default_status": "cleared",
            "entries": [
                {
                    "client_id": "paycheck",
                    "payee": "PAYCHECK ACME",
                    "amount": "3200.00",
                    "occurred_on": "2026-10-15",
                    "posted_on": "2026-10-15",
                }
            ],
        },
    )
    assert imported.status_code == 200, imported.text
    _freeze(monkeypatch, date(2026, 10, 16))
    funded = _line(client, headers, account_id, "2026-10-01", "2026-11-15")
    assert funded["safe_to_spend_floor"] == "1000.00"
    assert funded["steps"] == []
    points = {row["date"]: row for row in funded["points"]}
    assert points["2026-10-15"]["floor"] == "1000.00"
    assert points["2026-10-16"]["floor"] == "1000.00"
    assert points["2026-10-30"]["floor"] == "1000.00"
    assert points["2026-10-15"]["solid"] is False
    assert points["2026-10-16"]["solid"] is False
    assert points["2026-10-30"]["solid"] is False


def test_only_payroll_sets_the_pay_period_and_a_share_still_raises_the_balance(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _freeze(monkeypatch, date(2026, 10, 1))
    monkeypatch.setattr("app.domain.scheduled.business_today", lambda: date(2026, 10, 1))
    account_id = _seed_personal(db)
    headers = _admin_headers(client)
    share = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Rent share",
            "amount": "1200.00",
            "cadence": "monthly",
            "next_date": "2026-10-08",
            "category": "Housing",
        },
    )
    assert share.status_code == 200, share.text
    assert share.json()["income_type"] == "other"
    payroll = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Payroll",
            "amount": "2000.00",
            "cadence": "monthly",
            "next_date": "2026-10-15",
            "category": "Income",
        },
    )
    assert payroll.status_code == 200, payroll.text
    assert payroll.json()["income_type"] == "payroll"
    line = _line(client, headers, account_id, "2026-10-01", "2026-10-31")
    assert line["pay_period_end"] == "2026-10-15"
    chart = client.get(
        "/api/projection",
        headers=headers,
        params={"account_id": account_id, "from": "2026-10-01", "to": "2026-10-31"},
    )
    assert chart.status_code == 200, chart.text
    points = {row["date"]: Decimal(str(row["projected"])) for row in chart.json()["points"]}
    assert points["2026-10-08"] - points["2026-10-07"] == Decimal("1200.00")
    assert points["2026-10-15"] - points["2026-10-14"] == Decimal("2000.00")
