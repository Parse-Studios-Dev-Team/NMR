"""NMR-544: Budget Guard proposes envelope moves, then applies that proposal."""

from datetime import date
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.auth.owner_write import OWNER_WRITE_REFUSAL
from client import NmrHttpClient
from tools import budget_guard_rebalance

PASSWORD = "EditorPassword123!"
TODAY = date(2026, 9, 24)
MONTH = "2026-09"


def _freeze(monkeypatch) -> None:
    def frozen() -> date:
        return TODAY

    for target in (
        "app.domain.balance.business_today",
        "app.domain.budget_math.business_today",
        "app.domain.budget_guard.business_today",
    ):
        monkeypatch.setattr(target, frozen)


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _seed_household(db: Engine) -> None:
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO accounts (id, name, type, active) VALUES
                    (11, 'Personal Savings', 'savings', true),
                    (12, 'Personal Checking', 'checking', true),
                    (13, 'Business Checking', 'checking', true)
                """
            )
        )
        conn.execute(
            text(
                """
                SELECT setval(
                    pg_get_serial_sequence('accounts', 'id'),
                    (SELECT MAX(id) FROM accounts)
                )
                """
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO user_accounts (user_id, account_id)
                SELECT users.id, granted.account_id
                FROM users
                CROSS JOIN (VALUES (11), (12)) AS granted(account_id)
                WHERE users.username = 'admin'
                ON CONFLICT DO NOTHING
                """
            )
        )


def _louis(client: TestClient) -> dict[str, str]:
    created = client.post(
        "/api/admin/users",
        headers=_admin_headers(client),
        json={
            "username": "louis",
            "email": "louis@example.com",
            "password": PASSWORD,
            "role": "editor",
            "account_ids": [11, 12],
        },
    )
    assert created.status_code == 200, created.text
    token = client.post(
        "/api/auth/login",
        json={"username": "louis", "password": PASSWORD},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _assign(client: TestClient, headers: dict[str, str], category: str, assigned: str) -> None:
    response = client.put(
        "/api/envelopes",
        headers=headers,
        json={"account_id": 12, "month": MONTH, "category": category, "assigned": assigned},
    )
    assert response.status_code == 200, response.text


def _spend(client: TestClient, headers: dict[str, str], category: str, amount: str, payee: str) -> None:
    response = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": 12,
            "amount": f"-{amount}",
            "occurred_on": "2026-09-02",
            "posted_on": "2026-09-02",
            "payee": payee,
            "status": "cleared",
            "splits": [{"category": category, "amount": amount}],
        },
    )
    assert response.status_code == 200, response.text


def _assigned(client: TestClient, headers: dict[str, str]) -> dict[str, str]:
    response = client.get(
        "/api/envelopes",
        headers=headers,
        params={"account_id": 12, "month": MONTH},
    )
    assert response.status_code == 200, response.text
    return {row["category"]: row["assigned"] for row in response.json()["envelopes"]}


def _ledger_count(db: Engine) -> int:
    with db.connect() as conn:
        return int(conn.execute(text("SELECT COUNT(*) FROM ledger_entries")).scalar_one())


def _write_counts(db: Engine) -> tuple[int, int, int]:
    with db.connect() as conn:
        return tuple(
            int(conn.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar_one())
            for table in ("budget_envelopes", "ledger_entries", "household_proposals")
        )


def _assert_louis_cannot_assign(client: TestClient, db: Engine) -> None:
    headers = _louis(client)
    before = _write_counts(db)
    refused = client.put(
        "/api/envelopes",
        headers=headers,
        json={"account_id": 12, "month": MONTH, "category": "Dining", "assigned": "1.00"},
    )
    assert refused.status_code == 403, refused.text
    assert refused.json() == OWNER_WRITE_REFUSAL
    assert _write_counts(db) == before


def test_cut_order_keeps_the_floor_and_never_cuts_medication_or_utilities(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _freeze(monkeypatch)
    _seed_household(db)
    _assert_louis_cannot_assign(client, db)
    headers = _admin_headers(client)
    _assign(client, headers, "Medication", "10.00")
    _spend(client, headers, "Medication", "100.00", "Demo Pharmacy")
    _assign(client, headers, "Utilities", "200.00")
    _assign(client, headers, "Nicotine", "80.00")
    _assign(client, headers, "Dining", "70.00")
    _assign(client, headers, "Entertainment", "40.00")
    _assign(client, headers, "Personal", "90.00")
    before = _assigned(client, headers)
    before_ledger = _ledger_count(db)

    response = client.post(
        "/api/budget-guard/rebalance",
        headers=headers,
        json={"account_id": 12, "month": MONTH},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["dry_run"] is True
    assert body["floor"] == "50.00"
    assert body["moves"] == [
        {"from_category": "Nicotine", "to_category": "Medication", "amount": "30.00"},
        {"from_category": "Dining", "to_category": "Medication", "amount": "20.00"},
        {"from_category": "Personal", "to_category": "Medication", "amount": "40.00"},
    ]
    assert body["uncovered"] == []
    assert _assigned(client, headers) == before
    assert [move["from_category"] for move in body["moves"]] == ["Nicotine", "Dining", "Personal"]
    assert "Utilities" not in {move["from_category"] for move in body["moves"]}
    assert "Medication" not in {move["from_category"] for move in body["moves"]}

    applied = client.post(
        "/api/budget-guard/apply",
        headers=headers,
        json={"proposal_id": body["proposal_id"]},
    )
    assert applied.status_code == 200, applied.text
    assert applied.json()["moves"] == body["moves"]
    assert applied.json()["dry_run"] is False
    assert _ledger_count(db) == before_ledger
    assigned = _assigned(client, headers)
    assert assigned["Nicotine"] == "50.00"
    assert assigned["Dining"] == "50.00"
    assert assigned["Entertainment"] == "40.00"
    assert assigned["Personal"] == "50.00"
    assert assigned["Utilities"] == "200.00"
    assert assigned["Medication"] == "100.00"

    again = client.post(
        "/api/budget-guard/apply",
        headers=headers,
        json={"proposal_id": body["proposal_id"]},
    )
    assert again.status_code == 409
    assert again.json()["detail"] == "proposal already applied"


def test_groceries_are_cut_last_and_keep_twenty_five_per_remaining_week(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _freeze(monkeypatch)
    _seed_household(db)
    _assert_louis_cannot_assign(client, db)
    headers = _admin_headers(client)
    _assign(client, headers, "Household", "0.00")
    _spend(client, headers, "Household", "200.00", "Demo Hardware")
    _assign(client, headers, "Nicotine", "55.00")
    _assign(client, headers, "Groceries", "100.00")
    _assign(client, headers, "Utilities", "80.00")
    _assign(client, headers, "Medication", "40.00")

    response = client.post(
        "/api/budget-guard/rebalance",
        headers=headers,
        json={"account_id": 12, "month": MONTH},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    # Sept 24 through Sept 30 is one week, so Groceries keeps $25 remaining.
    assert body["moves"] == [
        {"from_category": "Nicotine", "to_category": "Household", "amount": "5.00"},
        {"from_category": "Groceries", "to_category": "Household", "amount": "75.00"},
    ]
    assert body["uncovered"] == [{"category": "Household", "amount": "120.00"}]
    assert "Utilities" not in {move["from_category"] for move in body["moves"]}
    assert "Medication" not in {move["from_category"] for move in body["moves"]}

    applied = client.post(
        "/api/budget-guard/apply",
        headers=headers,
        json={"proposal_id": body["proposal_id"]},
    )
    assert applied.status_code == 200, applied.text
    assigned = _assigned(client, headers)
    assert assigned["Nicotine"] == "50.00"
    assert assigned["Groceries"] == "25.00"
    assert assigned["Utilities"] == "80.00"
    assert assigned["Medication"] == "40.00"
    assert assigned["Household"] == "80.00"


def test_stale_proposal_is_refused_when_the_ledger_changes(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _freeze(monkeypatch)
    _seed_household(db)
    _assert_louis_cannot_assign(client, db)
    headers = _admin_headers(client)
    _assign(client, headers, "Dining", "10.00")
    _spend(client, headers, "Dining", "30.00", "Demo Diner")
    _assign(client, headers, "Nicotine", "80.00")
    proposed = client.post(
        "/api/budget-guard/rebalance",
        headers=headers,
        json={"account_id": 12, "month": MONTH},
    )
    assert proposed.status_code == 200, proposed.text
    before = _assigned(client, headers)
    extra = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": 12,
            "amount": "-1.00",
            "occurred_on": "2026-09-03",
            "posted_on": "2026-09-03",
            "payee": "Demo Pencil",
            "status": "cleared",
        },
    )
    assert extra.status_code == 200, extra.text
    refused = client.post(
        "/api/budget-guard/apply",
        headers=headers,
        json={"proposal_id": proposed.json()["proposal_id"]},
    )
    assert refused.status_code == 409
    assert refused.json()["detail"] == "ledger changed since the dry run"
    assert _assigned(client, headers) == before


def test_business_account_13_is_refused(client: TestClient, db: Engine, monkeypatch) -> None:
    _freeze(monkeypatch)
    _seed_household(db)
    louis = _louis(client)
    before = _write_counts(db)
    for account_id in (13, 11):
        refused = client.post(
            "/api/budget-guard/rebalance",
            headers=louis,
            json={"account_id": account_id, "month": MONTH},
        )
        assert refused.status_code == 403, refused.text
        assert refused.json() == OWNER_WRITE_REFUSAL
    assert _write_counts(db) == before
    admin = _admin_headers(client)
    business = client.post(
        "/api/budget-guard/rebalance",
        headers=admin,
        json={"account_id": 13, "month": MONTH},
    )
    assert business.status_code == 403, business.text
    assert business.json() == OWNER_WRITE_REFUSAL
    assert _write_counts(db) == before
    savings = client.post(
        "/api/budget-guard/rebalance",
        headers=admin,
        json={"account_id": 11, "month": MONTH},
    )
    assert savings.status_code == 200, savings.text
    assert savings.json()["moves"] == []


def test_mcp_budget_guard_dry_run_and_apply(client: TestClient, db: Engine, monkeypatch) -> None:
    _freeze(monkeypatch)
    _seed_household(db)
    louis = _louis(client)
    before = _write_counts(db)
    louis_mcp = NmrHttpClient(http=client, token=louis["Authorization"].removeprefix("Bearer "))
    refused = budget_guard_rebalance(louis_mcp, {"account_id": 12, "month": MONTH})
    assert refused["status"] == 403
    assert refused["code"] == "ACCESS_DENIED"
    assert _write_counts(db) == before
    headers = _admin_headers(client)
    _assign(client, headers, "Dining", "0.00")
    _spend(client, headers, "Dining", "20.00", "Demo Lunch")
    _assign(client, headers, "Nicotine", "80.00")
    token = headers["Authorization"].removeprefix("Bearer ")
    mcp = NmrHttpClient(http=client, token=token)
    proposed = budget_guard_rebalance(mcp, {"account_id": 12, "month": MONTH})
    assert proposed["moves"] == [
        {"from_category": "Nicotine", "to_category": "Dining", "amount": "20.00"}
    ]
    applied = budget_guard_rebalance(mcp, {"proposal_id": proposed["proposal_id"]})
    assert applied["applied"] is True
    assert applied["moves"] == proposed["moves"]
    assert _assigned(client, headers)["Nicotine"] == "60.00"
    assert _assigned(client, headers)["Dining"] == "20.00"
