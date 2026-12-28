"""NMR-314: leftover discretionary remaining for the open month only."""

from datetime import date
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine

from tests.test_budget_month_lifecycle import _assign_category, _close_month, _open_month, _spend
from tests.test_envelopes import _admin_headers, _income, _seed_account


def _projection(client: TestClient, headers: dict[str, str], account_id: int) -> dict:
    response = client.get(
        "/api/projection",
        headers=headers,
        params={"account_id": account_id},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _today_is_august(monkeypatch) -> None:
    from app.domain import projection as projection_mod

    monkeypatch.setattr(projection_mod, "business_today", lambda: date(2026, 8, 15))


def test_leftover_sums_discretionary_remaining_and_skips_bills(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _today_is_august(monkeypatch)
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income(client, headers, account_id, "2026-08-01")
    _open_month(client, headers, account_id, "2026-08")
    _assign_category(client, headers, account_id, "2026-08", "Groceries", "1000.00")
    _assign_category(client, headers, account_id, "2026-08", "Dining", "200.00")
    _assign_category(client, headers, account_id, "2026-08", "Housing", "2500.00")
    _assign_category(client, headers, account_id, "2026-08", "Insurance", "480.00")
    _spend(client, headers, account_id, "2026-08-10", "Groceries", "200.00")
    body = _projection(client, headers, account_id)
    assert Decimal(str(body["summary"]["leftover_discretionary"])) == Decimal("1000.00")


def test_leftover_is_zero_after_month_close(client: TestClient, db: Engine, monkeypatch) -> None:
    _today_is_august(monkeypatch)
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income(client, headers, account_id, "2026-08-01")
    _open_month(client, headers, account_id, "2026-08")
    _assign_category(client, headers, account_id, "2026-08", "Groceries", "1000.00")
    _spend(client, headers, account_id, "2026-08-10", "Groceries", "200.00")
    assert Decimal(str(_projection(client, headers, account_id)["summary"]["leftover_discretionary"])) == Decimal(
        "800.00"
    )
    _close_month(client, headers, account_id, "2026-08")
    assert Decimal(str(_projection(client, headers, account_id)["summary"]["leftover_discretionary"])) == Decimal(
        "0.00"
    )


def test_leftover_ignores_negative_remaining(client: TestClient, db: Engine, monkeypatch) -> None:
    _today_is_august(monkeypatch)
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income(client, headers, account_id, "2026-08-01")
    _open_month(client, headers, account_id, "2026-08")
    _assign_category(client, headers, account_id, "2026-08", "Groceries", "100.00")
    _assign_category(client, headers, account_id, "2026-08", "Nicotine", "50.00")
    _spend(client, headers, account_id, "2026-08-10", "Groceries", "140.00")
    body = _projection(client, headers, account_id)
    assert Decimal(str(body["summary"]["leftover_discretionary"])) == Decimal("50.00")


def test_leftover_uses_today_open_month_not_lookback_window(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    from app.domain import projection as projection_mod

    monkeypatch.setattr(projection_mod, "business_today", lambda: date(2026, 9, 3))
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income(client, headers, account_id, "2026-08-01")
    _income(client, headers, account_id, "2026-09-01")
    _open_month(client, headers, account_id, "2026-08")
    _assign_category(client, headers, account_id, "2026-08", "Groceries", "900.00")
    _close_month(client, headers, account_id, "2026-08")
    _open_month(client, headers, account_id, "2026-09")
    _assign_category(client, headers, account_id, "2026-09", "Vehicle", "250.00")
    response = client.get(
        "/api/projection",
        headers=headers,
        params={"account_id": account_id, "from": "2026-08-01", "to": "2026-09-03"},
    )
    assert response.status_code == 200, response.text
    assert Decimal(str(response.json()["summary"]["leftover_discretionary"])) == Decimal("250.00")


def test_envelope_remaining_sums_all_positive_remaining(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _today_is_august(monkeypatch)
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income(client, headers, account_id, "2026-08-01")
    _open_month(client, headers, account_id, "2026-08")
    _assign_category(client, headers, account_id, "2026-08", "Groceries", "1000.00")
    _assign_category(client, headers, account_id, "2026-08", "Housing", "2500.00")
    _spend(client, headers, account_id, "2026-08-10", "Groceries", "200.00")
    body = _projection(client, headers, account_id)
    assert Decimal(str(body["summary"]["leftover_discretionary"])) == Decimal("800.00")
    assert Decimal(str(body["summary"]["envelope_remaining"])) == Decimal("3300.00")
