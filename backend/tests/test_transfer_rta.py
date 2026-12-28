"""NMR-381: linked transfer inflows are RTA-neutral.

On-budget linked transfers (cleared or planned) are not household income.
Round-trip hops must not mint Ready to assign. External paychecks still do.
"""

from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _seed_account(engine: Engine, name: str, account_type: str = "checking") -> int:
    with engine.begin() as conn:
        account_id = conn.execute(
            text(
                """
                INSERT INTO accounts (name, type, active)
                VALUES (:name, :type, true)
                RETURNING id
                """
            ),
            {"name": name, "type": account_type},
        ).scalar_one()
        admin_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        conn.execute(
            text("INSERT INTO user_accounts (user_id, account_id) VALUES (:user_id, :account_id)"),
            {"user_id": admin_id, "account_id": account_id},
        )
    return account_id


def _envelopes(client: TestClient, headers: dict[str, str], account_id: int, month: str) -> dict:
    response = client.get(
        "/api/envelopes",
        headers=headers,
        params={"account_id": account_id, "month": month},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _rta(client: TestClient, headers: dict[str, str], account_id: int, month: str = "2026-09") -> Decimal:
    return Decimal(str(_envelopes(client, headers, account_id, month)["ready_to_assign"]))


def _transfer(
    client: TestClient,
    headers: dict[str, str],
    source_id: int,
    dest_id: int,
    amount: str,
    occurred_on: str,
    *,
    status: str = "cleared",
    dest_name: str,
) -> dict:
    created = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": source_id,
            "amount": f"-{amount}",
            "occurred_on": occurred_on,
            "payee": f"Transfer to {dest_name}",
            "status": status,
            "transfer_account_id": dest_id,
            "splits": [{"category": "Transfer", "amount": amount}],
        },
    )
    assert created.status_code == 200, created.text
    entry = created.json()["entry"]
    assert entry["linked_entry_id"]
    return entry


def test_linked_cleared_transfer_inflow_does_not_increase_destination_rta(
    client: TestClient, db: Engine
) -> None:
    checking = _seed_account(db, "Checking")
    savings = _seed_account(db, "Ally Savings", "savings")
    headers = _admin_headers(client)

    assert _rta(client, headers, checking) == Decimal("0.00")
    assert _rta(client, headers, savings) == Decimal("0.00")

    _transfer(client, headers, checking, savings, "75.00", "2026-09-12", dest_name="Ally Savings")

    assert _rta(client, headers, checking) == Decimal("0.00")
    assert _rta(client, headers, savings) == Decimal("0.00")


def test_reverse_linked_transfer_does_not_mint_checking_rta(client: TestClient, db: Engine) -> None:
    checking = _seed_account(db, "Checking")
    savings = _seed_account(db, "Ally Savings", "savings")
    headers = _admin_headers(client)
    _transfer(client, headers, checking, savings, "75.00", "2026-09-12", dest_name="Ally Savings")
    _transfer(client, headers, savings, checking, "75.00", "2026-09-12", dest_name="Checking")

    assert _rta(client, headers, checking) == Decimal("0.00")
    assert _rta(client, headers, savings) == Decimal("0.00")


def test_planned_linked_transfer_inflow_is_not_assignable_today(
    client: TestClient, db: Engine
) -> None:
    checking = _seed_account(db, "Checking")
    savings = _seed_account(db, "Ally Savings", "savings")
    headers = _admin_headers(client)
    _transfer(
        client,
        headers,
        checking,
        savings,
        "120.00",
        "2026-09-20",
        status="planned",
        dest_name="Ally Savings",
    )

    assert _rta(client, headers, checking) == Decimal("0.00")
    assert _rta(client, headers, savings) == Decimal("0.00")


def test_same_day_round_trip_hop_does_not_mint_rta(client: TestClient, db: Engine) -> None:
    checking = _seed_account(db, "Checking")
    savings = _seed_account(db, "Ally Savings", "savings")
    headers = _admin_headers(client)
    _transfer(client, headers, checking, savings, "40.00", "2026-09-12", dest_name="Ally Savings")
    _transfer(client, headers, savings, checking, "40.00", "2026-09-12", dest_name="Checking")

    assert _rta(client, headers, checking) == Decimal("0.00")
    assert _rta(client, headers, savings) == Decimal("0.00")


def test_paycheck_still_increases_rta(client: TestClient, db: Engine) -> None:
    checking = _seed_account(db, "Checking")
    savings = _seed_account(db, "Ally Savings", "savings")
    headers = _admin_headers(client)
    created = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": checking,
            "amount": "3000.00",
            "occurred_on": "2026-09-01",
            "payee": "Paycheck",
            "status": "cleared",
        },
    )
    assert created.status_code == 200, created.text
    _transfer(client, headers, checking, savings, "75.00", "2026-09-12", dest_name="Ally Savings")

    assert _rta(client, headers, checking) == Decimal("3000.00")
    assert _rta(client, headers, savings) == Decimal("0.00")
