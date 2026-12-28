"""NMR-283: list all templates with planned occurrences; stop future planned only."""

from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.auth.password import hash_password
from app.domain.balance import business_today


PASSWORD = "RolePassword123!"


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _login(client: TestClient, username: str, password: str = PASSWORD) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": username, "password": password},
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
        conn.execute(
            text(
                """
                INSERT INTO statements (account_id, period_end, ending_balance)
                VALUES (:account_id, '2026-08-01', '5000.00')
                """
            ),
            {"account_id": account_id},
        )
    return account_id


def _planned_rows(engine: Engine, scheduled_id: int) -> list[dict]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT id, occurred_on::text AS occurred_on, status, amount::text AS amount
                FROM ledger_entries
                WHERE scheduled_id = :scheduled_id
                ORDER BY occurred_on, id
                """
            ),
            {"scheduled_id": scheduled_id},
        ).mappings().all()
    return [dict(row) for row in rows]


def test_list_includes_paused_category_and_planned_occurrences(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    today = business_today()
    next_date = today + timedelta(days=2)
    created = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Rent",
            "amount": "-2500.00",
            "cadence": "monthly",
            "next_date": next_date.isoformat(),
            "category": "Housing",
        },
    )
    assert created.status_code == 200, created.text
    scheduled_id = created.json()["id"]
    assert created.json()["category"] == "Housing"
    assert created.json()["occurrences"]
    assert created.json()["occurrences"][0]["occurred_on"] == next_date.isoformat()

    paused = client.patch(f"/api/scheduled/{scheduled_id}", headers=headers, json={"active": False})
    assert paused.status_code == 200, paused.text
    assert paused.json()["active"] is False
    assert paused.json()["occurrences"] == []

    listed = client.get("/api/scheduled", headers=headers, params={"account_id": account_id})
    assert listed.status_code == 200
    rows = listed.json()["scheduled"]
    assert len(rows) == 1
    assert rows[0]["active"] is False
    assert rows[0]["category"] == "Housing"
    assert rows[0]["cadence"] == "monthly"
    assert rows[0]["occurrences"] == []


def test_paused_gym_does_not_appear_as_planned_on_home_or_ledger(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    today = business_today()
    next_date = today + timedelta(days=2)
    created = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Gym",
            "amount": "-45.00",
            "cadence": "monthly",
            "next_date": next_date.isoformat(),
            "category": "Health",
        },
    )
    assert created.status_code == 200, created.text
    scheduled_id = created.json()["id"]
    assert created.json()["occurrences"]

    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, posted_on, payee, status, source, scheduled_id
                )
                VALUES (
                    :account_id, -45.00, :occurred_on, :occurred_on, 'Gym',
                    'cleared', 'manual', :scheduled_id
                )
                """
            ),
            {
                "account_id": account_id,
                "occurred_on": today - timedelta(days=30),
                "scheduled_id": scheduled_id,
            },
        )

    paused = client.patch(f"/api/scheduled/{scheduled_id}", headers=headers, json={"active": False})
    assert paused.status_code == 200, paused.text
    assert paused.json()["active"] is False
    assert paused.json()["occurrences"] == []

    ledger = client.get("/api/ledger", headers=headers, params={"account_id": account_id, "limit": 100})
    assert ledger.status_code == 200, ledger.text
    gym = [row for row in ledger.json()["entries"] if row["payee"] == "Gym"]
    assert [row["status"] for row in gym] == ["cleared"]

    projection = client.get(
        "/api/projection",
        headers=headers,
        params={"account_id": account_id, "to": (today + timedelta(days=21)).isoformat()},
    )
    assert projection.status_code == 200, projection.text
    upcoming_payees = [row["payee"] for row in projection.json().get("upcoming") or []]
    assert "Gym" not in upcoming_payees

    resumed = client.patch(f"/api/scheduled/{scheduled_id}", headers=headers, json={"active": True})
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["active"] is True
    assert resumed.json()["occurrences"]
    after = client.get("/api/ledger", headers=headers, params={"account_id": account_id, "status": "planned"})
    assert any(row["payee"] == "Gym" for row in after.json()["entries"])


def test_delete_future_planned_deactivates_and_keeps_cleared(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    today = business_today()
    next_date = today + timedelta(days=2)
    created = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Rent",
            "amount": "-2500.00",
            "cadence": "monthly",
            "next_date": next_date.isoformat(),
            "category": "Housing",
        },
    )
    scheduled_id = created.json()["id"]
    assert any(row["status"] == "planned" for row in _planned_rows(db, scheduled_id))

    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, posted_on, payee, status, source, scheduled_id
                )
                VALUES (
                    :account_id, -2500.00, :occurred_on, :occurred_on, 'Rent',
                    'cleared', 'manual', :scheduled_id
                )
                """
            ),
            {
                "account_id": account_id,
                "occurred_on": today - timedelta(days=30),
                "scheduled_id": scheduled_id,
            },
        )

    stopped = client.delete(f"/api/scheduled/{scheduled_id}/future", headers=headers, params={"confirm": "true"})
    assert stopped.status_code == 200, stopped.text
    body = stopped.json()
    assert body["active"] is False
    assert body["deleted"] >= 1
    assert body["occurrences"] == []

    leftover = _planned_rows(db, scheduled_id)
    assert [row["status"] for row in leftover] == ["cleared"]
    assert leftover[0]["occurred_on"] == (today - timedelta(days=30)).isoformat()

    listed = client.get("/api/scheduled", headers=headers, params={"account_id": account_id})
    assert listed.json()["scheduled"][0]["active"] is False
    assert listed.json()["scheduled"][0]["occurrences"] == []

    projection = client.get(
        "/api/projection",
        headers=headers,
        params={"account_id": account_id, "to": (today + timedelta(days=14)).isoformat()},
    )
    assert projection.status_code == 200
    upcoming_payees = [row["payee"] for row in projection.json().get("upcoming") or []]
    assert "Rent" not in upcoming_payees


def test_viewer_cannot_write_or_stop_scheduled(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    today = business_today()
    created = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Rent",
            "amount": "-2500.00",
            "cadence": "monthly",
            "next_date": (today + timedelta(days=2)).isoformat(),
        },
    )
    scheduled_id = created.json()["id"]

    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO users (username, email, password_hash, role, is_active)
                VALUES ('reader', 'reader@example.com', :password_hash, 'viewer', true)
                """
            ),
            {"password_hash": hash_password(PASSWORD)},
        )
        viewer_id = conn.execute(text("SELECT id FROM users WHERE username = 'reader'")).scalar_one()
        conn.execute(
            text("INSERT INTO user_accounts (user_id, account_id) VALUES (:user_id, :account_id)"),
            {"user_id": viewer_id, "account_id": account_id},
        )

    viewer = _login(client, "reader")
    listed = client.get("/api/scheduled", headers=viewer, params={"account_id": account_id})
    assert listed.status_code == 200
    assert listed.json()["scheduled"][0]["id"] == scheduled_id

    created_as_viewer = client.post(
        "/api/scheduled",
        headers=viewer,
        json={
            "account_id": account_id,
            "payee": "Gym",
            "amount": "-30.00",
            "cadence": "monthly",
            "next_date": today.isoformat(),
        },
    )
    assert created_as_viewer.status_code == 403

    patched = client.patch(f"/api/scheduled/{scheduled_id}", headers=viewer, json={"active": False})
    assert patched.status_code == 403

    stopped = client.delete(f"/api/scheduled/{scheduled_id}/future", headers=viewer, params={"confirm": "true"})
    assert stopped.status_code == 403
    assert any(row["status"] == "planned" for row in _planned_rows(db, scheduled_id))


def test_delete_scheduled_archives_template_and_planned_keeps_cleared(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    today = business_today()
    next_date = today + timedelta(days=2)
    created = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Rent",
            "amount": "-2500.00",
            "cadence": "monthly",
            "next_date": next_date.isoformat(),
            "category": "Housing",
        },
    )
    scheduled_id = created.json()["id"]
    assert any(row["status"] == "planned" for row in _planned_rows(db, scheduled_id))

    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, posted_on, payee, status, source, scheduled_id
                )
                VALUES (
                    :account_id, -2500.00, :occurred_on, :occurred_on, 'Rent',
                    'cleared', 'manual', :scheduled_id
                )
                """
            ),
            {
                "account_id": account_id,
                "occurred_on": today - timedelta(days=30),
                "scheduled_id": scheduled_id,
            },
        )

    removed = client.delete(f"/api/scheduled/{scheduled_id}", headers=headers, params={"confirm": "true"})
    assert removed.status_code == 200, removed.text
    body = removed.json()
    assert body["id"] == scheduled_id
    assert body["deleted_planned"] >= 1
    assert body["archived_at"] is not None
    assert body["active"] is False

    listed = client.get("/api/scheduled", headers=headers, params={"account_id": account_id})
    assert len(listed.json()["scheduled"]) == 1
    assert listed.json()["scheduled"][0]["archived_at"] is not None

    patched = client.patch(f"/api/scheduled/{scheduled_id}", headers=headers, json={"active": True})
    assert patched.status_code == 400

    leftover = _planned_rows(db, scheduled_id)
    assert [row["status"] for row in leftover] == ["cleared"]
