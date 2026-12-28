"""NMR-261: one available() / projected() function. Write these first."""

from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from app.domain.balance import business_today

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

AS_OF = date(2026, 8, 15)


def _admin_token(client: TestClient) -> str:
    return client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]


def _auth(client: TestClient) -> dict[str, str]:
    return {"Authorization": f"Bearer {_admin_token(client)}"}


def _seed_account(engine: Engine, name: str = "Checking") -> int:
    with engine.begin() as conn:
        account_id = conn.execute(
            text(
                """
                INSERT INTO accounts (name, type, active)
                VALUES (:name, 'checking', true)
                RETURNING id
                """
            ),
            {"name": name},
        ).scalar_one()
        admin_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        conn.execute(
            text("INSERT INTO user_accounts (user_id, account_id) VALUES (:user_id, :account_id)"),
            {"user_id": admin_id, "account_id": account_id},
        )
    return account_id


def _insert_statement(engine: Engine, account_id: int, period_end: date, ending_balance: str) -> int:
    with engine.begin() as conn:
        return conn.execute(
            text(
                """
                INSERT INTO statements (account_id, period_end, ending_balance)
                VALUES (:account_id, :period_end, :ending_balance)
                RETURNING id
                """
            ),
            {"account_id": account_id, "period_end": period_end, "ending_balance": ending_balance},
        ).scalar_one()


def _insert_ledger(
    engine: Engine,
    account_id: int,
    amount: str,
    occurred_on: date,
    status: str,
) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source
                )
                VALUES (
                    :account_id, :amount, :occurred_on, 'seed', :status, 'manual'
                )
                """
            ),
            {
                "account_id": account_id,
                "amount": amount,
                "occurred_on": occurred_on,
                "status": status,
            },
        )


def _balance(client: TestClient, account_id: int, as_of: date | None = None) -> dict:
    params = {"as_of": as_of.isoformat()} if as_of else {}
    response = client.get(f"/api/accounts/{account_id}/balance", headers=_auth(client), params=params)
    assert response.status_code == 200, response.text
    return response.json()


def _money(value: object) -> Decimal:
    return Decimal(str(value))


def test_no_statement_and_no_rows_available_is_zero(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    body = _balance(client, account_id, AS_OF)
    assert _money(body["available"]) == Decimal("0")
    assert body["statement_id"] is None
    assert body["period_end"] is None
    assert _money(body["ending_balance"]) == Decimal("0")
    assert body["as_of"] == AS_OF.isoformat()


def test_opening_statement_without_later_cleared_is_available(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    statement_id = _insert_statement(db, account_id, date(2026, 8, 1), "1000.00")
    body = _balance(client, account_id, AS_OF)
    assert _money(body["available"]) == Decimal("1000.00")
    assert body["statement_id"] == statement_id
    assert body["period_end"] == "2026-08-01"
    assert _money(body["ending_balance"]) == Decimal("1000.00")


def _insert_posted_ledger(
    engine: Engine,
    account_id: int,
    amount: str,
    occurred_on: date,
    posted_on: date,
) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, posted_on, payee, status, source
                )
                VALUES (
                    :account_id, :amount, :occurred_on, :posted_on, 'boundary', 'cleared', 'import'
                )
                """
            ),
            {
                "account_id": account_id,
                "amount": amount,
                "occurred_on": occurred_on,
                "posted_on": posted_on,
            },
        )


def test_available_counts_rows_posted_after_the_statement(
    client: TestClient, db: Engine
) -> None:
    """Authorized in the closed month and posted after it still moves the books.

    The September statement ending already excludes that post. Walking forward
    on occurred_on leaves the outflow out and the books 4209.25 high.
    """
    account_id = _seed_account(db, "Posted Cut")
    _insert_statement(db, account_id, date(2026, 9, 30), "21922.17")
    _insert_posted_ledger(
        db, account_id, "-4209.25", date(2026, 9, 30), date(2026, 10, 1)
    )
    body = _balance(client, account_id, date(2026, 10, 25))
    assert _money(body["available"]) == Decimal("17712.92")


def test_available_does_not_readd_a_row_posted_inside_the_statement(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db, "Inside Statement")
    _insert_statement(db, account_id, date(2026, 9, 30), "1000.00")
    _insert_posted_ledger(
        db, account_id, "-50.00", date(2026, 10, 2), date(2026, 9, 30)
    )
    body = _balance(client, account_id, date(2026, 10, 25))
    assert _money(body["available"]) == Decimal("1000.00")


def test_available_counts_a_posted_debit_dated_after_as_of(
    client: TestClient, db: Engine
) -> None:
    """A posted debit has left the account even when occurred_on is later.

    Statement 1000.00. Two posted debits, 50.00 and 15.00, both posted on
    Nov 10. The 15.00 row occurred on Nov 12. available is 935.00.
    """
    account_id = _seed_account(db, "Future Posted")
    as_of = date(2026, 11, 10)
    _insert_statement(db, account_id, date(2026, 10, 31), "1000.00")
    _insert_posted_ledger(db, account_id, "-15.00", date(2026, 11, 12), as_of)
    _insert_posted_ledger(db, account_id, "-50.00", as_of, as_of)
    body = _balance(client, account_id, as_of)
    assert _money(body["available"]) == Decimal("935.00")


def test_later_cleared_row_changes_available(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    _insert_statement(db, account_id, date(2026, 8, 1), "1000.00")
    _insert_ledger(db, account_id, "-50.00", date(2026, 8, 2), "cleared")
    body = _balance(client, account_id, AS_OF)
    assert _money(body["available"]) == Decimal("950.00")


def test_available_between_statements_uses_the_earlier_document(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    opening_id = _insert_statement(db, account_id, date(2025, 3, 2), "2500.00")
    later_id = _insert_statement(db, account_id, date(2026, 8, 31), "1500.00")
    _insert_ledger(db, account_id, "-100.00", date(2025, 9, 2), "cleared")
    mid = _balance(client, account_id, date(2025, 9, 2))
    assert _money(mid["available"]) == Decimal("2400.00")
    assert mid["statement_id"] == opening_id
    assert mid["period_end"] == "2025-03-02"
    after_close = _balance(client, account_id, date(2026, 9, 1))
    assert _money(after_close["available"]) == Decimal("1500.00")
    assert after_close["statement_id"] == later_id


def test_cleared_on_period_end_is_not_added(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    _insert_statement(db, account_id, date(2026, 8, 1), "1000.00")
    _insert_ledger(db, account_id, "-50.00", date(2026, 8, 1), "cleared")
    body = _balance(client, account_id, AS_OF)
    assert _money(body["available"]) == Decimal("1000.00")


def test_planned_tomorrow_does_not_change_available_changes_projected(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    _insert_statement(db, account_id, date(2026, 8, 1), "1000.00")
    today = business_today()
    tomorrow = today + timedelta(days=1)
    _insert_ledger(db, account_id, "-100.00", tomorrow, "planned")

    as_of_today = _balance(client, account_id, today)
    assert _money(as_of_today["available"]) == Decimal("1000.00")
    assert _money(as_of_today["projected"]) == Decimal("1000.00")

    as_of_tomorrow = _balance(client, account_id, tomorrow)
    assert _money(as_of_tomorrow["available"]) == Decimal("1000.00")
    assert _money(as_of_tomorrow["projected"]) == Decimal("900.00")


def test_manual_planned_charges_on_or_before_today_reduce_available(
    client: TestClient, db: Engine
) -> None:
    """Unposted charges dated today or earlier count, including Ledger Add."""
    account_id = _seed_account(db)
    today = business_today()
    _insert_statement(db, account_id, today, "1500.00")
    _insert_ledger(db, account_id, "-422.25", today - timedelta(days=1), "planned")
    _insert_ledger(db, account_id, "-999999.99", today, "planned")
    body = _balance(client, account_id, today)
    assert _money(body["available"]) == Decimal("-998922.24")
    assert _money(body["projected"]) == Decimal("-998922.24")


def test_processing_import_planned_reduces_available(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    today = business_today()
    _insert_statement(db, account_id, today, "1500.00")
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source,
                    import_key, client_id
                )
                VALUES (
                    :account_id, -422.25, :occurred_on, 'MOBILE PURCHASE BP',
                    'planned', 'import', 'demo-bank-checking-processing', 'demo-bp'
                )
                """
            ),
            {"account_id": account_id, "occurred_on": today},
        )
    body = _balance(client, account_id, today)
    assert _money(body["available"]) == Decimal("1077.75")
    assert _money(body["projected"]) == Decimal("1077.75")

def test_balance_403_for_foreign_account(client: TestClient, db: Engine) -> None:
    from app.auth.password import hash_password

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
    login = client.post(
        "/api/auth/login",
        json={"username": "stranger", "password": "StrangerPassword123!"},
    )
    response = client.get(
        f"/api/accounts/{account_id}/balance",
        headers={"Authorization": f"Bearer {login.json()['access_token']}"},
        params={"as_of": AS_OF.isoformat()},
    )
    assert response.status_code == 403
    assert response.json()["detail"] == "Access denied"


def test_two_http_calls_return_identical_available(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    _insert_statement(db, account_id, date(2026, 8, 1), "1000.00")
    _insert_ledger(db, account_id, "-50.00", date(2026, 8, 2), "cleared")
    first = _balance(client, account_id, AS_OF)
    second = _balance(client, account_id, AS_OF)
    assert first == second
    assert _money(first["available"]) == Decimal("950.00")


def test_no_v1_balance_imports() -> None:
    app_root = Path(__file__).resolve().parents[1] / "app"
    forbidden = ("account_balance_service", "calculate_rollover")
    offenders: list[str] = []
    for path in app_root.rglob("*.py"):
        text_src = path.read_text()
        for needle in forbidden:
            if needle in text_src:
                offenders.append(f"{path}: {needle}")
    assert offenders == []
