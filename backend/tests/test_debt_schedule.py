"""NMR-343: min-payment schedule status and planned ledger reuse."""

from datetime import date

from fastapi.testclient import TestClient
from tests.projection_apply import confirmed_apply
from sqlalchemy import text
from sqlalchemy.engine import Engine


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _seed_owned_account(engine: Engine, username: str = "admin") -> int:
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
        user_id = conn.execute(
            text("SELECT id FROM users WHERE username = :username"),
            {"username": username},
        ).scalar_one()
        conn.execute(
            text("INSERT INTO user_accounts (user_id, account_id) VALUES (:user_id, :account_id)"),
            {"user_id": user_id, "account_id": account_id},
        )
        conn.execute(
            text(
                """
                INSERT INTO statements (account_id, period_end, ending_balance)
                VALUES (:account_id, '2026-08-01', 2000.00)
                """
            ),
            {"account_id": account_id},
        )
    return account_id


def _chase_payload(account_id: int | None = None, **overrides: object) -> dict[str, object]:
    body: dict[str, object] = {
        "name": "Chase Sapphire",
        "type": "credit_card",
        "current_balance": "4200.00",
        "apr": "22.90",
        "minimum_payment": "95.00",
        "due_day": 18,
    }
    if account_id is not None:
        body["funding_account_id"] = account_id
    body.update(overrides)
    return body


def _freeze_today(monkeypatch, day: date) -> None:
    monkeypatch.setattr("app.domain.balance.business_today", lambda: day)
    monkeypatch.setattr("app.domain.scheduled.business_today", lambda: day)
    monkeypatch.setattr("app.domain.debt_schedule.business_today", lambda: day)


def _scheduled_for_debt(engine: Engine, debt_id: int) -> list[dict[str, object]]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT id, account_id, payee, amount::text AS amount, cadence, day_of_month,
                       active, debt_id
                FROM scheduled
                WHERE debt_id = :debt_id
                ORDER BY id
                """
            ),
            {"debt_id": debt_id},
        ).mappings().all()
    return [dict(row) for row in rows]


def _planned_for_debt(engine: Engine, debt_id: int) -> list[dict[str, object]]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT id, payee, amount::text AS amount, status, debt_id, scheduled_id,
                       occurred_on::text AS occurred_on
                FROM ledger_entries
                WHERE debt_id = :debt_id
                ORDER BY occurred_on, id
                """
            ),
            {"debt_id": debt_id},
        ).mappings().all()
    return [dict(row) for row in rows]


def test_create_debt_with_funding_creates_planned_min_linked_to_debt(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _freeze_today(monkeypatch, date(2026, 9, 6))
    account_id = _seed_owned_account(db)
    headers = _admin_headers(client)

    created = client.post("/api/debts", headers=headers, json=_chase_payload(account_id))
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["schedule_status"] == "on_track"
    assert body["scheduled_id"]
    note = str(body.get("schedule_note") or "")
    assert "monthly" in note.casefold()
    assert "schedule" in note.casefold()
    assert "second" in note.casefold() or "duplicate" in note.casefold() or "already" in note.casefold()

    templates = _scheduled_for_debt(db, body["id"])
    assert len(templates) == 1
    assert templates[0]["account_id"] == account_id
    assert templates[0]["payee"] == "Chase Sapphire"
    assert templates[0]["amount"] == "-95.00"
    assert templates[0]["cadence"] == "monthly"
    assert templates[0]["day_of_month"] == 18
    assert templates[0]["active"] is True

    planned = [row for row in _planned_for_debt(db, body["id"]) if row["status"] == "planned"]
    assert planned
    assert all(row["scheduled_id"] == templates[0]["id"] for row in planned)
    assert all(row["amount"] == "-95.00" for row in planned)
    assert any(row["occurred_on"] == "2026-09-18" for row in planned)

    listed = client.get("/api/ledger", headers=headers, params={"account_id": account_id, "limit": 100})
    assert listed.status_code == 200, listed.text
    mins = [row for row in listed.json()["entries"] if row["payee"] == "Chase Sapphire"]
    assert mins
    for row in mins:
        categories = {split["category"] for split in row.get("splits") or []}
        suggestion = (row.get("suggestion") or {}).get("category")
        assert "Housing" not in categories
        assert suggestion != "Housing"
        if categories:
            assert "Debt" in categories
            assert "Debt payment" not in categories
        else:
            assert suggestion == "Debt"


def test_create_debt_reuses_matching_scheduled_instead_of_duplicating(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _freeze_today(monkeypatch, date(2026, 9, 6))
    account_id = _seed_owned_account(db)
    headers = _admin_headers(client)

    existing = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Chase Sapphire",
            "amount": "-95.00",
            "cadence": "monthly",
            "next_date": "2026-09-18",
        },
    )
    assert existing.status_code == 200, existing.text
    scheduled_id = existing.json()["id"]

    created = client.post("/api/debts", headers=headers, json=_chase_payload(account_id))
    assert created.status_code == 200, created.text
    assert created.json()["scheduled_id"] == scheduled_id

    with db.connect() as conn:
        count = conn.execute(text("SELECT COUNT(*) FROM scheduled")).scalar_one()
        linked = conn.execute(
            text("SELECT debt_id FROM scheduled WHERE id = :id"),
            {"id": scheduled_id},
        ).scalar_one()
        planned_debt_ids = conn.execute(
            text(
                """
                SELECT DISTINCT debt_id
                FROM ledger_entries
                WHERE scheduled_id = :scheduled_id AND status = 'planned'
                """
            ),
            {"scheduled_id": scheduled_id},
        ).scalars().all()
    assert count == 1
    assert linked == created.json()["id"]
    assert planned_debt_ids == [created.json()["id"]]

    patched = client.patch(
        f"/api/debts/{created.json()['id']}",
        headers=headers,
        json={"notes": "keep existing schedule"},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["scheduled_id"] == scheduled_id
    listed = client.get("/api/scheduled", headers=headers, params={"account_id": account_id})
    chase_rows = [row for row in listed.json()["scheduled"] if row["payee"] == "Chase Sapphire"]
    assert len(chase_rows) == 1


def test_patch_min_and_due_day_updates_existing_schedule(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _freeze_today(monkeypatch, date(2026, 9, 6))
    account_id = _seed_owned_account(db)
    headers = _admin_headers(client)
    created = client.post("/api/debts", headers=headers, json=_chase_payload(account_id))
    debt_id = created.json()["id"]
    scheduled_id = created.json()["scheduled_id"]

    patched = client.patch(
        f"/api/debts/{debt_id}",
        headers=headers,
        json={"minimum_payment": "110.00", "due_day": 21},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["scheduled_id"] == scheduled_id

    templates = _scheduled_for_debt(db, debt_id)
    assert len(templates) == 1
    assert templates[0]["id"] == scheduled_id
    assert templates[0]["amount"] == "-110.00"
    assert templates[0]["day_of_month"] == 21
    planned = [row for row in _planned_for_debt(db, debt_id) if row["status"] == "planned"]
    assert any(row["occurred_on"] == "2026-09-21" for row in planned)
    assert all(row["amount"] == "-110.00" for row in planned)


def test_schedule_status_behind_when_due_passed_without_cleared_min(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _freeze_today(monkeypatch, date(2026, 9, 6))
    account_id = _seed_owned_account(db)
    headers = _admin_headers(client)
    created = client.post(
        "/api/debts",
        headers=headers,
        json=_chase_payload(account_id, due_day=1),
    )
    assert created.status_code == 200, created.text
    assert created.json()["schedule_status"] == "behind"

    listed = client.get("/api/debts", headers=headers)
    assert listed.json()["debts"][0]["schedule_status"] == "behind"


def test_schedule_status_on_track_when_cleared_min_covers_past_due(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _freeze_today(monkeypatch, date(2026, 9, 6))
    account_id = _seed_owned_account(db)
    headers = _admin_headers(client)
    created = client.post(
        "/api/debts",
        headers=headers,
        json=_chase_payload(account_id, due_day=1),
    )
    debt_id = created.json()["id"]
    assert created.json()["schedule_status"] == "behind"

    entry = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "-95.00",
            "occurred_on": "2026-09-03",
            "payee": "Chase Sapphire",
            "status": "planned",
            "splits": [{"category": "Transfer", "amount": "95.00"}],
        },
    )
    assert entry.status_code == 200, entry.text
    attached = client.patch(
        f"/api/ledger/{entry.json()['entry']['id']}",
        headers=headers,
        json={"debt_id": debt_id, "status": "cleared", "posted_on": "2026-09-03"},
    )
    assert attached.status_code == 200, attached.text

    fetched = client.get(f"/api/debts/{debt_id}", headers=headers)
    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["schedule_status"] == "on_track"


def test_debt_mins_suggest_debt_payment_not_housing(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _freeze_today(monkeypatch, date(2026, 9, 6))
    account_id = _seed_owned_account(db)
    headers = _admin_headers(client)
    rent = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "-1650.00",
            "occurred_on": "2026-09-01",
            "payee": "Rent",
            "status": "cleared",
            "splits": [{"category": "Housing", "amount": "1650.00"}],
        },
    )
    assert rent.status_code == 200, rent.text

    for payload in (
        _chase_payload(account_id),
        {
            "name": "Car loan",
            "type": "loan",
            "current_balance": "12800.00",
            "apr": "6.49",
            "minimum_payment": "310.00",
            "due_day": 8,
            "funding_account_id": account_id,
        },
        {
            "name": "Student loan",
            "type": "student",
            "current_balance": "6400.00",
            "apr": "4.50",
            "minimum_payment": "85.00",
            "due_day": 22,
            "funding_account_id": account_id,
        },
    ):
        created = client.post("/api/debts", headers=headers, json=payload)
        assert created.status_code == 200, created.text

    listed = client.get("/api/ledger", headers=headers, params={"account_id": account_id, "limit": 100})
    assert listed.status_code == 200, listed.text
    by_payee = {row["payee"]: row for row in listed.json()["entries"]}
    for payee in ("Chase Sapphire", "Car loan", "Student loan"):
        row = by_payee[payee]
        categories = {split["category"] for split in row.get("splits") or []}
        suggestion = (row.get("suggestion") or {}).get("category")
        assert "Housing" not in categories, payee
        assert suggestion != "Housing", payee
        if categories:
            assert "Debt" in categories, payee
            assert "Debt payment" not in categories, payee
        else:
            assert suggestion == "Debt", payee


def test_updating_debt_does_not_mint_debt_payment_category(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _freeze_today(monkeypatch, date(2026, 9, 6))
    account_id = _seed_owned_account(db)
    headers = _admin_headers(client)
    created = client.post("/api/debts", headers=headers, json=_chase_payload(account_id))
    assert created.status_code == 200, created.text
    patched = client.patch(
        f"/api/debts/{created.json()['id']}",
        headers=headers,
        json={"minimum_payment": "110.00"},
    )
    assert patched.status_code == 200, patched.text
    with db.connect() as conn:
        names = conn.execute(text("SELECT name FROM categories ORDER BY name")).scalars().all()
    assert "Debt" in names
    assert "Debt payment" not in names


def test_create_without_funding_skips_schedule_but_still_reports_status(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _freeze_today(monkeypatch, date(2026, 9, 6))
    headers = _admin_headers(client)
    created = client.post("/api/debts", headers=headers, json=_chase_payload(due_day=1))
    assert created.status_code == 200, created.text
    assert created.json()["scheduled_id"] is None
    assert created.json()["schedule_status"] == "behind"
    assert _scheduled_for_debt(db, created.json()["id"]) == []


def test_first_due_next_month_skips_this_month_min_and_stays_on_track(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _freeze_today(monkeypatch, date(2026, 9, 6))
    account_id = _seed_owned_account(db)
    headers = _admin_headers(client)

    created = client.post(
        "/api/debts",
        headers=headers,
        json=_chase_payload(account_id, due_day=9, first_due_on="2026-10-09"),
    )
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["due_day"] == 9
    assert body["first_due_on"] == "2026-10-09"
    assert body["schedule_status"] == "on_track"

    planned = [row["occurred_on"] for row in _planned_for_debt(db, body["id"]) if row["status"] == "planned"]
    assert "2026-09-09" not in planned

    listed = client.get("/api/scheduled", headers=headers, params={"account_id": account_id})
    chase_rows = [row for row in listed.json()["scheduled"] if row["payee"] == "Chase Sapphire"]
    assert chase_rows[0]["next_date"] == "2026-10-09"

    _freeze_today(monkeypatch, date(2026, 10, 1))
    applied = confirmed_apply(client, headers, {"account_id": account_id})
    assert applied.status_code == 200, applied.text
    occurred = [
        row["occurred_on"]
        for row in _planned_for_debt(db, body["id"])
        if row["status"] == "planned"
    ]
    assert "2026-09-09" not in occurred
    assert "2026-10-09" in occurred


def test_first_due_clamps_to_due_day_in_that_month(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _freeze_today(monkeypatch, date(2026, 9, 6))
    account_id = _seed_owned_account(db)
    headers = _admin_headers(client)

    created = client.post(
        "/api/debts",
        headers=headers,
        json=_chase_payload(account_id, due_day=9, first_due_on="2026-10-01"),
    )
    assert created.status_code == 200, created.text
    assert created.json()["first_due_on"] == "2026-10-09"
    planned = [row["occurred_on"] for row in _planned_for_debt(db, created.json()["id"]) if row["status"] == "planned"]
    assert "2026-09-09" not in planned
    listed = client.get("/api/scheduled", headers=headers, params={"account_id": account_id})
    assert listed.json()["scheduled"][0]["next_date"] == "2026-10-09"
    _freeze_today(monkeypatch, date(2026, 10, 1))
    applied = confirmed_apply(client, headers, {"account_id": account_id})
    assert applied.status_code == 200, applied.text
    occurred = [
        row["occurred_on"]
        for row in _planned_for_debt(db, created.json()["id"])
        if row["status"] == "planned"
    ]
    assert "2026-10-09" in occurred


def test_patch_due_day_keeps_first_due_month(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _freeze_today(monkeypatch, date(2026, 9, 6))
    account_id = _seed_owned_account(db)
    headers = _admin_headers(client)
    created = client.post(
        "/api/debts",
        headers=headers,
        json=_chase_payload(account_id, due_day=9, first_due_on="2026-10-09"),
    )
    debt_id = created.json()["id"]

    patched = client.patch(
        f"/api/debts/{debt_id}",
        headers=headers,
        json={"due_day": 21},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["due_day"] == 21
    assert patched.json()["first_due_on"] == "2026-10-21"
    planned = [row["occurred_on"] for row in _planned_for_debt(db, debt_id) if row["status"] == "planned"]
    assert "2026-09-21" not in planned
    listed = client.get("/api/scheduled", headers=headers, params={"account_id": account_id})
    assert listed.json()["scheduled"][0]["next_date"] == "2026-10-21"
    _freeze_today(monkeypatch, date(2026, 10, 1))
    applied = confirmed_apply(client, headers, {"account_id": account_id})
    assert applied.status_code == 200, applied.text
    occurred = [
        row["occurred_on"]
        for row in _planned_for_debt(db, debt_id)
        if row["status"] == "planned"
    ]
    assert "2026-10-21" in occurred
    assert "2026-09-21" not in occurred


def test_omit_first_due_still_schedules_this_month(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _freeze_today(monkeypatch, date(2026, 9, 6))
    account_id = _seed_owned_account(db)
    headers = _admin_headers(client)
    created = client.post("/api/debts", headers=headers, json=_chase_payload(account_id, due_day=18))
    assert created.status_code == 200, created.text
    assert created.json()["first_due_on"] is None
    planned = [row["occurred_on"] for row in _planned_for_debt(db, created.json()["id"]) if row["status"] == "planned"]
    assert "2026-09-18" in planned
