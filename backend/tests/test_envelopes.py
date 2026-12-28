"""NMR-267: envelopes + Ready to Assign. Income is planned and cleared, amount > 0."""

from decimal import Decimal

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
    return account_id


def _income(client: TestClient, headers: dict[str, str], account_id: int, occurred_on: str) -> None:
    created = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "3000.00",
            "occurred_on": occurred_on,
            "payee": "Paycheck",
            "status": "cleared",
        },
    )
    assert created.status_code == 200, created.text


def _envelopes(client: TestClient, headers: dict[str, str], account_id: int, month: str) -> dict:
    response = client.get(
        "/api/envelopes",
        headers=headers,
        params={"account_id": account_id, "month": month},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _assign(
    client: TestClient,
    headers: dict[str, str],
    account_id: int,
    month: str,
    assigned: str,
    category: str = "Groceries",
) -> None:
    response = client.put(
        "/api/envelopes",
        headers=headers,
        json={
            "account_id": account_id,
            "month": month,
            "category": category,
            "assigned": assigned,
        },
    )
    assert response.status_code == 200, response.text


def test_no_assignments_income_is_ready_to_assign(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income(client, headers, account_id, "2026-08-01")
    body = _envelopes(client, headers, account_id, "2026-08")
    assert Decimal(str(body["ready_to_assign"])) == Decimal("3000.00")
    assert body["envelopes"] == []


def test_income_splits_do_not_create_envelope_or_steal_rta(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    cleared = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "1000.00",
            "occurred_on": "2026-09-01",
            "payee": "CASH APP",
            "status": "cleared",
            "splits": [{"category": "Income", "amount": "1000.00"}],
        },
    )
    assert cleared.status_code == 200, cleared.text
    planned = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "7100.00",
            "occurred_on": "2026-09-04",
            "payee": "ACME PAYROLL",
            "status": "planned",
            "splits": [{"category": "Income", "amount": "7100.00"}],
        },
    )
    assert planned.status_code == 200, planned.text
    body = _envelopes(client, headers, account_id, "2026-09")
    assert Decimal(str(body["ready_to_assign"])) == Decimal("8100.00")
    assert body["envelopes"] == []


def test_assign_groceries_reduces_rta(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income(client, headers, account_id, "2026-08-01")
    _assign(client, headers, account_id, "2026-08", "2000.00")
    body = _envelopes(client, headers, account_id, "2026-08")
    assert Decimal(str(body["ready_to_assign"])) == Decimal("1000.00")
    groceries = body["envelopes"][0]
    assert groceries["category"] == "Groceries"
    assert Decimal(str(groceries["assigned"])) == Decimal("2000.00")
    assert Decimal(str(groceries["spent"])) == Decimal("0")
    assert Decimal(str(groceries["remaining"])) == Decimal("2000.00")


def test_spend_via_split_reduces_remaining_not_rta(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income(client, headers, account_id, "2026-08-01")
    _assign(client, headers, account_id, "2026-08", "2000.00")
    spent = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "-500.00",
            "occurred_on": "2026-08-10",
            "payee": "Costco",
            "status": "cleared",
            "splits": [{"category": "Groceries", "amount": "500.00"}],
        },
    )
    assert spent.status_code == 200, spent.text
    body = _envelopes(client, headers, account_id, "2026-08")
    groceries = next(row for row in body["envelopes"] if row["category"] == "Groceries")
    assert Decimal(str(groceries["spent"])) == Decimal("500.00")
    assert Decimal(str(groceries["remaining"])) == Decimal("1500.00")
    assert Decimal(str(body["ready_to_assign"])) == Decimal("1000.00")


def test_envelope_splits_cleared_and_planned_spent(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income(client, headers, account_id, "2026-09-01")
    _assign(client, headers, account_id, "2026-09", "100.00")
    cleared = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "-140.45",
            "occurred_on": "2026-09-02",
            "payee": "CASH ATM",
            "status": "cleared",
            "splits": [{"category": "Groceries", "amount": "140.45"}],
        },
    )
    assert cleared.status_code == 200, cleared.text
    planned = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "-44.00",
            "occurred_on": "2026-09-04",
            "payee": "ATM",
            "status": "planned",
            "splits": [{"category": "Groceries", "amount": "44.00"}],
        },
    )
    assert planned.status_code == 200, planned.text
    body = _envelopes(client, headers, account_id, "2026-09")
    groceries = next(row for row in body["envelopes"] if row["category"] == "Groceries")
    assert Decimal(str(groceries["spent"])) == Decimal("184.45")
    assert Decimal(str(groceries["spent_cleared"])) == Decimal("140.45")
    assert Decimal(str(groceries["spent_planned"])) == Decimal("44.00")
    assert groceries["activity"] == [
        {
            "payee": "CASH ATM",
            "occurred_on": "2026-09-02",
            "posted_on": None,
            "amount": "-140.45",
            "status": "cleared",
            "processing": False,
        },
        {
            "payee": "ATM",
            "occurred_on": "2026-09-04",
            "posted_on": None,
            "amount": "-44.00",
            "status": "planned",
            "processing": False,
        },
    ]


def test_planned_debt_tagged_spend_does_not_steal_rta_until_cleared(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income(client, headers, account_id, "2026-09-01")
    _assign(client, headers, account_id, "2026-09", "125.00", category="Debt")
    created = client.post(
        "/api/debts",
        headers=headers,
        json={
            "name": "Chase Sapphire",
            "type": "credit_card",
            "current_balance": "4095.00",
            "apr": "22.90",
            "minimum_payment": "95.00",
            "due_day": 18,
            "funding_account_id": account_id,
        },
    )
    assert created.status_code == 200, created.text
    debt_id = created.json()["id"]

    planned = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "-40.00",
            "occurred_on": "2026-09-11",
            "payee": "Chase Sapphire",
            "status": "planned",
            "debt_id": debt_id,
            "splits": [{"category": "Debt", "amount": "40.00"}],
        },
    )
    assert planned.status_code == 200, planned.text
    body = _envelopes(client, headers, account_id, "2026-09")
    debt_env = next(row for row in body["envelopes"] if row["category"] == "Debt")
    assert Decimal(str(debt_env["spent"])) == Decimal("0.00")
    assert Decimal(str(debt_env["spent_planned"])) == Decimal("0.00")
    assert Decimal(str(debt_env["remaining"])) == Decimal("125.00")
    assert Decimal(str(body["ready_to_assign"])) == Decimal("2875.00")
    assert client.get(f"/api/debts/{debt_id}", headers=headers).json()["current_balance"] == "4095.00"

    cleared = client.patch(
        f"/api/ledger/{planned.json()['entry']['id']}",
        headers=headers,
        json={"status": "cleared"},
    )
    assert cleared.status_code == 200, cleared.text
    after = _envelopes(client, headers, account_id, "2026-09")
    debt_after = next(row for row in after["envelopes"] if row["category"] == "Debt")
    assert Decimal(str(debt_after["spent"])) == Decimal("40.00")
    assert Decimal(str(debt_after["spent_cleared"])) == Decimal("40.00")
    assert Decimal(str(debt_after["remaining"])) == Decimal("85.00")
    assert Decimal(str(after["ready_to_assign"])) == Decimal("2875.00")
    assert client.get(f"/api/debts/{debt_id}", headers=headers).json()["current_balance"] == "4055.00"


def test_processing_import_spend_steals_rta(client: TestClient, db: Engine) -> None:
    """NMR-388: Processing already left the bank, so envelope overspend steals RTA."""
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income(client, headers, account_id, "2026-09-01")
    _assign(client, headers, account_id, "2026-09", "100.00", category="Shopping")
    imported = client.post(
        "/api/ledger/batch",
        headers=headers,
        json={
            "account_id": account_id,
            "import_key": "demo-bank-checking-processing",
            "default_status": "planned",
            "entries": [
                {
                    "client_id": "demo-shop",
                    "payee": "Amazon",
                    "amount": "-250.00",
                    "occurred_on": "2026-09-13",
                    "splits": [{"category": "Shopping", "amount": "250.00"}],
                }
            ],
        },
    )
    assert imported.status_code == 200, imported.text
    body = _envelopes(client, headers, account_id, "2026-09")
    shopping = next(row for row in body["envelopes"] if row["category"] == "Shopping")
    assert Decimal(str(shopping["spent_planned"])) == Decimal("250.00")
    assert Decimal(str(shopping["remaining"])) == Decimal("-150.00")
    assert Decimal(str(body["ready_to_assign"])) == Decimal("2750.00")


def test_manual_planned_spend_does_not_steal_rta(client: TestClient, db: Engine) -> None:
    """NMR-388: planned Shopping today reserves the envelope, not Ready to Assign."""
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income(client, headers, account_id, "2026-09-01")
    _assign(client, headers, account_id, "2026-09", "100.00", category="Shopping")
    planned = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "-999999.99",
            "occurred_on": "2026-09-13",
            "payee": "Peter huge oops",
            "status": "planned",
            "splits": [{"category": "Shopping", "amount": "999999.99"}],
        },
    )
    assert planned.status_code == 200, planned.text
    body = _envelopes(client, headers, account_id, "2026-09")
    shopping = next(row for row in body["envelopes"] if row["category"] == "Shopping")
    assert Decimal(str(shopping["spent_planned"])) == Decimal("999999.99")
    assert Decimal(str(shopping["spent_cleared"])) == Decimal("0.00")
    assert Decimal(str(shopping["spent"])) == Decimal("999999.99")
    assert Decimal(str(shopping["remaining"])) == Decimal("-999899.99")
    assert Decimal(str(body["ready_to_assign"])) == Decimal("2900.00")


def test_overspend_steals_from_rta(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income(client, headers, account_id, "2026-08-01")
    _assign(client, headers, account_id, "2026-08", "2000.00")
    spent = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "-2200.00",
            "occurred_on": "2026-08-10",
            "payee": "Costco",
            "status": "cleared",
            "splits": [{"category": "Groceries", "amount": "2200.00"}],
        },
    )
    assert spent.status_code == 200, spent.text
    body = _envelopes(client, headers, account_id, "2026-08")
    groceries = next(row for row in body["envelopes"] if row["category"] == "Groceries")
    assert Decimal(str(groceries["remaining"])) == Decimal("-200.00")
    assert Decimal(str(body["ready_to_assign"])) == Decimal("800.00")


def test_unassigned_rta_rolls_into_next_month_preview(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income(client, headers, account_id, "2026-08-01")
    _assign(client, headers, account_id, "2026-08", "2600.00")
    august = _envelopes(client, headers, account_id, "2026-08")
    assert Decimal(str(august["ready_to_assign"])) == Decimal("400.00")
    september = _envelopes(client, headers, account_id, "2026-09")
    assert Decimal(str(september["ready_to_assign"])) == Decimal("3000.00")
    assert Decimal(str(september["from_last_month"])) == Decimal("3000.00")
    assert Decimal(str(september["month_income"])) == Decimal("0")


def test_statement_month_does_not_inherit_pre_statement_leftover(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income(client, headers, account_id, "2026-08-01")
    recorded = client.post(
        "/api/statements",
        headers=headers,
        json={
            "account_id": account_id,
            "period_end": "2026-09-01",
            "ending_balance": "1500.00",
        },
    )
    assert recorded.status_code == 200, recorded.text
    _income(client, headers, account_id, "2026-09-02")
    _assign(client, headers, account_id, "2026-09", "2000.00")
    september = _envelopes(client, headers, account_id, "2026-09")
    assert Decimal(str(september["month_income"])) == Decimal("3000.00")
    assert Decimal(str(september["from_last_month"])) == Decimal("3000.00")
    assert Decimal(str(september["ready_to_assign"])) == Decimal("4000.00")
    august = _envelopes(client, headers, account_id, "2026-08")
    assert Decimal(str(august["ready_to_assign"])) == Decimal("3000.00")


def test_linked_transfer_does_not_count_as_envelope_spend(client: TestClient, db: Engine) -> None:
    checking = _seed_account(db)
    with db.begin() as conn:
        savings = conn.execute(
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
            {"user_id": admin_id, "account_id": savings},
        )
    headers = _admin_headers(client)
    _income(client, headers, checking, "2026-09-01")
    _assign(client, headers, checking, "2026-09", "200.00")
    groceries = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": checking,
            "amount": "-40.00",
            "occurred_on": "2026-09-03",
            "payee": "Publix",
            "status": "cleared",
            "splits": [{"category": "Groceries", "amount": "40.00"}],
        },
    )
    assert groceries.status_code == 200, groceries.text
    transfer = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": checking,
            "amount": "-200.00",
            "occurred_on": "2026-09-04",
            "payee": "Transfer to Ally Savings",
            "status": "cleared",
            "transfer_account_id": savings,
            "splits": [{"category": "Transfer", "amount": "200.00"}],
        },
    )
    assert transfer.status_code == 200, transfer.text
    assert transfer.json()["entry"]["linked_entry_id"]

    body = _envelopes(client, headers, checking, "2026-09")
    grocery = next(row for row in body["envelopes"] if row["category"] == "Groceries")
    assert Decimal(str(grocery["spent"])) == Decimal("40.00")
    assert Decimal(str(grocery["remaining"])) == Decimal("160.00")
    transfer_env = next(row for row in body["envelopes"] if row["category"] == "Transfer")
    assert Decimal(str(transfer_env["spent"])) == Decimal("200.00")
    assert [item["payee"] for item in transfer_env["activity"]] == ["Transfer to Ally Savings"]
    assert Decimal(str(body["ready_to_assign"])) == Decimal("2800.00")

    deleted = client.delete(f"/api/ledger/{transfer.json()['entry']['id']}", headers=headers, params={"confirm": "true"})
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["deleted_linked"]["id"] == transfer.json()["entry"]["linked"]["id"]


def test_transfer_envelope_lists_linked_and_unlinked_rows(client: TestClient, db: Engine) -> None:
    checking = _seed_account(db)
    with db.begin() as conn:
        business = conn.execute(
            text(
                """
                INSERT INTO accounts (name, type, active)
                VALUES ('Business Checking', 'checking', true)
                RETURNING id
                """
            )
        ).scalar_one()
        admin_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        conn.execute(
            text("INSERT INTO user_accounts (user_id, account_id) VALUES (:user_id, :account_id)"),
            {"user_id": admin_id, "account_id": business},
        )
    headers = _admin_headers(client)
    _income(client, headers, checking, "2026-09-01")
    _assign(client, headers, checking, "2026-09", "200.00")
    _assign(client, headers, checking, "2026-09", "800.00", category="Transfer")
    linked = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": checking,
            "amount": "-300.00",
            "occurred_on": "2026-09-19",
            "payee": "Transfer to Business Checking",
            "status": "planned",
            "transfer_account_id": business,
            "splits": [{"category": "Transfer", "amount": "300.00"}],
        },
    )
    assert linked.status_code == 200, linked.text
    assert linked.json()["entry"]["linked_entry_id"]
    unlinked = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": checking,
            "amount": "-500.00",
            "occurred_on": "2026-09-30",
            "payee": "Transfer to Personal Savings",
            "status": "planned",
            "splits": [{"category": "Transfer", "amount": "500.00"}],
        },
    )
    assert unlinked.status_code == 200, unlinked.text

    body = _envelopes(client, headers, checking, "2026-09")
    transfer_env = next(row for row in body["envelopes"] if row["category"] == "Transfer")
    assert Decimal(str(transfer_env["assigned"])) == Decimal("800.00")
    assert Decimal(str(transfer_env["spent"])) == Decimal("800.00")
    assert Decimal(str(transfer_env["spent_planned"])) == Decimal("800.00")
    assert Decimal(str(transfer_env["remaining"])) == Decimal("0.00")
    assert [item["payee"] for item in transfer_env["activity"]] == [
        "Transfer to Business Checking",
        "Transfer to Personal Savings",
    ]
    assert Decimal(str(body["ready_to_assign"])) == Decimal("2000.00")


def test_unassigned_transfer_overspend_does_not_steal_rta(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income(client, headers, account_id, "2026-09-01")
    _assign(client, headers, account_id, "2026-09", "200.00")
    created = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "-500.00",
            "occurred_on": "2026-09-30",
            "payee": "Transfer to Personal Savings",
            "status": "planned",
            "splits": [{"category": "Transfer", "amount": "500.00"}],
        },
    )
    assert created.status_code == 200, created.text
    body = _envelopes(client, headers, account_id, "2026-09")
    transfer_env = next(row for row in body["envelopes"] if row["category"] == "Transfer")
    assert Decimal(str(transfer_env["spent"])) == Decimal("500.00")
    assert Decimal(str(transfer_env["remaining"])) == Decimal("-500.00")
    assert Decimal(str(body["ready_to_assign"])) == Decimal("2800.00")


def test_return_lowers_assigned_and_puts_the_money_back_in_ready_to_assign(
    client: TestClient, db: Engine
) -> None:
    """A Return of $130 is a lower non-negative assigned, not a negative balance."""
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income(client, headers, account_id, "2026-09-01")
    _assign(client, headers, account_id, "2026-09", "260.00")
    before = _envelopes(client, headers, account_id, "2026-09")
    response = client.put(
        "/api/envelopes",
        headers=headers,
        json={
            "account_id": account_id,
            "month": "2026-09",
            "category": "Groceries",
            "assigned": "130.00",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    groceries = next(row for row in body["envelopes"] if row["category"] == "Groceries")
    assert Decimal(str(groceries["assigned"])) == Decimal("130.00")
    assert Decimal(str(body["ready_to_assign"])) == Decimal(str(before["ready_to_assign"])) + Decimal("130.00")


def test_negative_assigned_is_rejected_and_does_not_change_the_envelope(
    client: TestClient, db: Engine
) -> None:
    """Typing a negative assignment is not a stored balance. The 400 names the rule."""
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income(client, headers, account_id, "2026-09-01")
    _assign(client, headers, account_id, "2026-09", "260.00")
    before = _envelopes(client, headers, account_id, "2026-09")
    response = client.put(
        "/api/envelopes",
        headers=headers,
        json={
            "account_id": account_id,
            "month": "2026-09",
            "category": "Groceries",
            "assigned": "-130.00",
        },
    )
    assert response.status_code == 400, response.text
    assert response.json()["detail"] == "assigned must be >= 0"
    after = _envelopes(client, headers, account_id, "2026-09")
    groceries = next(row for row in after["envelopes"] if row["category"] == "Groceries")
    assert Decimal(str(groceries["assigned"])) == Decimal("260.00")
    assert Decimal(str(after["ready_to_assign"])) == Decimal(str(before["ready_to_assign"]))


def test_envelopes_idor(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO users (username, email, password_hash, role, is_active)
                VALUES ('stranger', 'stranger@example.com', :password_hash, 'viewer', true)
                """
            ),
            {"password_hash": hash_password("StrangerPassword123!")},
        )
    stranger = {
        "Authorization": (
            "Bearer "
            + client.post(
                "/api/auth/login",
                json={"username": "stranger", "password": "StrangerPassword123!"},
            ).json()["access_token"]
        )
    }
    listed = client.get(
        "/api/envelopes",
        headers=stranger,
        params={"account_id": account_id, "month": "2026-08"},
    )
    assert listed.status_code == 403
    assigned = client.put(
        "/api/envelopes",
        headers=stranger,
        json={"account_id": account_id, "month": "2026-08", "category": "Groceries", "assigned": "1.00"},
    )
    assert assigned.status_code == 403


def test_envelope_assigned_rejects_a_third_decimal_and_an_amount_past_the_cap(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    over = client.put(
        "/api/envelopes",
        headers=headers,
        json={
            "account_id": account_id,
            "month": "2026-09",
            "category": "Groceries",
            "assigned": "1000000.01",
        },
    )
    assert over.status_code == 400, over.text
    assert over.json()["detail"] == "Amount must be at most 1,000,000.00."
    cents = client.put(
        "/api/envelopes",
        headers=headers,
        json={
            "account_id": account_id,
            "month": "2026-09",
            "category": "Groceries",
            "assigned": "1.239",
        },
    )
    assert cents.status_code == 400, cents.text
    assert cents.json()["detail"] == "Use at most 2 decimal places."
    stored = client.get(
        "/api/envelopes",
        headers=headers,
        params={"account_id": account_id, "month": "2026-09"},
    )
    assert stored.status_code == 200, stored.text
    assert stored.json()["envelopes"] == []


def test_remove_envelope_returns_assigned_to_rta_and_only_affects_target_month(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income(client, headers, account_id, "2026-11-01")
    _income(client, headers, account_id, "2026-12-01")
    _assign(client, headers, account_id, "2026-11", "100.00", category="Dining Out")
    _assign(client, headers, account_id, "2026-12", "500.00", category="Groceries")
    _assign(client, headers, account_id, "2026-12", "150.00", category="Dining Out")
    _assign(client, headers, account_id, "2026-12", "175.00", category="Dining Out")

    before = _envelopes(client, headers, account_id, "2026-12")
    before_rta = Decimal(str(before["ready_to_assign"]))

    removed = client.delete(
        "/api/envelopes",
        headers=headers,
        params={"account_id": account_id, "month": "2026-12", "category": "Dining Out"},
    )
    assert removed.status_code == 200, removed.text
    body = removed.json()
    categories = [row["category"] for row in body["envelopes"]]
    assert "Dining Out" not in categories
    assert "Groceries" in categories
    assert Decimal(str(body["ready_to_assign"])) == before_rta + Decimal("175.00")

    nov = _envelopes(client, headers, account_id, "2026-11")
    nov_dining = next(row for row in nov["envelopes"] if row["category"] == "Dining Out")
    assert Decimal(str(nov_dining["assigned"])) == Decimal("100.00")

    history = client.get(
        "/api/envelopes/history",
        headers=headers,
        params={"account_id": account_id, "month": "2026-12", "category": "Dining Out"},
    )
    assert history.status_code == 200, history.text
    entries = history.json()["history"]
    assert Decimal(str(entries[-1]["previous_assigned"])) == Decimal("175.00")
    assert Decimal(str(entries[-1]["new_assigned"])) == Decimal("0.00")


def test_remove_zero_assigned_envelope_removes_row(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income(client, headers, account_id, "2026-12-01")
    _assign(client, headers, account_id, "2026-12", "0.00", category="Hobbies")

    before = _envelopes(client, headers, account_id, "2026-12")
    assert [row["category"] for row in before["envelopes"]] == ["Hobbies"]

    removed = client.delete(
        "/api/envelopes",
        headers=headers,
        params={"account_id": account_id, "month": "2026-12", "category": "Hobbies"},
    )
    assert removed.status_code == 200, removed.text
    body = removed.json()
    assert body["envelopes"] == []
    assert Decimal(str(body["ready_to_assign"])) == Decimal(str(before["ready_to_assign"]))


def test_remove_envelope_rejects_month_with_spent_activity_and_keeps_transactions(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income(client, headers, account_id, "2026-12-01")
    _assign(client, headers, account_id, "2026-12", "200.00", category="Dining Out")
    tx = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "-42.50",
            "occurred_on": "2026-12-10",
            "payee": "Corner Cafe",
            "status": "cleared",
            "splits": [{"category": "Dining Out", "amount": "42.50"}],
        },
    )
    assert tx.status_code == 200, tx.text

    blocked = client.delete(
        "/api/envelopes",
        headers=headers,
        params={"account_id": account_id, "month": "2026-12", "category": "Dining Out"},
    )
    assert blocked.status_code == 409, blocked.text
    assert "activity" in blocked.json()["detail"].lower()

    after = _envelopes(client, headers, account_id, "2026-12")
    dining = next(row for row in after["envelopes"] if row["category"] == "Dining Out")
    assert Decimal(str(dining["spent"])) == Decimal("42.50")
    with db.connect() as conn:
        count = conn.execute(
            text("SELECT COUNT(*) FROM ledger_entries WHERE account_id = :account_id AND payee = 'Corner Cafe'"),
            {"account_id": account_id},
        ).scalar_one()
    assert count == 1


def test_remove_envelope_rejects_locked_and_history_imported_months(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income(client, headers, account_id, "2026-10-01")
    _assign(client, headers, account_id, "2026-10", "150.00", category="Hobbies")

    with db.begin() as conn:
        conn.execute(
            text(
                """
                UPDATE budget_months
                SET history_imported = true
                WHERE account_id = :account_id AND month = DATE '2026-10-01'
                """
            ),
            {"account_id": account_id},
        )

    imported_resp = client.delete(
        "/api/envelopes",
        headers=headers,
        params={"account_id": account_id, "month": "2026-10", "category": "Hobbies"},
    )
    assert imported_resp.status_code == 409, imported_resp.text

    with db.begin() as conn:
        conn.execute(
            text(
                """
                UPDATE budget_months
                SET history_imported = false, locked_at = now()
                WHERE account_id = :account_id AND month = DATE '2026-10-01'
                """
            ),
            {"account_id": account_id},
        )

    locked_resp = client.delete(
        "/api/envelopes",
        headers=headers,
        params={"account_id": account_id, "month": "2026-10", "category": "Hobbies"},
    )
    assert locked_resp.status_code == 409, locked_resp.text


def test_remove_envelope_enforces_viewer_scope_and_validation(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income(client, headers, account_id, "2026-12-01")
    _assign(client, headers, account_id, "2026-12", "100.00", category="Hobbies")

    with db.begin() as conn:
        viewer_id = conn.execute(
            text(
                """
                INSERT INTO users (username, email, password_hash, role, is_active)
                VALUES ('viewer_env', 'viewer_env@example.com', :password_hash, 'viewer', true)
                RETURNING id
                """
            ),
            {"password_hash": hash_password("ViewerPassword123!")},
        ).scalar_one()
        conn.execute(
            text("INSERT INTO user_accounts (user_id, account_id) VALUES (:user_id, :account_id)"),
            {"user_id": viewer_id, "account_id": account_id},
        )
    viewer_headers = {
        "Authorization": "Bearer "
        + client.post(
            "/api/auth/login",
            json={"username": "viewer_env", "password": "ViewerPassword123!"},
        ).json()["access_token"]
    }

    denied = client.delete(
        "/api/envelopes",
        headers=viewer_headers,
        params={"account_id": account_id, "month": "2026-12", "category": "Hobbies"},
    )
    assert denied.status_code == 403

    missing = client.delete(
        "/api/envelopes",
        headers=headers,
        params={"account_id": account_id, "month": "2026-12", "category": "Nonexistent"},
    )
    assert missing.status_code == 404

    bad_month = client.delete(
        "/api/envelopes",
        headers=headers,
        params={"account_id": account_id, "month": "not-a-month", "category": "Hobbies"},
    )
    assert bad_month.status_code == 400

