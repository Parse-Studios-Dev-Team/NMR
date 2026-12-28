"""NMR-301: budget month lifecycle — imprint, adjustments, lock, no rollover."""

from datetime import date
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine

from tests.test_envelopes import (
    _admin_headers,
    _assign,
    _envelopes,
    _income,
    _seed_account,
)


def _freeze_business_today(monkeypatch, day: date) -> None:
    monkeypatch.setattr("app.domain.budget_math.business_today", lambda: day)
    monkeypatch.setattr("app.domain.balance.business_today", lambda: day)


def _open_month(client: TestClient, headers: dict[str, str], account_id: int, month: str) -> dict:
    response = client.post(
        "/api/budget-months/open",
        headers=headers,
        json={"account_id": account_id, "month": month},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _close_month(client: TestClient, headers: dict[str, str], account_id: int, month: str) -> dict:
    response = client.post(
        "/api/budget-months/close",
        headers=headers,
        json={"account_id": account_id, "month": month},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _assign_category(
    client: TestClient,
    headers: dict[str, str],
    account_id: int,
    month: str,
    category: str,
    assigned: str,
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


def _spend(
    client: TestClient,
    headers: dict[str, str],
    account_id: int,
    occurred_on: str,
    category: str,
    amount: str,
) -> None:
    response = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": f"-{amount}",
            "occurred_on": occurred_on,
            "payee": "Store",
            "status": "cleared",
            "splits": [{"category": category, "amount": amount}],
        },
    )
    assert response.status_code == 200, response.text


def test_first_assign_writes_imprint(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income(client, headers, account_id, "2026-08-01")
    _open_month(client, headers, account_id, "2026-08")
    _assign(client, headers, account_id, "2026-08", "2000.00")
    body = _envelopes(client, headers, account_id, "2026-08")
    groceries = next(row for row in body["envelopes"] if row["category"] == "Groceries")
    assert Decimal(str(groceries["originally_budgeted"])) == Decimal("2000.00")
    assert Decimal(str(groceries["added_mid_month"])) == Decimal("0")
    assert Decimal(str(groceries["assigned"])) == Decimal("2000.00")


def test_mid_month_change_records_adjustment_not_imprint_edit(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income(client, headers, account_id, "2026-08-01")
    _open_month(client, headers, account_id, "2026-08")
    _assign(client, headers, account_id, "2026-08", "2000.00")
    _assign(client, headers, account_id, "2026-08", "2500.00")
    body = _envelopes(client, headers, account_id, "2026-08")
    groceries = next(row for row in body["envelopes"] if row["category"] == "Groceries")
    assert Decimal(str(groceries["originally_budgeted"])) == Decimal("2000.00")
    assert Decimal(str(groceries["added_mid_month"])) == Decimal("500.00")
    assert Decimal(str(groceries["assigned"])) == Decimal("2500.00")


def test_locked_month_shows_imprint_added_and_spent(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income(client, headers, account_id, "2026-08-01")
    _open_month(client, headers, account_id, "2026-08")
    _assign(client, headers, account_id, "2026-08", "2000.00")
    _assign(client, headers, account_id, "2026-08", "2500.00")
    _spend(client, headers, account_id, "2026-08-10", "Groceries", "1500.00")
    _close_month(client, headers, account_id, "2026-08")
    body = _envelopes(client, headers, account_id, "2026-08")
    assert body["locked"] is True
    groceries = next(row for row in body["envelopes"] if row["category"] == "Groceries")
    assert Decimal(str(groceries["originally_budgeted"])) == Decimal("2000.00")
    assert Decimal(str(groceries["added_mid_month"])) == Decimal("500.00")
    assert Decimal(str(groceries["spent"])) == Decimal("1500.00")
    assert Decimal(str(groceries["assigned"])) == Decimal("1500.00")
    assert Decimal(str(groceries["remaining"])) == Decimal("0")


def test_full_month_rollover_keeps_envelope_structure_at_zero(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income(client, headers, account_id, "2026-08-01")
    _open_month(client, headers, account_id, "2026-08")
    _assign_category(client, headers, account_id, "2026-08", "Groceries", "2000.00")
    _assign_category(client, headers, account_id, "2026-08", "Rent", "800.00")
    _spend(client, headers, account_id, "2026-08-10", "Groceries", "1500.00")
    august = _envelopes(client, headers, account_id, "2026-08")
    assert Decimal(str(august["ready_to_assign"])) == Decimal("200.00")
    _close_month(client, headers, account_id, "2026-08")
    _open_month(client, headers, account_id, "2026-09")
    september = _envelopes(client, headers, account_id, "2026-09")
    names = [row["category"] for row in september["envelopes"]]
    assert names == ["Groceries", "Rent"]
    groceries = next(row for row in september["envelopes"] if row["category"] == "Groceries")
    rent = next(row for row in september["envelopes"] if row["category"] == "Rent")
    assert Decimal(str(groceries["assigned"])) == Decimal("0")
    assert Decimal(str(groceries["originally_budgeted"])) == Decimal("0")
    assert Decimal(str(groceries["added_mid_month"])) == Decimal("0")
    assert Decimal(str(rent["assigned"])) == Decimal("0")
    assert Decimal(str(september["ready_to_assign"])) == Decimal("1500.00")
    assert Decimal(str(september["from_last_month"])) == Decimal("1500.00")
    assert september["history_imported"] is False


def test_leftover_rta_rolls_to_next_month(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income(client, headers, account_id, "2026-08-01")
    _open_month(client, headers, account_id, "2026-08")
    _assign(client, headers, account_id, "2026-08", "2600.00")
    _spend(client, headers, account_id, "2026-08-10", "Groceries", "2600.00")
    august = _envelopes(client, headers, account_id, "2026-08")
    assert Decimal(str(august["ready_to_assign"])) == Decimal("400.00")
    _close_month(client, headers, account_id, "2026-08")
    _open_month(client, headers, account_id, "2026-09")
    september = _envelopes(client, headers, account_id, "2026-09")
    assert Decimal(str(september["ready_to_assign"])) == Decimal("400.00")
    assert Decimal(str(september["from_last_month"])) == Decimal("400.00")
    assert Decimal(str(september["month_income"])) == Decimal("0")


def test_cannot_assign_to_locked_month(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income(client, headers, account_id, "2026-08-01")
    _open_month(client, headers, account_id, "2026-08")
    _assign(client, headers, account_id, "2026-08", "2000.00")
    _close_month(client, headers, account_id, "2026-08")
    response = client.put(
        "/api/envelopes",
        headers=headers,
        json={
            "account_id": account_id,
            "month": "2026-08",
            "category": "Groceries",
            "assigned": "3000.00",
        },
    )
    assert response.status_code == 409


def test_legacy_month_backfill_treats_assigned_as_imprint(client: TestClient, db: Engine) -> None:
    """A quiet read shows the legacy assigned figure as the imprint and does not flag the month."""
    from sqlalchemy import text

    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income(client, headers, account_id, "2026-08-01")
    with db.begin() as conn:
        month_id = conn.execute(
            text(
                """
                INSERT INTO budget_months (account_id, month)
                VALUES (:account_id, '2026-08-01')
                RETURNING id
                """
            ),
            {"account_id": account_id},
        ).scalar_one()
        category_id = conn.execute(
            text("SELECT id FROM categories WHERE name = 'Groceries'")
        ).scalar_one_or_none()
        if category_id is None:
            category_id = conn.execute(
                text(
                    """
                    INSERT INTO categories (name, archived)
                    VALUES ('Groceries', false)
                    RETURNING id
                    """
                )
            ).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO budget_envelopes (budget_month_id, category_id, assigned)
                VALUES (:month_id, :category_id, 1800.00)
                """
            ),
            {"month_id": month_id, "category_id": category_id},
        )
    body = _envelopes(client, headers, account_id, "2026-08")
    groceries = next(row for row in body["envelopes"] if row["category"] == "Groceries")
    assert Decimal(str(groceries["originally_budgeted"])) == Decimal("1800.00")
    assert Decimal(str(groceries["added_mid_month"])) == Decimal("0")
    assert Decimal(str(groceries["assigned"])) == Decimal("1800.00")
    assert body["history_imported"] is False
    with db.connect() as conn:
        stored = conn.execute(
            text(
                """
                SELECT history_imported, opened_at
                FROM budget_months
                WHERE id = :month_id
                """
            ),
            {"month_id": month_id},
        ).one()
    assert stored.history_imported is False
    assert stored.opened_at is None


def test_live_month_is_not_marked_history_imported(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income(client, headers, account_id, "2026-08-01")
    _open_month(client, headers, account_id, "2026-08")
    _assign(client, headers, account_id, "2026-08", "2000.00")
    body = _envelopes(client, headers, account_id, "2026-08")
    assert body["history_imported"] is False
