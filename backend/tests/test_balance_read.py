"""NMR-460: scoped reviewers can read balances without writing."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from client import NmrHttpClient
from test_activity_read import _fingerprint, _hides_business, _louis, _seed
from tools import read_balances

AS_OF = date(2026, 9, 30)
TODAY = date(2026, 9, 25)
_COUNT_TABLES = ("budget_months", "budget_envelopes", "ledger_entries")


def _counts(db: Engine) -> dict[str, int]:
    with db.connect() as conn:
        return {
            table: int(conn.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar_one())
            for table in _COUNT_TABLES
        }


def _money(value: object) -> Decimal:
    return Decimal(str(value))


def _freeze_today(monkeypatch) -> None:
    monkeypatch.setattr("app.domain.balance.business_today", lambda: TODAY)


def _by_id(body: dict) -> dict[int, dict]:
    return {int(row["id"]): row for row in body["accounts"]}


def test_scoped_http_balance_read_writes_nothing_and_forbids_account_13(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _freeze_today(monkeypatch)
    _seed(db)
    headers = _louis(client)
    before_counts = _counts(db)
    before_digest = _fingerprint(db)

    listed = client.get("/api/mcp/accounts/balances", headers=headers, params={"as_of": AS_OF.isoformat()})
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert body["as_of"] == AS_OF.isoformat()
    assert [row["id"] for row in body["accounts"]] == [11, 12]
    rows = _by_id(body)
    assert rows[11]["name"] == "Personal Savings"
    assert _money(rows[11]["available"]) == Decimal("100.00")
    assert _money(rows[11]["projected"]) == Decimal("100.00")
    assert rows[12]["name"] == "Personal Checking"
    assert _money(rows[12]["available"]) == Decimal("1950.00")
    assert _money(rows[12]["projected"]) == Decimal("1850.00")
    _hides_business(body)

    for account_id in (11, 12):
        direct = client.get(
            f"/api/mcp/accounts/{account_id}/balance",
            headers=headers,
            params={"as_of": AS_OF.isoformat()},
        )
        assert direct.status_code == 200, direct.text
        assert rows[account_id]["available"] == direct.json()["available"]
        assert rows[account_id]["projected"] == direct.json()["projected"]

    one = client.get(
        "/api/mcp/accounts/balances",
        headers=headers,
        params={"account_id": 12, "as_of": "2026-09-25"},
    )
    assert one.status_code == 200, one.text
    assert [row["id"] for row in one.json()["accounts"]] == [12]
    assert _money(one.json()["accounts"][0]["available"]) == Decimal("1950.00")
    assert _money(one.json()["accounts"][0]["projected"]) == Decimal("1950.00")

    default = client.get("/api/mcp/accounts/balances", headers=headers)
    assert default.status_code == 200, default.text
    assert default.json()["as_of"] == TODAY.isoformat()
    assert [row["id"] for row in default.json()["accounts"]] == [11, 12]

    denied = client.get(
        "/api/mcp/accounts/balances",
        headers=headers,
        params={"account_id": 13, "as_of": AS_OF.isoformat()},
    )
    assert denied.status_code == 403, denied.text
    _hides_business(denied.json())

    admin = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    )
    assert admin.status_code == 200, admin.text
    admin_headers = {"Authorization": f"Bearer {admin.json()['access_token']}"}
    admin_list = client.get(
        "/api/accounts/balances",
        headers=admin_headers,
        params={"as_of": AS_OF.isoformat()},
    )
    assert admin_list.status_code == 200, admin_list.text
    assert 13 in {row["id"] for row in admin_list.json()["accounts"]}

    assert _counts(db) == before_counts
    assert _fingerprint(db) == before_digest


def test_scoped_mcp_read_balances_matches_http_and_hides_account_13(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _freeze_today(monkeypatch)
    _seed(db)
    headers = _louis(client)
    token = headers["Authorization"].removeprefix("Bearer ")
    mcp = NmrHttpClient(http=client, token=token)
    before_counts = _counts(db)
    before_digest = _fingerprint(db)

    listed = read_balances(mcp, {"as_of": AS_OF.isoformat()})
    assert listed["as_of"] == AS_OF.isoformat()
    assert [row["id"] for row in listed["accounts"]] == [11, 12]
    checking = next(row for row in listed["accounts"] if row["id"] == 12)
    assert _money(checking["available"]) == Decimal("1950.00")
    assert _money(checking["projected"]) == Decimal("1850.00")
    _hides_business(listed)

    direct = client.get(
        "/api/mcp/accounts/balances",
        headers=headers,
        params={"as_of": AS_OF.isoformat()},
    )
    assert listed == direct.json()

    hidden = read_balances(mcp, {"account_id": 13, "as_of": AS_OF.isoformat()})
    assert hidden == {"status": 403, "code": "ACCESS_DENIED", "detail": "Access denied"}
    _hides_business(hidden)

    assert _counts(db) == before_counts
    assert _fingerprint(db) == before_digest
