"""NMR-493: Floor is reserved inside Personal Checking and isolated from spending."""

from datetime import date, timedelta
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.domain.balance import business_today
from app.domain.export_layout import safe_to_spend
from app.domain.floor import (
    floor_balance,
    floor_row_matches,
    projected_floor_points,
    resolve_cash_floor,
    sweep_reminder,
    transfer_timing,
)
from app.schema import apply_schema


def test_sweep_reminder_names_one_step_once_checking_clears_threshold_plus_step() -> None:
    assert (
        sweep_reminder(Decimal("2000.00"), threshold=Decimal("1500.00"), step=Decimal("500.00"))
        == "$500 could go to X Money"
    )
    assert (
        sweep_reminder(Decimal("2200.00"), threshold=Decimal("1500.00"), step=Decimal("500.00"))
        == "$500 could go to X Money"
    )
    assert (
        sweep_reminder(Decimal("2500.00"), threshold=Decimal("1500.00"), step=Decimal("500.00"))
        == "$500 could go to X Money"
    )
    assert (
        sweep_reminder(Decimal("4000.00"), threshold=Decimal("1500.00"), step=Decimal("500.00"))
        == "$500 could go to X Money"
    )
    assert sweep_reminder(Decimal("1999.99"), threshold=Decimal("1500.00"), step=Decimal("500.00")) is None
    assert sweep_reminder(Decimal("1500.00"), threshold=Decimal("1500.00"), step=Decimal("500.00")) is None
    assert sweep_reminder(Decimal("400.00"), threshold=Decimal("1500.00"), step=Decimal("500.00")) is None


def test_floor_matches_imported_paycheck_that_covers_the_slice_inside_the_window() -> None:
    assert floor_row_matches(
        transfer_amount=Decimal("640.00"),
        transfer_on=date(2026, 10, 16),
        transfer_payee="Paycheck",
        transfer_alias=None,
        entry_amount=Decimal("1800.00"),
        entry_on=date(2026, 10, 16),
        entry_payee="PAYCHECK ACME",
        entry_source="import",
        entry_status="cleared",
        entry_linked=False,
    )


def test_floor_does_not_match_spend_manual_late_or_short_rows() -> None:
    base = dict(
        transfer_amount=Decimal("640.00"),
        transfer_on=date(2026, 10, 16),
        transfer_payee="Paycheck",
        transfer_alias=None,
        entry_amount=Decimal("1800.00"),
        entry_on=date(2026, 10, 16),
        entry_payee="PAYCHECK ACME",
        entry_source="import",
        entry_status="cleared",
        entry_linked=False,
    )
    assert floor_row_matches(**{**base, "entry_amount": Decimal("-1800.00")}) is False
    assert floor_row_matches(**{**base, "entry_amount": Decimal("100.00")}) is False
    assert floor_row_matches(**{**base, "entry_source": "manual"}) is False
    assert floor_row_matches(**{**base, "entry_status": "planned"}) is False
    assert floor_row_matches(**{**base, "entry_linked": True}) is False
    assert floor_row_matches(**{**base, "entry_payee": "Rent"}) is False
    assert floor_row_matches(**{**base, "entry_on": date(2026, 10, 20)}) is False
    assert floor_row_matches(**{**base, "entry_on": date(2026, 11, 1)}) is False
    assert floor_row_matches(**{**base, "entry_on": date(2026, 10, 19)}) is True


def test_zero_floor_transfer_does_not_match_a_paycheck() -> None:
    assert (
        floor_row_matches(
            transfer_amount=Decimal("0.00"),
            transfer_on=date(2026, 10, 30),
            transfer_payee="Floor transfer",
            transfer_alias="Acme Payroll",
            entry_amount=Decimal("1750.00"),
            entry_on=date(2026, 10, 30),
            entry_payee="Acme Payroll",
            entry_source="import",
            entry_status="cleared",
            entry_linked=False,
        )
        is False
    )


def test_projected_floor_steps_only_on_scheduled_dates() -> None:
    points = projected_floor_points(
        date(2026, 10, 1),
        Decimal("1000.00"),
        [(date(2026, 10, 16), Decimal("640.00"))],
    )
    by_date = {row["date"]: row["floor"] for row in points}
    assert len(points) == 31
    assert by_date["2026-10-15"] == "1000.00"
    assert by_date["2026-10-16"] == "1640.00"
    assert by_date["2026-10-31"] == "1640.00"


def test_transfer_stays_scheduled_when_the_date_passes() -> None:
    assert transfer_timing("scheduled", date(2026, 10, 16), date(2026, 10, 20)) == "late"
    assert transfer_timing("scheduled", date(2026, 10, 16), date(2026, 10, 16)) == "scheduled"
    assert transfer_timing("done", date(2026, 10, 1), date(2026, 10, 20)) == "done"


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _seed_personal(engine: Engine, ending: str = "2500.00") -> int:
    period_end = business_today().replace(day=1) - timedelta(days=1)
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
                VALUES (:account_id, :period_end, :ending_balance)
                """
            ),
            {"account_id": account_id, "period_end": period_end, "ending_balance": ending},
        )
    return int(account_id)


def _week_boundary(today: date) -> tuple[date, date]:
    cursor = today.replace(day=1)
    while cursor.weekday() != 4:
        cursor += timedelta(days=1)
    monday = cursor + timedelta(days=3)
    if monday.month != cursor.month:
        cursor -= timedelta(days=7)
        monday = cursor + timedelta(days=3)
    return cursor, monday


def _figures(client: TestClient, headers: dict[str, str], account_id: int, month: str) -> dict:
    envelopes = client.get(
        "/api/envelopes",
        headers=headers,
        params={"account_id": account_id, "month": month},
    )
    projection = client.get(
        "/api/projection",
        headers=headers,
        params={"account_id": account_id, "month": month},
    )
    balance = client.get(f"/api/accounts/{account_id}/balance", headers=headers)
    assert envelopes.status_code == 200, envelopes.text
    assert projection.status_code == 200, projection.text
    assert balance.status_code == 200, balance.text
    env = envelopes.json()
    proj = projection.json()
    low = (proj.get("summary") or {}).get("low_point") or {}
    projected = low.get("projected")
    return {
        "ready_to_assign": env.get("ready_to_assign"),
        "month_income": env.get("month_income"),
        "month_expenses": env.get("month_expenses"),
        "month_net": env.get("month_net"),
        "income_cleared": env.get("income_cleared"),
        "income_planned": env.get("income_planned"),
        "expense_cleared": env.get("expense_cleared"),
        "expense_planned": env.get("expense_planned"),
        "from_last_month": env.get("from_last_month"),
        "to_next_month": env.get("to_next_month"),
        "envelopes": [
            {
                "category": row.get("category"),
                "assigned": row.get("assigned"),
                "spent": row.get("spent"),
                "spent_cleared": row.get("spent_cleared"),
                "spent_planned": row.get("spent_planned"),
                "remaining": row.get("remaining"),
            }
            for row in env.get("envelopes") or []
        ],
        "projection": proj,
        "balance": balance.json(),
        "safe_to_spend": str(safe_to_spend(projected)) if projected is not None else None,
    }


def _seed_spending(client: TestClient, headers: dict[str, str], account_id: int, month: str, today: date) -> None:
    assigned = client.put(
        "/api/envelopes",
        headers=headers,
        json={"account_id": account_id, "month": month, "category": "Groceries", "assigned": "200.00"},
    )
    assert assigned.status_code == 200, assigned.text
    spent = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "-36.40",
            "occurred_on": today.isoformat(),
            "posted_on": today.isoformat(),
            "payee": "Market",
            "status": "cleared",
            "splits": [{"category": "Groceries", "amount": "36.40"}],
        },
    )
    assert spent.status_code == 200, spent.text
    planned_on = today + timedelta(days=12)
    planned = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "-75.00",
            "occurred_on": planned_on.isoformat(),
            "payee": "Power",
            "status": "planned",
            "splits": [{"category": "Utilities", "amount": "75.00"}],
        },
    )
    assert planned.status_code == 200, planned.text


def test_demo_household_cash_floor_is_one_thousand_on_every_screen(
    client: TestClient, db: Engine
) -> None:
    """Demo opening is $50 and emergency is $1,000, so Cash Floor is $1,000."""
    del db
    from app.demo_seed import seed_demo_household

    seeded = seed_demo_household(client)
    headers = seeded["headers"]
    account_id = seeded["checking_id"]
    today = business_today()
    policy = client.get("/api/floor/policy", headers=headers)
    assert policy.status_code == 200, policy.text
    assert policy.json()["opening_amount"] == "50.00"
    assert policy.json()["emergency_floor"] == "1000.00"
    assert policy.json()["cash_floor"] == "1000.00"
    floor = client.get(
        "/api/floor", headers=headers, params={"account_id": account_id, "month": today.strftime("%Y-%m")}
    )
    assert floor.status_code == 200, floor.text
    assert floor.json()["policy"]["cash_floor"] == "1000.00"
    runway = client.get("/api/runway", headers=headers, params={"account_id": account_id})
    assert runway.json()["cash_floor"] == "1000.00"
    assert runway.json()["payday"]["cash_floor"] == "1000.00"
    month = today.strftime("%Y-%m")
    envelopes = client.get(
        "/api/envelopes",
        headers=headers,
        params={"account_id": account_id, "month": month},
    )
    assert envelopes.json()["payday"]["cash_floor"] == "1000.00"
    assert envelopes.json()["safe_to_assign"]["floor"] == "1000.00"
    exported = client.post(
        "/api/export",
        headers=headers,
        json={"account_ids": [account_id], "as_of": today.isoformat(), "format": "json"},
    )
    assert exported.json()["payday"]["cash_floor"] == "1000.00"
    line = client.get(
        "/api/floor/line",
        headers=headers,
        params={
            "account_id": account_id,
            "from": today.isoformat(),
            "to": (today + timedelta(days=30)).isoformat(),
        },
    )
    assert line.status_code == 200, line.text
    assert line.json()["safe_to_spend_floor"] == "1000.00"
    assert {point["floor"] for point in line.json()["points"]} == {"1000.00"}


def test_cash_floor_is_the_higher_of_opening_and_emergency() -> None:
    assert resolve_cash_floor(Decimal("50.00"), Decimal("1000.00")) == Decimal("1000.00")
    assert resolve_cash_floor(Decimal("1500.00"), Decimal("1000.00")) == Decimal("1500.00")
    assert resolve_cash_floor(Decimal("80.00"), Decimal("80.00")) == Decimal("80.00")
    assert resolve_cash_floor(None, Decimal("1000.00")) == Decimal("1000.00")
    assert resolve_cash_floor(Decimal("80.00"), None) == Decimal("80.00")
    assert resolve_cash_floor(None, None) == Decimal("50.00")


def test_floor_policy_defaults_live_in_one_row(client: TestClient, db: Engine) -> None:
    del db
    headers = _admin_headers(client)
    got = client.get("/api/floor/policy", headers=headers)
    assert got.status_code == 200, got.text
    assert got.json() == {
        "emergency_floor": "1000.00",
        "cash_floor": "1000.00",
        "checking_threshold": "1500.00",
        "sweep_step": "500.00",
        "opening_amount": "50.00",
        "opening_on": "2026-10-01",
    }
    assert got.json()["cash_floor"] == "1000.00"
    assert Decimal(got.json()["cash_floor"]) > Decimal(got.json()["opening_amount"])


def test_sweep_reminder_follows_checking_available_not_floor_balance(client: TestClient, db: Engine) -> None:
    account_id = _seed_personal(db)
    headers = _admin_headers(client)
    month = business_today().strftime("%Y-%m")
    floor = client.get("/api/floor", headers=headers, params={"account_id": account_id, "month": month})
    assert floor.status_code == 200, floor.text
    body = floor.json()
    balance = client.get(f"/api/accounts/{account_id}/balance", headers=headers).json()
    available = Decimal(balance["available"])
    assert body["checking_available"] == balance["available"]
    assert body["balance"] == "50.00"
    assert body["opening"]["applies"] is True
    assert body["sweep_reminder"] == sweep_reminder(
        available, threshold=Decimal("1500.00"), step=Decimal("500.00")
    )
    assert body["sweep_reminder"] != sweep_reminder(
        Decimal(body["balance"]), threshold=Decimal("1500.00"), step=Decimal("500.00")
    )
    assert body["policy"]["emergency_floor"] == "1000.00"


def test_moving_floor_transfer_across_a_week_leaves_spending_home_and_safe_to_spend_unchanged(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_personal(db)
    headers = _admin_headers(client)
    today = business_today()
    month = today.strftime("%Y-%m")
    friday, monday = _week_boundary(today)
    assert friday.weekday() == 4
    assert monday.weekday() == 0
    assert friday.month == monday.month
    assert (monday - friday).days == 3
    _seed_spending(client, headers, account_id, month, today)
    _figures(client, headers, account_id, month)
    before = _figures(client, headers, account_id, month)

    created = client.post(
        "/api/floor/transfers",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "640.00",
            "scheduled_on": friday.isoformat(),
            "label": "after paycheck",
            "payee": "Paycheck",
        },
    )
    assert created.status_code == 200, created.text
    transfer = created.json()["transfers"][0]
    assert transfer["status"] == "scheduled"
    assert transfer["scheduled_on"] == friday.isoformat()
    assert _figures(client, headers, account_id, month) == before

    moved = client.patch(
        f"/api/floor/transfers/{transfer['id']}",
        headers=headers,
        params={"month": month},
        json={"scheduled_on": monday.isoformat(), "note": "Paycheck late, transfer moved"},
    )
    assert moved.status_code == 200, moved.text
    body = moved.json()
    assert body["move"]["old_date"] == friday.isoformat()
    assert body["move"]["new_date"] == monday.isoformat()
    assert body["move"]["note"] == "Paycheck late, transfer moved"
    updated = next(row for row in body["transfers"] if row["id"] == transfer["id"])
    assert updated["status"] == "scheduled"
    assert updated["scheduled_on"] == monday.isoformat()
    assert updated["moves"][0]["old_date"] == friday.isoformat()
    assert updated["moves"][0]["new_date"] == monday.isoformat()
    points = {row["date"]: Decimal(row["floor"]) for row in body["projection"]}
    assert points[friday.isoformat()] == Decimal(body["balance"])
    assert points[monday.isoformat()] == Decimal(body["balance"]) + Decimal("640.00")
    assert _figures(client, headers, account_id, month) == before


def test_transfer_stays_scheduled_until_matching_bank_row_is_imported(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_personal(db)
    headers = _admin_headers(client)
    today = business_today()
    scheduled_on = today.replace(day=1)
    if scheduled_on == today:
        scheduled_on = today
    month = scheduled_on.strftime("%Y-%m")
    _seed_spending(client, headers, account_id, month, today)
    created = client.post(
        "/api/floor/transfers",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "640.00",
            "scheduled_on": scheduled_on.isoformat(),
            "label": "after paycheck",
            "payee": "Paycheck",
        },
    )
    assert created.status_code == 200, created.text
    transfer_id = created.json()["transfers"][0]["id"]
    second = client.post(
        "/api/floor/transfers",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "200.00",
            "scheduled_on": scheduled_on.isoformat(),
            "label": "after paycheck",
            "payee": "Paycheck",
        },
    )
    assert second.status_code == 200, second.text

    def _status(transfer_key: int) -> str:
        view = client.get("/api/floor", headers=headers, params={"account_id": account_id, "month": month})
        assert view.status_code == 200, view.text
        row = next(item for item in view.json()["transfers"] if item["id"] == transfer_key)
        return row["status"]

    assert _status(transfer_id) == "scheduled"
    if scheduled_on < today:
        view = client.get("/api/floor", headers=headers, params={"account_id": account_id, "month": month})
        row = next(item for item in view.json()["transfers"] if item["id"] == transfer_id)
        assert row["timing"] == "late"

    manual = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "1800.00",
            "occurred_on": scheduled_on.isoformat(),
            "posted_on": scheduled_on.isoformat(),
            "payee": "PAYCHECK ACME",
            "status": "cleared",
            "source": "manual",
            "splits": [{"category": "Income", "amount": "1800.00"}],
        },
    )
    assert manual.status_code == 200, manual.text
    assert _status(transfer_id) == "scheduled"

    short = client.post(
        "/api/ledger/batch",
        headers=headers,
        json={
            "account_id": account_id,
            "import_key": "floor-short",
            "default_status": "cleared",
            "entries": [
                {
                    "client_id": "short",
                    "payee": "PAYCHECK ACME",
                    "amount": "100.00",
                    "occurred_on": scheduled_on.isoformat(),
                    "posted_on": scheduled_on.isoformat(),
                }
            ],
        },
    )
    assert short.status_code == 200, short.text
    assert _status(transfer_id) == "scheduled"

    late = scheduled_on + timedelta(days=6)
    outside = client.post(
        "/api/ledger/batch",
        headers=headers,
        json={
            "account_id": account_id,
            "import_key": "floor-outside-window",
            "default_status": "cleared",
            "entries": [
                {
                    "client_id": "outside",
                    "payee": "PAYCHECK ACME",
                    "amount": "1800.00",
                    "occurred_on": late.isoformat(),
                    "posted_on": late.isoformat(),
                }
            ],
        },
    )
    assert outside.status_code == 200, outside.text
    assert _status(transfer_id) == "scheduled"

    spending_before = _figures(client, headers, account_id, month)
    matched = client.post(
        "/api/ledger/batch",
        headers=headers,
        json={
            "account_id": account_id,
            "import_key": "floor-paycheck",
            "default_status": "cleared",
            "entries": [
                {
                    "client_id": "paycheck",
                    "payee": "PAYCHECK ACME",
                    "amount": "1800.00",
                    "occurred_on": scheduled_on.isoformat(),
                    "posted_on": scheduled_on.isoformat(),
                    "splits": [{"category": "Income", "amount": "1800.00"}],
                }
            ],
        },
    )
    assert matched.status_code == 200, matched.text
    view = client.get("/api/floor", headers=headers, params={"account_id": account_id, "month": month})
    rows = {item["id"]: item for item in view.json()["transfers"]}
    assert rows[transfer_id]["status"] == "done"
    assert rows[transfer_id]["timing"] == "done"
    assert rows[transfer_id]["matched_entry_id"] is not None
    other_id = next(item_id for item_id in rows if item_id != transfer_id)
    assert rows[other_id]["status"] == "scheduled"
    after = _figures(client, headers, account_id, month)
    assert after["envelopes"] == spending_before["envelopes"]
    assert Decimal(view.json()["balance"]) == Decimal("690.00")
    assert view.json()["sweep_reminder"] == sweep_reminder(
        Decimal(view.json()["checking_available"]),
        threshold=Decimal("1500.00"),
        step=Decimal("500.00"),
    )

    removed = client.post(
        "/api/ledger/import-batch/remove",
        headers=headers,
        json={"account_id": account_id, "import_key": "floor-paycheck", "confirm": True},
    )
    assert removed.status_code == 200, removed.text
    assert _status(transfer_id) == "scheduled"


def test_moving_onto_an_imported_paycheck_completes_floor_without_touching_home(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_personal(db)
    headers = _admin_headers(client)
    today = business_today()
    origin = today.replace(day=2)
    payday = today.replace(day=12)
    month = origin.strftime("%Y-%m")
    _seed_spending(client, headers, account_id, month, today)
    created = client.post(
        "/api/floor/transfers",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "640.00",
            "scheduled_on": origin.isoformat(),
            "label": "after paycheck",
            "payee": "Paycheck",
        },
    )
    transfer_id = created.json()["transfers"][0]["id"]
    imported = client.post(
        "/api/ledger/batch",
        headers=headers,
        json={
            "account_id": account_id,
            "import_key": "floor-later-paycheck",
            "default_status": "cleared",
            "entries": [
                {
                    "client_id": "later",
                    "payee": "PAYCHECK ACME",
                    "amount": "1800.00",
                    "occurred_on": payday.isoformat(),
                    "posted_on": payday.isoformat(),
                }
            ],
        },
    )
    assert imported.status_code == 200, imported.text
    view = client.get("/api/floor", headers=headers, params={"account_id": account_id, "month": month})
    row = next(item for item in view.json()["transfers"] if item["id"] == transfer_id)
    assert row["status"] == "scheduled"
    _figures(client, headers, account_id, month)
    before = _figures(client, headers, account_id, month)
    moved = client.patch(
        f"/api/floor/transfers/{transfer_id}",
        headers=headers,
        params={"month": month},
        json={"scheduled_on": payday.isoformat(), "note": "Paycheck late, transfer moved"},
    )
    assert moved.status_code == 200, moved.text
    updated = next(item for item in moved.json()["transfers"] if item["id"] == transfer_id)
    assert updated["status"] == "done"
    assert updated["scheduled_on"] == payday.isoformat()
    assert _figures(client, headers, account_id, month) == before


def test_floor_balance_adds_opening_to_done_transfers() -> None:
    assert floor_balance(Decimal("50.00"), Decimal("0.00")) == Decimal("50.00")
    assert floor_balance(Decimal("50.00"), Decimal("640.00")) == Decimal("690.00")


def _freeze_floor_today(monkeypatch, day: date) -> None:
    def frozen() -> date:
        return day

    # _seed_personal dates the statement from this module's business_today.
    # Patching only the domain modules leaves that binding on the wall clock,
    # so a statement closed after the frozen day drops out of available.
    monkeypatch.setattr(f"{__name__}.business_today", frozen)
    monkeypatch.setattr("app.domain.balance.business_today", frozen)
    monkeypatch.setattr("app.domain.budget_math.business_today", frozen)
    monkeypatch.setattr("app.domain.floor.business_today", frozen)


def _insert_done_floor(engine: Engine, account_id: int, amount: str, on: date) -> None:
    with engine.begin() as conn:
        entry_id = conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, posted_on, payee, status, source
                )
                VALUES (:account_id, :amount, :on, :on, 'PAYCHECK ACME', 'cleared', 'import')
                RETURNING id
                """
            ),
            {"account_id": account_id, "amount": amount, "on": on},
        ).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO floor_transfers (
                    account_id, amount, scheduled_on, label, payee, status, matched_entry_id
                )
                VALUES (
                    :account_id, :amount, :on, 'after paycheck', 'Paycheck', 'done', :entry_id
                )
                """
            ),
            {"account_id": account_id, "amount": amount, "on": on, "entry_id": entry_id},
        )


def _policy_body(opening_amount: str, opening_on: str) -> dict[str, str]:
    return {
        "emergency_floor": "1000.00",
        "checking_threshold": "1500.00",
        "sweep_step": "500.00",
        "opening_amount": opening_amount,
        "opening_on": opening_on,
    }


def test_opening_plus_done_transfers_stays_out_of_spending_home_and_safe_to_spend(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    today = date(2026, 10, 15)
    _freeze_floor_today(monkeypatch, today)
    account_id = _seed_personal(db, ending="2500.00")
    headers = _admin_headers(client)
    policy = client.get("/api/floor/policy", headers=headers)
    assert policy.status_code == 200, policy.text
    assert policy.json()["opening_amount"] == "50.00"
    assert policy.json()["opening_on"] == "2026-10-01"

    october = client.get(
        "/api/floor", headers=headers, params={"account_id": account_id, "month": "2026-10"}
    )
    assert october.status_code == 200, october.text
    body = october.json()
    assert body["transfers"] == []
    assert body["opening"]["applies"] is True
    assert Decimal(body["balance"]) == Decimal("50.00")
    assert body["projection"][0] == {"date": "2026-10-01", "floor": "50.00"}
    assert body["sweep_reminder"] == "$500 could go to X Money"
    assert Decimal(body["checking_available"]) == Decimal("2500.00")

    september = client.get(
        "/api/floor", headers=headers, params={"account_id": account_id, "month": "2026-09"}
    )
    assert september.status_code == 200, september.text
    assert september.json()["opening"]["applies"] is False
    assert september.json()["balance"] == "0.00"

    _seed_spending(client, headers, account_id, "2026-10", today)
    before = _figures(client, headers, account_id, "2026-10")
    saved = client.put(
        "/api/floor/policy",
        headers=headers,
        json=_policy_body("80.00", "2026-10-01"),
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["opening_amount"] == "80.00"
    assert saved.json()["cash_floor"] == "1000.00"
    assert saved.json()["emergency_floor"] == "1000.00"
    assert _figures(client, headers, account_id, "2026-10") == before
    edited = client.get(
        "/api/floor", headers=headers, params={"account_id": account_id, "month": "2026-10"}
    ).json()
    assert edited["balance"] == "80.00"
    assert edited["projection"][0]["floor"] == "80.00"

    _insert_done_floor(db, account_id, "640.00", date(2026, 10, 16))
    with_done = client.get(
        "/api/floor", headers=headers, params={"account_id": account_id, "month": "2026-10"}
    ).json()
    assert Decimal(with_done["balance"]) == floor_balance(Decimal("80.00"), Decimal("640.00"))
    assert with_done["projection"][0]["floor"] == "720.00"
    prior = client.get(
        "/api/floor", headers=headers, params={"account_id": account_id, "month": "2026-09"}
    ).json()
    assert prior["balance"] == "640.00"
    assert prior["projection"][0]["floor"] == "640.00"
    after_paycheck = _figures(client, headers, account_id, "2026-10")
    assert after_paycheck["envelopes"] == before["envelopes"]
    assert after_paycheck["month_expenses"] == before["month_expenses"]

    apply_schema(db)
    kept = client.get("/api/floor/policy", headers=headers)
    assert kept.json()["opening_amount"] == "80.00"
    assert kept.json()["opening_on"] == "2026-10-01"
    assert kept.json()["cash_floor"] == "1000.00"
    assert kept.json()["emergency_floor"] == "1000.00"

    with db.begin() as conn:
        conn.execute(text("DELETE FROM floor_opening"))
    reseeded = client.get("/api/floor/policy", headers=headers)
    assert reseeded.json()["opening_amount"] == "50.00"
    assert reseeded.json()["opening_on"] == "2026-10-01"

    rejected = client.put(
        "/api/floor/policy",
        headers=headers,
        json=_policy_body("-10.00", "2026-10-01"),
    )
    assert rejected.status_code == 400
    assert "never withdraws" in rejected.json()["detail"].lower()


def test_floor_rejects_accounts_other_than_personal_checking(client: TestClient, db: Engine) -> None:
    with db.begin() as conn:
        account_id = conn.execute(
            text(
                """
                INSERT INTO accounts (name, type, active)
                VALUES ('Ally Savings', 'savings', true)
                RETURNING id
                """
            )
        ).scalar_one()
        admin_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        conn.execute(
            text("INSERT INTO user_accounts (user_id, account_id) VALUES (:user_id, :account_id)"),
            {"user_id": admin_id, "account_id": account_id},
        )
    headers = _admin_headers(client)
    denied = client.post(
        "/api/floor/transfers",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "640.00",
            "scheduled_on": business_today().isoformat(),
            "label": "after paycheck",
            "payee": "Paycheck",
        },
    )
    assert denied.status_code == 400
    assert denied.json()["detail"] == "Floor is reserved inside Personal Checking"


def test_zero_scheduled_step_does_not_lift_projected_floor() -> None:
    points = projected_floor_points(
        date(2026, 10, 1),
        Decimal("50.00"),
        [(date(2026, 10, 30), Decimal("0.00"))],
    )
    assert {row["floor"] for row in points} == {"50.00"}


def test_month_opening_follows_the_projected_series_without_rolling_a_scheduled_step(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _freeze_floor_today(monkeypatch, date(2026, 10, 6))
    account_id = _seed_personal(db, ending="2500.00")
    headers = _admin_headers(client)

    october = client.get(
        "/api/floor", headers=headers, params={"account_id": account_id, "month": "2026-10"}
    )
    assert october.status_code == 200, october.text
    body = october.json()
    assert body["opening"]["month_amount"] == body["projection"][0]["floor"] == "50.00"
    assert body["month_ending"] == body["projection"][-1]["floor"] == "50.00"

    created = client.post(
        "/api/floor/transfers",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "640.00",
            "scheduled_on": "2026-10-30",
            "label": "after paycheck",
            "payee": "Paycheck",
        },
    )
    assert created.status_code == 200, created.text
    stepped = created.json()
    by_date = {row["date"]: row["floor"] for row in stepped["projection"]}
    assert stepped["opening"]["month_amount"] == "50.00"
    assert by_date["2026-10-29"] == "50.00"
    assert by_date["2026-10-30"] == "690.00"
    assert stepped["month_ending"] == "690.00"

    november = client.get(
        "/api/floor", headers=headers, params={"account_id": account_id, "month": "2026-11"}
    ).json()
    assert november["opening"]["month_amount"] == november["projection"][0]["floor"] == "50.00"
    assert november["month_ending"] == "50.00"

    december = client.get(
        "/api/floor", headers=headers, params={"account_id": account_id, "month": "2026-12"}
    ).json()
    assert december["opening"]["month_amount"] == "50.00"
    assert december["month_ending"] == "50.00"


def test_saving_cash_floor_800_persists_and_is_the_value_every_screen_reads(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_personal(db)
    headers = _admin_headers(client)
    body = _policy_body("50.00", "2026-10-01")
    body["cash_floor"] = "800.00"
    saved = client.put("/api/floor/policy", headers=headers, json=body)
    assert saved.status_code == 200, saved.text
    assert saved.json()["cash_floor"] == "800.00"
    assert saved.json()["opening_amount"] == "50.00"
    assert saved.json()["emergency_floor"] == "1000.00"
    today = business_today()
    runway = client.get("/api/runway", headers=headers, params={"account_id": account_id})
    assert runway.json()["cash_floor"] == "800.00"
    assert runway.json()["payday"]["cash_floor"] == "800.00"
    month = today.strftime("%Y-%m")
    envelopes = client.get(
        "/api/envelopes", headers=headers, params={"account_id": account_id, "month": month}
    )
    assert envelopes.json()["payday"]["cash_floor"] == "800.00"
    exported = client.post(
        "/api/export",
        headers=headers,
        json={"account_ids": [account_id], "as_of": today.isoformat(), "format": "json"},
    )
    assert exported.json()["payday"]["cash_floor"] == "800.00"
    from app.domain.qwen_proposals import _reader_cash_floor

    with db.connect() as conn:
        assert _reader_cash_floor(conn) == "800.00"
    zero = dict(body)
    zero["cash_floor"] = "0.00"
    cleared = client.put("/api/floor/policy", headers=headers, json=zero)
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["cash_floor"] == "0.00"
    refused = client.put(
        "/api/floor/policy",
        headers=headers,
        json={**body, "cash_floor": "-1.00"},
    )
    assert refused.status_code == 400
