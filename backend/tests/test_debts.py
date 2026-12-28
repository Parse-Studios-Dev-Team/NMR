"""NMR-341: Debt CRUD. Direction A. User-editable balance. Quiet archive on paid-off."""

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.auth.password import hash_password


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _login(client: TestClient, username: str, password: str) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": username, "password": password},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _chase_payload(**overrides: object) -> dict[str, object]:
    body: dict[str, object] = {
        "name": "Chase Sapphire",
        "type": "credit_card",
        "current_balance": "4200.00",
        "apr": "22.90",
        "minimum_payment": "95.00",
        "due_day": 18,
        "notes": "Travel card",
    }
    body.update(overrides)
    return body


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
    return account_id


def test_create_debt_is_listed_in_active(client: TestClient) -> None:
    headers = _admin_headers(client)
    created = client.post("/api/debts", headers=headers, json=_chase_payload())
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["name"] == "Chase Sapphire"
    assert body["type"] == "credit_card"
    assert body["current_balance"] == "4200.00"
    assert body["original_balance"] == "4200.00"
    assert body["apr"] == "22.90"
    assert body["minimum_payment"] == "95.00"
    assert body["due_day"] == 18
    assert body["first_due_on"] is None
    assert body["funding_account_id"] is None
    assert body["notes"] == "Travel card"
    assert body["status"] == "active"
    assert body["archived_at"] is None
    assert body["id"]

    listed = client.get("/api/debts", headers=headers)
    assert listed.status_code == 200
    names = [row["name"] for row in listed.json()["debts"]]
    assert names == ["Chase Sapphire"]


def test_create_debt_rejects_invalid_type(client: TestClient) -> None:
    headers = _admin_headers(client)
    response = client.post(
        "/api/debts",
        headers=headers,
        json=_chase_payload(type="checking"),
    )
    assert response.status_code == 400


def test_create_debt_requires_min_and_due_day(client: TestClient) -> None:
    headers = _admin_headers(client)
    missing_min = client.post(
        "/api/debts",
        headers=headers,
        json={
            "name": "Car loan",
            "type": "loan",
            "current_balance": "12000.00",
            "due_day": 5,
        },
    )
    assert missing_min.status_code == 422

    missing_due = client.post(
        "/api/debts",
        headers=headers,
        json={
            "name": "Car loan",
            "type": "loan",
            "current_balance": "12000.00",
            "minimum_payment": "350.00",
        },
    )
    assert missing_due.status_code == 422

    bad_due = client.post(
        "/api/debts",
        headers=headers,
        json=_chase_payload(due_day=32),
    )
    assert bad_due.status_code == 400


def test_create_debt_requires_auth(client: TestClient) -> None:
    response = client.post("/api/debts", json=_chase_payload())
    assert response.status_code == 401


def test_created_debt_is_hidden_from_other_users(client: TestClient, db: Engine) -> None:
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO users (username, email, password_hash, role, is_active)
                VALUES ('viewer2', 'viewer2@example.com', :password_hash, 'viewer', true)
                """
            ),
            {"password_hash": hash_password("ViewerPassword123!")},
        )

    admin = _admin_headers(client)
    created = client.post("/api/debts", headers=admin, json=_chase_payload())
    assert created.status_code == 200, created.text
    debt_id = created.json()["id"]

    viewer = _login(client, "viewer2", "ViewerPassword123!")
    listed = client.get("/api/debts", headers=viewer)
    assert listed.status_code == 200
    assert listed.json()["debts"] == []

    foreign = client.get(f"/api/debts/{debt_id}", headers=viewer)
    assert foreign.status_code == 403


def test_patch_updates_balance_min_and_due_day(client: TestClient) -> None:
    headers = _admin_headers(client)
    created = client.post("/api/debts", headers=headers, json=_chase_payload())
    debt_id = created.json()["id"]

    patched = client.patch(
        f"/api/debts/{debt_id}",
        headers=headers,
        json={
            "current_balance": "3950.00",
            "minimum_payment": "110.00",
            "due_day": 21,
        },
    )
    assert patched.status_code == 200, patched.text
    body = patched.json()
    assert body["current_balance"] == "3950.00"
    assert body["minimum_payment"] == "110.00"
    assert body["due_day"] == 21
    assert body["status"] == "active"

    fetched = client.get(f"/api/debts/{debt_id}", headers=headers)
    assert fetched.json()["current_balance"] == "3950.00"


def test_record_payment_reduces_balance(client: TestClient, db: Engine) -> None:
    headers = _admin_headers(client)
    account_id = _seed_owned_account(db)
    created = client.post(
        "/api/debts",
        headers=headers,
        json=_chase_payload(funding_account_id=account_id),
    )
    debt_id = created.json()["id"]

    paid = client.post(
        f"/api/debts/{debt_id}/payments",
        headers=headers,
        json={"amount": "250.00"},
    )
    assert paid.status_code == 200, paid.text
    assert paid.json()["current_balance"] == "3950.00"
    assert paid.json()["original_balance"] == "4200.00"
    assert paid.json()["status"] == "active"
    assert paid.json()["archived_at"] is None


def test_record_payment_writes_cleared_ledger_row_linked_to_debt(
    client: TestClient, db: Engine
) -> None:
    headers = _admin_headers(client)
    account_id = _seed_owned_account(db)
    created = client.post(
        "/api/debts",
        headers=headers,
        json=_chase_payload(funding_account_id=account_id),
    )
    assert created.status_code == 200, created.text
    debt_id = created.json()["id"]

    paid = client.post(
        f"/api/debts/{debt_id}/payments",
        headers=headers,
        json={"amount": "25.00"},
    )
    assert paid.status_code == 200, paid.text
    assert paid.json()["current_balance"] == "4175.00"
    assert paid.json()["status"] == "active"

    listed = client.get("/api/ledger", headers=headers, params={"account_id": account_id})
    assert listed.status_code == 200, listed.text
    payments = [
        row
        for row in listed.json()["entries"]
        if row.get("debt_id") == debt_id and row["amount"] == "-25.00" and row["status"] == "cleared"
    ]
    assert len(payments) == 1
    row = payments[0]
    assert row["payee"] == "Chase Sapphire"
    assert row["debt_applied_amount"] == "25.00"
    assert row["splits"] == [{"category": "Debt", "amount": "25.00"}]


def test_record_payment_without_account_is_rejected(client: TestClient) -> None:
    headers = _admin_headers(client)
    created = client.post("/api/debts", headers=headers, json=_chase_payload())
    debt_id = created.json()["id"]

    paid = client.post(
        f"/api/debts/{debt_id}/payments",
        headers=headers,
        json={"amount": "25.00"},
    )
    assert paid.status_code == 400, paid.text
    assert "account" in paid.json()["detail"].lower()
    still = client.get(f"/api/debts/{debt_id}", headers=headers)
    assert still.json()["current_balance"] == "4200.00"


def test_record_payment_uses_explicit_account_when_no_funding(
    client: TestClient, db: Engine
) -> None:
    headers = _admin_headers(client)
    account_id = _seed_owned_account(db)
    created = client.post("/api/debts", headers=headers, json=_chase_payload())
    debt_id = created.json()["id"]

    paid = client.post(
        f"/api/debts/{debt_id}/payments",
        headers=headers,
        json={"amount": "25.00", "account_id": account_id},
    )
    assert paid.status_code == 200, paid.text
    assert paid.json()["current_balance"] == "4175.00"

    listed = client.get("/api/ledger", headers=headers, params={"account_id": account_id})
    payments = [
        row
        for row in listed.json()["entries"]
        if row.get("debt_id") == debt_id and row["amount"] == "-25.00" and row["status"] == "cleared"
    ]
    assert len(payments) == 1
    assert payments[0]["account_id"] == account_id


def test_record_payment_that_clears_balance_quietly_archives(
    client: TestClient, db: Engine
) -> None:
    headers = _admin_headers(client)
    account_id = _seed_owned_account(db)
    created = client.post(
        "/api/debts",
        headers=headers,
        json=_chase_payload(current_balance="250.00", funding_account_id=account_id),
    )
    debt_id = created.json()["id"]

    paid = client.post(
        f"/api/debts/{debt_id}/payments",
        headers=headers,
        json={"amount": "250.00"},
    )
    assert paid.status_code == 200, paid.text
    body = paid.json()
    assert body["current_balance"] == "0.00"
    assert body["status"] == "paid_off"
    assert body["archived_at"] is not None
    assert "congrat" not in paid.text.lower()
    assert "celebrat" not in paid.text.lower()

    active = client.get("/api/debts", headers=headers)
    assert [row["id"] for row in active.json()["debts"]] == []

    archive = client.get("/api/debts?view=archive", headers=headers)
    assert archive.status_code == 200
    archived = archive.json()["debts"]
    assert len(archived) == 1
    assert archived[0]["id"] == debt_id
    assert archived[0]["status"] == "paid_off"

    with db.connect() as conn:
        exists = conn.execute(
            text("SELECT status, current_balance FROM debts WHERE id = :id"),
            {"id": debt_id},
        ).mappings().one()
    assert exists["status"] == "paid_off"
    assert str(exists["current_balance"]) == "0.00"


def test_record_payment_larger_than_balance_is_rejected(client: TestClient, db: Engine) -> None:
    headers = _admin_headers(client)
    account_id = _seed_owned_account(db)
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO statements (account_id, period_end, ending_balance)
                VALUES (:account_id, '2026-08-01', 1000.00)
                """
            ),
            {"account_id": account_id},
        )
    created = client.post(
        "/api/debts",
        headers=headers,
        json=_chase_payload(funding_account_id=account_id),
    )
    debt_id = created.json()["id"]

    before = client.get(f"/api/accounts/{account_id}/balance", headers=headers)
    assert before.status_code == 200, before.text
    available_before = before.json()["available"]

    paid = client.post(
        f"/api/debts/{debt_id}/payments",
        headers=headers,
        json={"amount": "999999"},
    )
    assert paid.status_code == 400, paid.text
    assert "remaining" in paid.json()["detail"].lower()

    still = client.get(f"/api/debts/{debt_id}", headers=headers)
    assert still.status_code == 200, still.text
    assert still.json()["current_balance"] == "4200.00"
    assert still.json()["status"] == "active"
    assert still.json()["archived_at"] is None

    listed = client.get("/api/ledger", headers=headers, params={"account_id": account_id})
    assert listed.status_code == 200, listed.text
    oversize = [
        row
        for row in listed.json()["entries"]
        if row.get("debt_id") == debt_id
        and row["status"] == "cleared"
        and row["amount"] == "-999999.00"
    ]
    assert oversize == []

    after = client.get(f"/api/accounts/{account_id}/balance", headers=headers)
    assert after.status_code == 200, after.text
    assert after.json()["available"] == available_before


def test_record_payment_one_cent_over_balance_is_rejected(client: TestClient, db: Engine) -> None:
    headers = _admin_headers(client)
    account_id = _seed_owned_account(db)
    created = client.post(
        "/api/debts",
        headers=headers,
        json=_chase_payload(funding_account_id=account_id),
    )
    debt_id = created.json()["id"]

    paid = client.post(
        f"/api/debts/{debt_id}/payments",
        headers=headers,
        json={"amount": "4200.01"},
    )
    assert paid.status_code == 400, paid.text
    assert "remaining" in paid.json()["detail"].lower()
    still = client.get(f"/api/debts/{debt_id}", headers=headers)
    assert still.json()["current_balance"] == "4200.00"
    assert still.json()["status"] == "active"


def test_mark_paid_off_archives_without_delete(client: TestClient, db: Engine) -> None:
    headers = _admin_headers(client)
    created = client.post("/api/debts", headers=headers, json=_chase_payload())
    debt_id = created.json()["id"]

    patched = client.patch(
        f"/api/debts/{debt_id}",
        headers=headers,
        json={"status": "paid_off"},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["status"] == "paid_off"
    assert patched.json()["archived_at"] is not None

    active = client.get("/api/debts", headers=headers)
    assert active.json()["debts"] == []

    archive = client.get("/api/debts?view=archive", headers=headers)
    assert [row["id"] for row in archive.json()["debts"]] == [debt_id]

    deleted = client.delete(f"/api/debts/{debt_id}", headers=headers)
    assert deleted.status_code in {404, 405}

    with db.connect() as conn:
        row = conn.execute(
            text("SELECT id FROM debts WHERE id = :id"),
            {"id": debt_id},
        ).fetchone()
    assert row is not None


def test_paused_stays_in_active_not_archive(client: TestClient) -> None:
    headers = _admin_headers(client)
    created = client.post("/api/debts", headers=headers, json=_chase_payload())
    debt_id = created.json()["id"]

    paused = client.patch(
        f"/api/debts/{debt_id}",
        headers=headers,
        json={"status": "paused"},
    )
    assert paused.status_code == 200
    assert paused.json()["status"] == "paused"
    assert paused.json()["archived_at"] is None

    active = client.get("/api/debts", headers=headers)
    assert [row["id"] for row in active.json()["debts"]] == [debt_id]
    archive = client.get("/api/debts?view=archive", headers=headers)
    assert archive.json()["debts"] == []


def _invite_viewer(client: TestClient, headers: dict[str, str], account_ids: list[int]) -> dict[str, str]:
    created = client.post(
        "/api/admin/users",
        headers=headers,
        json={
            "username": "partner",
            "email": "partner@example.com",
            "password": "ViewerPassword123!",
            "role": "viewer",
            "account_ids": account_ids,
        },
    )
    assert created.status_code == 200, created.text
    return _login(client, "partner", "ViewerPassword123!")


def _active_debt_ids(client: TestClient, headers: dict[str, str]) -> list[int]:
    listed = client.get("/api/debts", headers=headers)
    assert listed.status_code == 200, listed.text
    return [row["id"] for row in listed.json()["debts"]]


def test_viewer_with_account_access_lists_same_active_debts_as_admin(
    client: TestClient, db: Engine
) -> None:
    admin = _admin_headers(client)
    checking = _seed_owned_account(db)
    viewer = _invite_viewer(client, admin, [checking])

    chase = client.post("/api/debts", headers=admin, json=_chase_payload(funding_account_id=checking))
    car = client.post(
        "/api/debts",
        headers=admin,
        json={
            "name": "Car loan",
            "type": "loan",
            "current_balance": "12800.00",
            "apr": "6.49",
            "minimum_payment": "310.00",
            "due_day": 8,
            "funding_account_id": checking,
        },
    )
    paid = client.post(
        "/api/debts",
        headers=admin,
        json=_chase_payload(
            name="Paid card",
            funding_account_id=checking,
            current_balance="0.00",
            status="paid_off",
        ),
    )
    assert chase.status_code == 200, chase.text
    assert car.status_code == 200, car.text
    assert paid.status_code == 200, paid.text

    household_active = sorted([chase.json()["id"], car.json()["id"]])
    assert _active_debt_ids(client, admin) == household_active
    assert _active_debt_ids(client, viewer) == household_active

    patched = client.patch(
        f"/api/debts/{chase.json()['id']}",
        headers=viewer,
        json={"current_balance": "1.00"},
    )
    assert patched.status_code == 403


def test_inviting_viewer_grants_existing_funding_account_debts(
    client: TestClient, db: Engine
) -> None:
    admin = _admin_headers(client)
    checking = _seed_owned_account(db)
    created = client.post("/api/debts", headers=admin, json=_chase_payload(funding_account_id=checking))
    assert created.status_code == 200, created.text
    debt_id = created.json()["id"]

    viewer = _invite_viewer(client, admin, [checking])
    assert _active_debt_ids(client, viewer) == [debt_id]
    assert _active_debt_ids(client, admin) == [debt_id]


def test_viewer_cannot_create_or_update_debt(client: TestClient, db: Engine) -> None:
    admin = _admin_headers(client)
    created = client.post("/api/debts", headers=admin, json=_chase_payload())
    debt_id = created.json()["id"]

    with db.begin() as conn:
        user_id = conn.execute(
            text(
                """
                INSERT INTO users (username, email, password_hash, role, is_active)
                VALUES ('houseviewer', 'houseviewer@example.com', :password_hash, 'viewer', true)
                RETURNING id
                """
            ),
            {"password_hash": hash_password("ViewerPassword123!")},
        ).scalar_one()
        conn.execute(
            text("INSERT INTO user_debts (user_id, debt_id) VALUES (:user_id, :debt_id)"),
            {"user_id": user_id, "debt_id": debt_id},
        )

    viewer = _login(client, "houseviewer", "ViewerPassword123!")
    listed = client.get("/api/debts", headers=viewer)
    assert listed.status_code == 200
    assert listed.json()["debts"][0]["id"] == debt_id

    created = client.post("/api/debts", headers=viewer, json=_chase_payload(name="Medical"))
    assert created.status_code == 403

    patched = client.patch(
        f"/api/debts/{debt_id}",
        headers=viewer,
        json={"current_balance": "1.00"},
    )
    assert patched.status_code == 403

    paid = client.post(
        f"/api/debts/{debt_id}/payments",
        headers=viewer,
        json={"amount": "10.00"},
    )
    assert paid.status_code == 403


def test_funding_account_must_be_owned(client: TestClient, db: Engine) -> None:
    headers = _admin_headers(client)
    owned = _seed_owned_account(db)
    with db.begin() as conn:
        foreign = conn.execute(
            text(
                """
                INSERT INTO accounts (name, type, active)
                VALUES ('Someone Else', 'checking', true)
                RETURNING id
                """
            )
        ).scalar_one()

    linked = client.post(
        "/api/debts",
        headers=headers,
        json=_chase_payload(funding_account_id=owned),
    )
    assert linked.status_code == 200, linked.text
    assert linked.json()["funding_account_id"] == owned

    denied = client.post(
        "/api/debts",
        headers=headers,
        json=_chase_payload(name="Foreign funded", funding_account_id=foreign),
    )
    assert denied.status_code == 403


def test_negative_balance_and_payment_rejected(client: TestClient) -> None:
    headers = _admin_headers(client)
    created = client.post("/api/debts", headers=headers, json=_chase_payload())
    debt_id = created.json()["id"]

    negative = client.patch(
        f"/api/debts/{debt_id}",
        headers=headers,
        json={"current_balance": "-1.00"},
    )
    assert negative.status_code == 400

    zero_pay = client.post(
        f"/api/debts/{debt_id}/payments",
        headers=headers,
        json={"amount": "0.00"},
    )
    assert zero_pay.status_code == 400

    out = client.post(
        f"/api/debts/{debt_id}/payments",
        headers=headers,
        json={"amount": "-10.00"},
    )
    assert out.status_code == 400


def test_debt_money_rejects_a_third_decimal_and_an_amount_past_the_cap(
    client: TestClient, db: Engine
) -> None:
    headers = _admin_headers(client)
    account_id = _seed_owned_account(db)
    balance = client.post(
        "/api/debts",
        headers=headers,
        json=_chase_payload(current_balance="1000000.01"),
    )
    assert balance.status_code == 400, balance.text
    assert balance.json()["detail"] == "Amount must be at most 1,000,000.00."
    minimum = client.post(
        "/api/debts",
        headers=headers,
        json=_chase_payload(minimum_payment="1.239"),
    )
    assert minimum.status_code == 400, minimum.text
    assert minimum.json()["detail"] == "Use at most 2 decimal places."
    created = client.post(
        "/api/debts",
        headers=headers,
        json=_chase_payload(funding_account_id=account_id),
    )
    assert created.status_code == 200, created.text
    debt_id = created.json()["id"]
    paid = client.post(
        f"/api/debts/{debt_id}/payments",
        headers=headers,
        json={"amount": "1000000.01"},
    )
    assert paid.status_code == 400, paid.text
    assert paid.json()["detail"] == "Amount must be at most 1,000,000.00."
    cents = client.post(
        f"/api/debts/{debt_id}/payments",
        headers=headers,
        json={"amount": "1.239"},
    )
    assert cents.status_code == 400, cents.text
    assert cents.json()["detail"] == "Use at most 2 decimal places."
    listed = client.get("/api/ledger", headers=headers, params={"account_id": account_id})
    amounts = {row["amount"] for row in listed.json()["entries"]}
    assert "-1000000.01" not in amounts
    assert "-1.24" not in amounts
    still = client.get(f"/api/debts/{debt_id}", headers=headers)
    assert still.json()["current_balance"] == "4200.00"
