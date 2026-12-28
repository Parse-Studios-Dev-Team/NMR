"""NMR-466: Record payment is idempotent and the balance change matches the rows."""

import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.domain.debts import record_payment, require_owned_debt
from app.main import app


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _seed_owned_account(engine: Engine) -> int:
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
        user_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        conn.execute(
            text("INSERT INTO user_accounts (user_id, account_id) VALUES (:user_id, :account_id)"),
            {"user_id": user_id, "account_id": account_id},
        )
    return account_id


def _student_payload(account_id: int) -> dict[str, object]:
    return {
        "name": "Student loan",
        "type": "student",
        "current_balance": "6400.00",
        "apr": "4.50",
        "minimum_payment": "85.00",
        "due_day": 22,
        "funding_account_id": account_id,
    }


def _payment_rows(engine: Engine, debt_id: int) -> list[dict[str, object]]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT id, amount::text AS amount, debt_applied_amount::text AS debt_applied_amount, status
                FROM ledger_entries
                WHERE debt_id = :debt_id AND status = 'cleared' AND amount < 0
                ORDER BY id
                """
            ),
            {"debt_id": debt_id},
        ).mappings().all()
    return [dict(row) for row in rows]


def _balance_delta(start: Decimal, current: str) -> Decimal:
    return (start - Decimal(current)).quantize(Decimal("0.01"))


def _applied_sum(rows: list[dict[str, object]]) -> Decimal:
    total = Decimal("0.00")
    for row in rows:
        total += Decimal(str(row["debt_applied_amount"]))
    return total.quantize(Decimal("0.01"))


async def _post_together(token: str, debt_id: int, payloads: list[dict[str, object]]) -> list[httpx.Response]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        headers = {"Authorization": f"Bearer {token}"}

        async def once(payload: dict[str, object]) -> httpx.Response:
            return await http.post(f"/api/debts/{debt_id}/payments", headers=headers, json=payload)

        return list(await asyncio.gather(*(once(payload) for payload in payloads)))


def test_replayed_idempotency_key_records_one_payment_and_one_balance_change(
    client: TestClient, db: Engine
) -> None:
    headers = _admin_headers(client)
    account_id = _seed_owned_account(db)
    created = client.post("/api/debts", headers=headers, json=_student_payload(account_id))
    assert created.status_code == 200, created.text
    debt_id = created.json()["id"]

    body = {"amount": "1.00", "account_id": account_id, "idempotency_key": "student-click-1"}  # gitleaks:allow
    first = client.post(f"/api/debts/{debt_id}/payments", headers=headers, json=body)
    second = client.post(
        f"/api/debts/{debt_id}/payments",
        headers=headers,
        json={"amount": "5.00", "account_id": account_id, "idempotency_key": "student-click-1"},  # gitleaks:allow
    )
    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert first.json()["current_balance"] == "6399.00"
    assert second.json()["current_balance"] == "6399.00"

    rows = _payment_rows(db, debt_id)
    assert len(rows) == 1
    assert rows[0]["amount"] == "-1.00"
    assert rows[0]["debt_applied_amount"] == "1.00"
    assert _applied_sum(rows) == _balance_delta(Decimal("6400.00"), first.json()["current_balance"])


def test_blank_idempotency_key_does_not_collapse_distinct_payments(
    client: TestClient, db: Engine
) -> None:
    headers = _admin_headers(client)
    account_id = _seed_owned_account(db)
    created = client.post("/api/debts", headers=headers, json=_student_payload(account_id))
    debt_id = created.json()["id"]

    for key in ("", "   ", None):
        payload: dict[str, object] = {"amount": "1.00", "account_id": account_id}
        if key is not None:
            payload["idempotency_key"] = key
        paid = client.post(f"/api/debts/{debt_id}/payments", headers=headers, json=payload)
        assert paid.status_code == 200, paid.text

    fetched = client.get(f"/api/debts/{debt_id}", headers=headers)
    assert fetched.json()["current_balance"] == "6397.00"
    rows = _payment_rows(db, debt_id)
    assert len(rows) == 3
    assert _applied_sum(rows) == Decimal("3.00")


def test_concurrent_same_idempotency_key_records_one_payment(
    client: TestClient, db: Engine
) -> None:
    headers = _admin_headers(client)
    token = headers["Authorization"].removeprefix("Bearer ")
    account_id = _seed_owned_account(db)
    created = client.post("/api/debts", headers=headers, json=_student_payload(account_id))
    debt_id = created.json()["id"]
    payload = {"amount": "1.00", "account_id": account_id, "idempotency_key": "student-click-race"}

    responses = asyncio.run(_post_together(token, debt_id, [payload, payload]))
    assert [response.status_code for response in responses] == [200, 200]
    assert {response.json()["current_balance"] for response in responses} == {"6399.00"}

    rows = _payment_rows(db, debt_id)
    assert len(rows) == 1
    assert rows[0]["debt_applied_amount"] == "1.00"
    assert _applied_sum(rows) == _balance_delta(Decimal("6400.00"), responses[0].json()["current_balance"])


def test_concurrent_payments_keep_applied_sum_equal_to_balance_delta(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    headers = _admin_headers(client)
    account_id = _seed_owned_account(db)
    created = client.post("/api/debts", headers=headers, json=_student_payload(account_id))
    assert created.status_code == 200, created.text
    debt_id = created.json()["id"]
    with db.connect() as conn:
        user_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()

    barrier = threading.Barrier(2)
    original = require_owned_debt
    started: set[int] = set()
    guard = threading.Lock()

    def gated(connection, owner_id, owed_id, *, lock=False):
        if lock:
            ident = threading.get_ident()
            with guard:
                first = ident not in started
                if first:
                    started.add(ident)
            if first:
                barrier.wait(timeout=5)
        return original(connection, owner_id, owed_id, lock=lock)

    monkeypatch.setattr("app.domain.debts.require_owned_debt", gated)

    def pay(key: str) -> None:
        with db.connect() as conn:
            record_payment(
                conn,
                int(user_id),
                int(debt_id),
                Decimal("1.00"),
                account_id=account_id,
                idempotency_key=key,
            )
            conn.commit()

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(pay, ("pay-a", "pay-b")))

    fetched = client.get(f"/api/debts/{debt_id}", headers=headers)
    assert fetched.status_code == 200, fetched.text
    rows = _payment_rows(db, debt_id)
    assert len(rows) == 2
    assert _applied_sum(rows) == _balance_delta(Decimal("6400.00"), fetched.json()["current_balance"])
    assert fetched.json()["current_balance"] == "6398.00"
