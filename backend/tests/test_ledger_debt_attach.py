"""NMR-342: explicit Applies-to-debt attach. Cleared + linked updates the stored liability."""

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
                VALUES (:account_id, '2026-08-01', 1000.00)
                """
            ),
            {"account_id": account_id},
        )
    return account_id


def _create_debt(client: TestClient, headers: dict[str, str], **overrides: object) -> dict[str, object]:
    body: dict[str, object] = {
        "name": "Chase Sapphire",
        "type": "credit_card",
        "current_balance": "4200.00",
        "apr": "22.90",
        "minimum_payment": "95.00",
        "due_day": 18,
    }
    body.update(overrides)
    created = client.post("/api/debts", headers=headers, json=body)
    assert created.status_code == 200, created.text
    return created.json()


def _create_entry(
    client: TestClient,
    headers: dict[str, str],
    account_id: int,
    **overrides: object,
) -> dict[str, object]:
    body: dict[str, object] = {
        "account_id": account_id,
        "amount": "-250.00",
        "occurred_on": "2026-09-04",
        "payee": "Chase payment",
        "status": "planned",
        "splits": [{"category": "Transfer", "amount": "250.00"}],
    }
    body.update(overrides)
    created = client.post("/api/ledger", headers=headers, json=body)
    assert created.status_code == 200, created.text
    return created.json()["entry"]


def test_create_cleared_entry_with_debt_id_reduces_balance(client: TestClient, db: Engine) -> None:
    headers = _admin_headers(client)
    account_id = _seed_owned_account(db)
    debt = _create_debt(client, headers)
    entry = _create_entry(
        client,
        headers,
        account_id,
        status="cleared",
        debt_id=debt["id"],
        splits=[{"category": "Debt", "amount": "250.00"}],
    )

    assert entry["debt_id"] == debt["id"]
    assert entry["debt_name"] == "Chase Sapphire"
    assert entry["debt_applied_amount"] == "250.00"
    assert client.get(f"/api/debts/{debt['id']}", headers=headers).json()["current_balance"] == "3950.00"


def test_create_planned_entry_with_debt_id_does_not_reduce_balance(
    client: TestClient, db: Engine
) -> None:
    headers = _admin_headers(client)
    account_id = _seed_owned_account(db)
    debt = _create_debt(client, headers)
    entry = _create_entry(
        client,
        headers,
        account_id,
        status="planned",
        debt_id=debt["id"],
        splits=[{"category": "Debt", "amount": "250.00"}],
    )

    assert entry["debt_id"] == debt["id"]
    assert entry["debt_applied_amount"] in {None, "0.00"}
    assert client.get(f"/api/debts/{debt['id']}", headers=headers).json()["current_balance"] == "4200.00"


def test_patch_debt_id_persists_without_guessing_from_category(client: TestClient, db: Engine) -> None:
    headers = _admin_headers(client)
    account_id = _seed_owned_account(db)
    debt = _create_debt(client, headers)
    entry = _create_entry(client, headers, account_id)

    assert entry["debt_id"] is None
    assert entry["debt_name"] is None

    patched = client.patch(
        f"/api/ledger/{entry['id']}",
        headers=headers,
        json={"debt_id": debt["id"]},
    )
    assert patched.status_code == 200, patched.text
    body = patched.json()["entry"]
    assert body["debt_id"] == debt["id"]
    assert body["debt_name"] == "Chase Sapphire"
    assert body["status"] == "planned"
    assert body["splits"][0]["category"] == "Transfer"

    listed = client.get("/api/ledger", headers=headers, params={"account_id": account_id})
    assert listed.json()["entries"][0]["debt_id"] == debt["id"]
    assert listed.json()["entries"][0]["debt_name"] == "Chase Sapphire"

    still = client.get(f"/api/debts/{debt['id']}", headers=headers)
    assert still.json()["current_balance"] == "4200.00"


def test_cleared_linked_outflow_reduces_debt_balance_and_ticks_progress(
    client: TestClient, db: Engine
) -> None:
    headers = _admin_headers(client)
    account_id = _seed_owned_account(db)
    debt = _create_debt(client, headers)
    entry = _create_entry(client, headers, account_id, status="cleared")

    patched = client.patch(
        f"/api/ledger/{entry['id']}",
        headers=headers,
        json={"debt_id": debt["id"]},
    )
    assert patched.status_code == 200, patched.text
    body = patched.json()["entry"]
    assert body["debt_id"] == debt["id"]
    assert body["debt_applied_amount"] == "250.00"

    fetched = client.get(f"/api/debts/{debt['id']}", headers=headers)
    assert fetched.json()["current_balance"] == "3950.00"
    assert fetched.json()["status"] == "active"

    again = client.patch(
        f"/api/ledger/{entry['id']}",
        headers=headers,
        json={"debt_id": debt["id"], "status": "cleared", "amount": "-250.00"},
    )
    assert again.status_code == 200, again.text
    assert again.json()["entry"]["debt_applied_amount"] == "250.00"
    assert client.get(f"/api/debts/{debt['id']}", headers=headers).json()["current_balance"] == "3950.00"


def test_unlinked_cleared_spend_leaves_debt_unchanged(client: TestClient, db: Engine) -> None:
    headers = _admin_headers(client)
    account_id = _seed_owned_account(db)
    debt = _create_debt(client, headers)
    entry = _create_entry(
        client,
        headers,
        account_id,
        status="cleared",
        payee="Groceries",
        splits=[{"category": "Groceries", "amount": "250.00"}],
    )

    patched = client.patch(
        f"/api/ledger/{entry['id']}",
        headers=headers,
        json={"payee": "Publix"},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["entry"]["debt_id"] is None
    assert client.get(f"/api/debts/{debt['id']}", headers=headers).json()["current_balance"] == "4200.00"


def test_clearing_linked_planned_applies_once_unclearing_reverses(client: TestClient, db: Engine) -> None:
    headers = _admin_headers(client)
    account_id = _seed_owned_account(db)
    debt = _create_debt(client, headers)
    entry = _create_entry(client, headers, account_id)

    linked = client.patch(
        f"/api/ledger/{entry['id']}",
        headers=headers,
        json={"debt_id": debt["id"]},
    )
    assert linked.status_code == 200
    assert linked.json()["entry"]["debt_applied_amount"] in {None, "0.00"}
    assert client.get(f"/api/debts/{debt['id']}", headers=headers).json()["current_balance"] == "4200.00"

    cleared = client.patch(
        f"/api/ledger/{entry['id']}",
        headers=headers,
        json={"status": "cleared"},
    )
    assert cleared.status_code == 200
    assert cleared.json()["entry"]["debt_applied_amount"] == "250.00"
    assert client.get(f"/api/debts/{debt['id']}", headers=headers).json()["current_balance"] == "3950.00"

    planned = client.patch(
        f"/api/ledger/{entry['id']}",
        headers=headers,
        json={"status": "planned"},
    )
    assert planned.status_code == 200
    assert planned.json()["entry"]["debt_applied_amount"] in {None, "0.00"}
    assert client.get(f"/api/debts/{debt['id']}", headers=headers).json()["current_balance"] == "4200.00"
    assert client.get(f"/api/debts/{debt['id']}", headers=headers).json()["status"] == "active"


def test_unlink_reverses_applied_payment(client: TestClient, db: Engine) -> None:
    headers = _admin_headers(client)
    account_id = _seed_owned_account(db)
    debt = _create_debt(client, headers)
    entry = _create_entry(client, headers, account_id, status="cleared")
    client.patch(f"/api/ledger/{entry['id']}", headers=headers, json={"debt_id": debt["id"]})
    assert client.get(f"/api/debts/{debt['id']}", headers=headers).json()["current_balance"] == "3950.00"

    unlinked = client.patch(
        f"/api/ledger/{entry['id']}",
        headers=headers,
        json={"debt_id": None},
    )
    assert unlinked.status_code == 200
    assert unlinked.json()["entry"]["debt_id"] is None
    assert unlinked.json()["entry"]["debt_applied_amount"] in {None, "0.00"}
    assert client.get(f"/api/debts/{debt['id']}", headers=headers).json()["current_balance"] == "4200.00"


def test_amount_change_while_cleared_and_linked_adjusts_delta(client: TestClient, db: Engine) -> None:
    headers = _admin_headers(client)
    account_id = _seed_owned_account(db)
    debt = _create_debt(client, headers)
    entry = _create_entry(client, headers, account_id, status="cleared")
    client.patch(f"/api/ledger/{entry['id']}", headers=headers, json={"debt_id": debt["id"]})

    resized = client.patch(
        f"/api/ledger/{entry['id']}",
        headers=headers,
        json={"amount": "-100.00", "splits": [{"category": "Transfer", "amount": "100.00"}]},
    )
    assert resized.status_code == 200, resized.text
    assert resized.json()["entry"]["debt_applied_amount"] == "100.00"
    assert client.get(f"/api/debts/{debt['id']}", headers=headers).json()["current_balance"] == "4100.00"


def test_cleared_linked_payment_that_zeros_debt_quietly_archives(client: TestClient, db: Engine) -> None:
    headers = _admin_headers(client)
    account_id = _seed_owned_account(db)
    debt = _create_debt(client, headers, current_balance="250.00")
    entry = _create_entry(client, headers, account_id, status="cleared")

    patched = client.patch(
        f"/api/ledger/{entry['id']}",
        headers=headers,
        json={"debt_id": debt["id"]},
    )
    assert patched.status_code == 200, patched.text
    body = client.get(f"/api/debts/{debt['id']}", headers=headers).json()
    assert body["current_balance"] == "0.00"
    assert body["status"] == "paid_off"
    assert body["archived_at"] is not None
    assert "congrat" not in patched.text.lower()
    assert "celebrat" not in patched.text.lower()
    assert "leftover" not in patched.text.lower()
    assert "trim" not in patched.text.lower()

    active = client.get("/api/debts", headers=headers)
    assert active.json()["debts"] == []
    archive = client.get("/api/debts?view=archive", headers=headers)
    assert archive.json()["debts"][0]["id"] == debt["id"]


def test_cannot_attach_another_users_debt(client: TestClient, db: Engine) -> None:
    admin = _admin_headers(client)
    account_id = _seed_owned_account(db)
    debt = _create_debt(client, admin)
    entry = _create_entry(client, admin, account_id, status="cleared")

    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO users (username, email, password_hash, role, is_active)
                VALUES ('other', 'other@example.com', :password_hash, 'owner', true)
                """
            ),
            {"password_hash": hash_password("OtherPassword123!")},
        )
    other = _login(client, "other", "OtherPassword123!")
    foreign_debt = _create_debt(client, other, name="Someone Else Card")

    denied = client.patch(
        f"/api/ledger/{entry['id']}",
        headers=admin,
        json={"debt_id": foreign_debt["id"]},
    )
    assert denied.status_code == 403
    assert client.get(f"/api/debts/{debt['id']}", headers=admin).json()["current_balance"] == "4200.00"
    listed = client.get("/api/ledger", headers=admin, params={"account_id": account_id})
    assert listed.json()["entries"][0]["debt_id"] is None


def test_delete_cleared_linked_entry_reverses_payment(client: TestClient, db: Engine) -> None:
    headers = _admin_headers(client)
    account_id = _seed_owned_account(db)
    debt = _create_debt(client, headers)
    entry = _create_entry(client, headers, account_id, status="cleared")
    client.patch(f"/api/ledger/{entry['id']}", headers=headers, json={"debt_id": debt["id"]})
    assert client.get(f"/api/debts/{debt['id']}", headers=headers).json()["current_balance"] == "3950.00"

    deleted = client.delete(f"/api/ledger/{entry['id']}", headers=headers, params={"confirm": "true"})
    assert deleted.status_code == 200, deleted.text
    assert client.get(f"/api/debts/{debt['id']}", headers=headers).json()["current_balance"] == "4200.00"


def test_positive_linked_amount_does_not_reduce_debt(client: TestClient, db: Engine) -> None:
    headers = _admin_headers(client)
    account_id = _seed_owned_account(db)
    debt = _create_debt(client, headers)
    entry = _create_entry(
        client,
        headers,
        account_id,
        amount="250.00",
        status="cleared",
        payee="Refund",
        splits=[{"category": "Transfer", "amount": "250.00"}],
    )

    patched = client.patch(
        f"/api/ledger/{entry['id']}",
        headers=headers,
        json={"debt_id": debt["id"]},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["entry"]["debt_id"] == debt["id"]
    assert patched.json()["entry"]["debt_applied_amount"] in {None, "0.00"}
    assert client.get(f"/api/debts/{debt['id']}", headers=headers).json()["current_balance"] == "4200.00"


def test_category_rule_does_not_attach_a_debt(client: TestClient, db: Engine) -> None:
    headers = _admin_headers(client)
    account_id = _seed_owned_account(db)
    _create_debt(client, headers)
    rule = client.post(
        "/api/category-rules",
        headers=headers,
        json={
            "match_text": "Chase payment",
            "match_type": "equals",
            "category": "Transfer",
            "account_id": account_id,
        },
    )
    assert rule.status_code == 200, rule.text

    entry = _create_entry(client, headers, account_id, splits=[], status="cleared")
    assert entry["splits"][0]["category"] == "Transfer"
    assert entry["debt_id"] is None
    listed = client.get("/api/debts", headers=headers)
    assert listed.json()["debts"][0]["current_balance"] == "4200.00"
