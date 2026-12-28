"""NMR-515: a linked delete checks both grants before it writes anything.

A missing grant raises 403 and leaves the pair, statement match, floor match,
and debt balance as they were, on the same connection (no reliance on request
rollback). Both grants delete both rows in that same transaction.
"""

from decimal import Decimal

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

from app.auth.owner_write import OWNER_WRITE_REFUSAL
from app.domain.debt_schedule import ensure_min_schedule
from app.domain.debts import get_debt
from app.domain.ledger import delete_entry_and_linked
from app.domain.scheduled import delete_scheduled, stop_future_scheduled
from client import NmrHttpClient
from tools import delete_transaction

PASSWORD = "EditorPassword123!"
HIDDEN_NAME = "Parse Studios Checking"
DENIED = "This transfer is linked to an account you cannot change. Nothing was deleted."


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _login(client: TestClient, username: str) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": username, "password": PASSWORD},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _create_user(
    client: TestClient,
    username: str,
    role: str,
    account_ids: list[int],
) -> int:
    created = client.post(
        "/api/admin/users",
        headers=_admin_headers(client),
        json={
            "username": username,
            "email": f"{username}@example.com",
            "password": PASSWORD,
            "role": role,
            "account_ids": account_ids,
        },
    )
    assert created.status_code == 200, created.text
    return int(created.json()["id"])


def _seed_accounts(engine: Engine) -> dict[str, int]:
    with engine.begin() as conn:
        personal = conn.execute(
            text(
                """
                INSERT INTO accounts (name, type, active)
                VALUES ('Personal Checking', 'checking', true)
                RETURNING id
                """
            )
        ).scalar_one()
        hidden = conn.execute(
            text(
                """
                INSERT INTO accounts (name, type, active)
                VALUES (:name, 'checking', true)
                RETURNING id
                """
            ),
            {"name": HIDDEN_NAME},
        ).scalar_one()
        admin_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO user_accounts (user_id, account_id)
                VALUES (:user_id, :personal), (:user_id, :hidden)
                """
            ),
            {"user_id": admin_id, "personal": personal, "hidden": hidden},
        )
        for account_id in (personal, hidden):
            conn.execute(
                text(
                    """
                    INSERT INTO statements (account_id, period_end, ending_balance)
                    VALUES (:account_id, '2026-08-01', 1000.00)
                    """
                ),
                {"account_id": account_id},
            )
    return {"personal": int(personal), "hidden": int(hidden)}


def _grant(engine: Engine, user_id: int, account_id: int) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO user_accounts (user_id, account_id)
                VALUES (:user_id, :account_id)
                ON CONFLICT DO NOTHING
                """
            ),
            {"user_id": user_id, "account_id": account_id},
        )


def _insert_pair(
    engine: Engine,
    personal: int,
    hidden: int,
    user_id: int,
    *,
    status: str = "cleared",
    scheduled_id: int | None = None,
) -> dict[str, int]:
    """Two linked rows, a statement match, a done floor match, and a debt payment."""
    with engine.begin() as conn:
        source = conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source,
                    scheduled_id, debt_applied_amount
                )
                VALUES (
                    :account_id, -300.00, '2026-11-19', 'Transfer out', :status, 'manual',
                    :scheduled_id, 25.00
                )
                RETURNING id
                """
            ),
            {"account_id": personal, "status": status, "scheduled_id": scheduled_id},
        ).scalar_one()
        dest = conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source
                )
                VALUES (:account_id, 300.00, '2026-11-19', 'Transfer in', :status, 'manual')
                RETURNING id
                """
            ),
            {"account_id": hidden, "status": status},
        ).scalar_one()
        conn.execute(
            text("UPDATE ledger_entries SET linked_entry_id = :other WHERE id = :entry_id"),
            {"other": dest, "entry_id": source},
        )
        conn.execute(
            text("UPDATE ledger_entries SET linked_entry_id = :other WHERE id = :entry_id"),
            {"other": source, "entry_id": dest},
        )
        debt_id = conn.execute(
            text(
                """
                INSERT INTO debts (
                    name, type, current_balance, original_balance, minimum_payment, due_day, status
                )
                VALUES ('Card', 'credit_card', 75.00, 100.00, 25.00, 15, 'active')
                RETURNING id
                """
            )
        ).scalar_one()
        conn.execute(
            text("UPDATE ledger_entries SET debt_id = :debt_id WHERE id = :entry_id"),
            {"debt_id": debt_id, "entry_id": source},
        )
        conn.execute(
            text("INSERT INTO user_debts (user_id, debt_id) VALUES (:user_id, :debt_id)"),
            {"user_id": user_id, "debt_id": debt_id},
        )
        statement_id = conn.execute(
            text("SELECT id FROM statements WHERE account_id = :account_id"),
            {"account_id": personal},
        ).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO statement_lines (
                    statement_id, posted_on, amount, payee_raw, matched_entry_id
                )
                VALUES (:statement_id, '2026-11-19', -300.00, 'transfer', :entry_id)
                """
            ),
            {"statement_id": statement_id, "entry_id": source},
        )
        conn.execute(
            text(
                """
                INSERT INTO floor_transfers (
                    account_id, amount, scheduled_on, label, payee, status, matched_entry_id
                )
                VALUES (
                    :account_id, 50.00, '2026-11-19', 'slice', 'Paycheck', 'done', :entry_id
                )
                """
            ),
            {"account_id": personal, "entry_id": source},
        )
    return {"source": int(source), "dest": int(dest), "debt_id": int(debt_id)}


def _pair_state(conn: Connection, source: int, dest: int, debt_id: int) -> dict[str, object]:
    links = {
        int(row["id"]): row["linked_entry_id"]
        for row in conn.execute(
            text(
                """
                SELECT id, linked_entry_id
                FROM ledger_entries
                WHERE id IN (:source, :dest)
                ORDER BY id
                """
            ),
            {"source": source, "dest": dest},
        ).mappings()
    }
    match = conn.execute(
        text(
            """
            SELECT matched_entry_id
            FROM statement_lines
            WHERE matched_entry_id = :source OR payee_raw = 'transfer'
            ORDER BY id
            LIMIT 1
            """
        ),
        {"source": source},
    ).scalar()
    floor = conn.execute(
        text(
            """
            SELECT status, matched_entry_id
            FROM floor_transfers
            WHERE account_id = (
                SELECT account_id FROM ledger_entries WHERE id = :source
            )
            OR matched_entry_id = :source
            ORDER BY id
            LIMIT 1
            """
        ),
        {"source": source},
    ).mappings().fetchone()
    balance = conn.execute(
        text("SELECT current_balance FROM debts WHERE id = :debt_id"),
        {"debt_id": debt_id},
    ).scalar_one()
    audits = conn.execute(
        text(
            """
            SELECT COUNT(*)
            FROM audit_log
            WHERE action = 'delete' AND entity_id IN (:source, :dest)
            """
        ),
        {"source": source, "dest": dest},
    ).scalar_one()
    return {
        "links": links,
        "statement_match": None if match is None else int(match),
        "floor_status": None if floor is None else floor["status"],
        "floor_match": None if floor is None or floor["matched_entry_id"] is None else int(floor["matched_entry_id"]),
        "debt_balance": Decimal(str(balance)),
        "delete_audits": int(audits),
    }


def _unchanged(source: int, dest: int) -> dict[str, object]:
    return {
        "links": {source: dest, dest: source},
        "statement_match": source,
        "floor_status": "done",
        "floor_match": source,
        "debt_balance": Decimal("75.00"),
        "delete_audits": 0,
    }


def test_one_grant_writes_nothing_before_403(client: TestClient, db: Engine) -> None:
    accounts = _seed_accounts(db)
    user_id = _create_user(client, "louis", "editor", [accounts["personal"]])
    pair = _insert_pair(db, accounts["personal"], accounts["hidden"], user_id)
    expected = _unchanged(pair["source"], pair["dest"])

    with db.connect() as conn:
        with conn.begin():
            with pytest.raises(HTTPException) as caught:
                delete_entry_and_linked(conn, pair["source"], user_id=user_id)
            assert caught.value.status_code == 403
            assert HIDDEN_NAME not in str(caught.value.detail)
            assert _pair_state(conn, pair["source"], pair["dest"], pair["debt_id"]) == expected
            assert caught.value.detail == DENIED

    with db.connect() as conn:
        assert _pair_state(conn, pair["source"], pair["dest"], pair["debt_id"]) == expected


def test_http_one_grant_returns_403_and_keeps_the_pair(client: TestClient, db: Engine) -> None:
    accounts = _seed_accounts(db)
    user_id = _create_user(client, "louis", "editor", [accounts["personal"]])
    pair = _insert_pair(db, accounts["personal"], accounts["hidden"], user_id)
    with db.connect() as conn:
        before_ledger = int(conn.execute(text("SELECT COUNT(*) FROM ledger_entries")).scalar_one())
    denied = client.delete(f"/api/ledger/{pair['source']}", headers=_login(client, "louis"), params={"confirm": "true"})
    assert denied.status_code == 403, denied.text
    assert denied.json() == OWNER_WRITE_REFUSAL
    assert HIDDEN_NAME not in denied.text
    with db.connect() as conn:
        assert int(conn.execute(text("SELECT COUNT(*) FROM ledger_entries")).scalar_one()) == before_ledger
    with db.connect() as conn:
        assert _pair_state(conn, pair["source"], pair["dest"], pair["debt_id"]) == _unchanged(
            pair["source"], pair["dest"]
        )


def test_mcp_one_grant_delete_transaction_keeps_the_pair(client: TestClient, db: Engine) -> None:
    accounts = _seed_accounts(db)
    user_id = _create_user(client, "louis", "editor", [accounts["personal"]])
    pair = _insert_pair(db, accounts["personal"], accounts["hidden"], user_id)
    issued = client.post(
        f"/api/admin/users/{user_id}/agent-credential",
        headers=_admin_headers(client),
    )
    assert issued.status_code == 200, issued.text
    token = client.post(
        "/api/agent/auth",
        json={"agent_secret": issued.json()["agent_secret"]},
    ).json()["access_token"]
    mcp = NmrHttpClient(http=client, token=token)
    with pytest.raises(httpx.HTTPStatusError) as caught:
        delete_transaction(mcp, {"id": pair["source"], "confirm": True})
    assert caught.value.response.status_code == 403
    assert "ACCESS_DENIED" in str(caught.value)
    assert HIDDEN_NAME not in caught.value.response.text
    assert caught.value.response.json() == OWNER_WRITE_REFUSAL
    with db.connect() as conn:
        assert _pair_state(conn, pair["source"], pair["dest"], pair["debt_id"]) == _unchanged(
            pair["source"], pair["dest"]
        )


def test_both_grants_delete_both_rows_in_one_transaction(client: TestClient, db: Engine) -> None:
    accounts = _seed_accounts(db)
    user_id = _create_user(client, "louis", "editor", [accounts["personal"], accounts["hidden"]])
    pair = _insert_pair(db, accounts["personal"], accounts["hidden"], user_id)

    with db.connect() as conn:
        with conn.begin():
            linked = delete_entry_and_linked(conn, pair["source"], user_id=user_id)
            assert linked is not None
            assert int(linked["id"]) == pair["dest"]
            remaining = conn.execute(
                text("SELECT COUNT(*) FROM ledger_entries WHERE id IN (:source, :dest)"),
                {"source": pair["source"], "dest": pair["dest"]},
            ).scalar_one()
            assert int(remaining) == 0
            match = conn.execute(
                text("SELECT matched_entry_id FROM statement_lines WHERE payee_raw = 'transfer'")
            ).scalar()
            assert match is None
            floor = conn.execute(
                text("SELECT status, matched_entry_id FROM floor_transfers")
            ).mappings().one()
            assert floor["status"] == "scheduled"
            assert floor["matched_entry_id"] is None
            balance = conn.execute(
                text("SELECT current_balance FROM debts WHERE id = :debt_id"),
                {"debt_id": pair["debt_id"]},
            ).scalar_one()
            assert Decimal(str(balance)) == Decimal("100.00")
            audits = conn.execute(
                text(
                    """
                    SELECT entity_id FROM audit_log
                    WHERE action = 'delete' AND entity_id IN (:source, :dest)
                    """
                ),
                {"source": pair["source"], "dest": pair["dest"]},
            ).scalars().all()
            assert {int(row) for row in audits} == {pair["source"], pair["dest"]}

    with db.connect() as conn:
        remaining = conn.execute(
            text("SELECT COUNT(*) FROM ledger_entries WHERE id IN (:source, :dest)"),
            {"source": pair["source"], "dest": pair["dest"]},
        ).scalar_one()
        assert int(remaining) == 0


def test_owner_with_both_grants_still_deletes_the_pair(client: TestClient, db: Engine) -> None:
    accounts = _seed_accounts(db)
    _create_user(client, "olivia", "owner", [accounts["personal"], accounts["hidden"]])
    owner_id = client.get("/api/auth/me", headers=_login(client, "olivia")).json()["id"]
    pair = _insert_pair(db, accounts["personal"], accounts["hidden"], int(owner_id))
    deleted = client.delete(f"/api/ledger/{pair['source']}", headers=_login(client, "olivia"), params={"confirm": "true"})
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["deleted_linked"]["id"] == pair["dest"]
    assert deleted.json()["entry"] is None
    with db.connect() as conn:
        remaining = conn.execute(
            text("SELECT COUNT(*) FROM ledger_entries WHERE id IN (:source, :dest)"),
            {"source": pair["source"], "dest": pair["dest"]},
        ).scalar_one()
        assert int(remaining) == 0


def _schedule_with_hidden_link(
    client: TestClient,
    db: Engine,
    username: str,
    role: str,
    headers: dict[str, str] | None = None,
) -> dict[str, int]:
    accounts = _seed_accounts(db)
    user_id = _create_user(client, username, role, [accounts["personal"]])
    created = client.post(
        "/api/scheduled",
        headers=headers or _login(client, username),
        json={
            "account_id": accounts["personal"],
            "payee": "Transfer to business",
            "amount": "-40.00",
            "cadence": "monthly",
            "next_date": "2026-11-19",
            "category": "Transfer",
        },
    )
    assert created.status_code == 200, created.text
    scheduled_id = int(created.json()["id"])
    with db.begin() as conn:
        source = conn.execute(
            text(
                """
                SELECT id FROM ledger_entries
                WHERE scheduled_id = :scheduled_id AND status = 'planned'
                ORDER BY occurred_on, id
                LIMIT 1
                """
            ),
            {"scheduled_id": scheduled_id},
        ).scalar_one()
        dest = conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source
                )
                VALUES (:account_id, 40.00, '2026-11-19', 'Transfer in', 'planned', 'manual')
                RETURNING id
                """
            ),
            {"account_id": accounts["hidden"]},
        ).scalar_one()
        conn.execute(
            text("UPDATE ledger_entries SET linked_entry_id = :other WHERE id = :entry_id"),
            {"other": dest, "entry_id": source},
        )
        conn.execute(
            text("UPDATE ledger_entries SET linked_entry_id = :other WHERE id = :entry_id"),
            {"other": source, "entry_id": dest},
        )
    return {
        "user_id": user_id,
        "scheduled_id": scheduled_id,
        "source": int(source),
        "dest": int(dest),
        "personal": accounts["personal"],
        "hidden": accounts["hidden"],
    }


def _links(conn: Connection, source: int, dest: int) -> dict[int, int | None]:
    return {
        int(row["id"]): None if row["linked_entry_id"] is None else int(row["linked_entry_id"])
        for row in conn.execute(
            text("SELECT id, linked_entry_id FROM ledger_entries WHERE id IN (:source, :dest)"),
            {"source": source, "dest": dest},
        ).mappings()
    }


def test_stop_schedule_refuses_before_deleting_the_other_account(
    client: TestClient, db: Engine
) -> None:
    seeded = _schedule_with_hidden_link(
        client, db, "louis", "editor", headers=_admin_headers(client)
    )
    with db.connect() as conn:
        with conn.begin():
            with pytest.raises(HTTPException) as caught:
                stop_future_scheduled(conn, seeded["user_id"], seeded["scheduled_id"])
            assert caught.value.status_code == 403
            assert caught.value.detail == DENIED
            assert _links(conn, seeded["source"], seeded["dest"]) == {
                seeded["source"]: seeded["dest"],
                seeded["dest"]: seeded["source"],
            }
            active = conn.execute(
                text("SELECT active FROM scheduled WHERE id = :scheduled_id"),
                {"scheduled_id": seeded["scheduled_id"]},
            ).scalar_one()
            assert active is True

    with db.connect() as conn:
        before_scheduled = int(conn.execute(text("SELECT COUNT(*) FROM scheduled")).scalar_one())
    refused = client.post(
        "/api/scheduled",
        headers=_login(client, "louis"),
        json={
            "account_id": seeded["personal"],
            "payee": "Transfer to business",
            "amount": "-40.00",
            "cadence": "monthly",
            "next_date": "2026-11-19",
            "category": "Transfer",
        },
    )
    assert refused.status_code == 403, refused.text
    assert refused.json() == OWNER_WRITE_REFUSAL
    with db.connect() as conn:
        assert int(conn.execute(text("SELECT COUNT(*) FROM scheduled")).scalar_one()) == before_scheduled
    stopped = client.delete(
        f"/api/scheduled/{seeded['scheduled_id']}/future",
        headers=_login(client, "louis"),
        params={"confirm": "true"},
    )
    assert stopped.status_code == 403, stopped.text
    assert stopped.json() == OWNER_WRITE_REFUSAL
    assert HIDDEN_NAME not in stopped.text
    with db.connect() as conn:
        assert _links(conn, seeded["source"], seeded["dest"]) == {
            seeded["source"]: seeded["dest"],
            seeded["dest"]: seeded["source"],
        }
        active = conn.execute(
            text("SELECT active, archived_at FROM scheduled WHERE id = :scheduled_id"),
            {"scheduled_id": seeded["scheduled_id"]},
        ).mappings().one()
        assert active["active"] is True
        assert active["archived_at"] is None


def test_delete_schedule_refuses_before_deleting_the_other_account(
    client: TestClient, db: Engine
) -> None:
    seeded = _schedule_with_hidden_link(
        client, db, "louis", "editor", headers=_admin_headers(client)
    )
    with db.connect() as conn:
        with conn.begin():
            with pytest.raises(HTTPException) as caught:
                delete_scheduled(conn, seeded["user_id"], seeded["scheduled_id"])
            assert caught.value.status_code == 403
            assert _links(conn, seeded["source"], seeded["dest"]) == {
                seeded["source"]: seeded["dest"],
                seeded["dest"]: seeded["source"],
            }
            row = conn.execute(
                text("SELECT active, archived_at FROM scheduled WHERE id = :scheduled_id"),
                {"scheduled_id": seeded["scheduled_id"]},
            ).mappings().one()
            assert row["active"] is True
            assert row["archived_at"] is None

    with db.connect() as conn:
        before_scheduled = int(conn.execute(text("SELECT COUNT(*) FROM scheduled")).scalar_one())
    refused = client.post(
        "/api/scheduled",
        headers=_login(client, "louis"),
        json={
            "account_id": seeded["personal"],
            "payee": "Another transfer",
            "amount": "-10.00",
            "cadence": "monthly",
            "next_date": "2026-11-19",
        },
    )
    assert refused.status_code == 403, refused.text
    assert refused.json() == OWNER_WRITE_REFUSAL
    with db.connect() as conn:
        assert int(conn.execute(text("SELECT COUNT(*) FROM scheduled")).scalar_one()) == before_scheduled
    deleted = client.delete(
        f"/api/scheduled/{seeded['scheduled_id']}",
        headers=_login(client, "louis"),
        params={"confirm": "true"},
    )
    assert deleted.status_code == 403, deleted.text
    assert deleted.json() == OWNER_WRITE_REFUSAL
    with db.connect() as conn:
        assert _links(conn, seeded["source"], seeded["dest"]) == {
            seeded["source"]: seeded["dest"],
            seeded["dest"]: seeded["source"],
        }


def test_debt_schedule_deactivate_refuses_before_deleting_the_other_account(
    client: TestClient, db: Engine
) -> None:
    accounts = _seed_accounts(db)
    user_id = _create_user(client, "louis", "editor", [accounts["personal"]])
    headers = _login(client, "louis")
    debt_body = {
        "name": "Card",
        "type": "credit_card",
        "current_balance": "100.00",
        "minimum_payment": "25.00",
        "due_day": 15,
        "first_due_on": "2026-11-15",
        "funding_account_id": accounts["personal"],
    }
    with db.connect() as conn:
        before_debts = int(conn.execute(text("SELECT COUNT(*) FROM debts")).scalar_one())
    refused = client.post("/api/debts", headers=headers, json=debt_body)
    assert refused.status_code == 403, refused.text
    assert refused.json() == OWNER_WRITE_REFUSAL
    with db.connect() as conn:
        assert int(conn.execute(text("SELECT COUNT(*) FROM debts")).scalar_one()) == before_debts
    created = client.post(
        "/api/debts",
        headers=_admin_headers(client),
        json=debt_body,
    )
    assert created.status_code == 200, created.text
    debt_id = int(created.json()["id"])
    scheduled_id = int(created.json()["scheduled_id"])
    with db.begin() as conn:
        source = conn.execute(
            text(
                """
                SELECT id FROM ledger_entries
                WHERE scheduled_id = :scheduled_id AND status = 'planned'
                ORDER BY id
                LIMIT 1
                """
            ),
            {"scheduled_id": scheduled_id},
        ).scalar_one()
        dest = conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source
                )
                VALUES (:account_id, 25.00, '2026-11-15', 'Card in', 'planned', 'manual')
                RETURNING id
                """
            ),
            {"account_id": accounts["hidden"]},
        ).scalar_one()
        conn.execute(
            text("UPDATE ledger_entries SET linked_entry_id = :other WHERE id = :entry_id"),
            {"other": dest, "entry_id": source},
        )
        conn.execute(
            text("UPDATE ledger_entries SET linked_entry_id = :other WHERE id = :entry_id"),
            {"other": source, "entry_id": dest},
        )
    with db.connect() as conn:
        with conn.begin():
            fresh = dict(get_debt(conn, user_id, debt_id))
            fresh["status"] = "paused"
            with pytest.raises(HTTPException) as caught:
                ensure_min_schedule(conn, user_id, fresh)
            assert caught.value.status_code == 403
            assert _links(conn, int(source), int(dest)) == {int(source): int(dest), int(dest): int(source)}
            active = conn.execute(
                text("SELECT active FROM scheduled WHERE id = :scheduled_id"),
                {"scheduled_id": scheduled_id},
            ).scalar_one()
            assert active is True

    paused = client.patch(f"/api/debts/{debt_id}", headers=headers, json={"status": "paused"})
    assert paused.status_code == 403, paused.text
    assert paused.json() == OWNER_WRITE_REFUSAL
    assert HIDDEN_NAME not in paused.text
    with db.connect() as conn:
        assert _links(conn, int(source), int(dest)) == {int(source): int(dest), int(dest): int(source)}
        status_value = conn.execute(
            text("SELECT status FROM debts WHERE id = :debt_id"),
            {"debt_id": debt_id},
        ).scalar_one()
        assert status_value == "active"
        active = conn.execute(
            text("SELECT active FROM scheduled WHERE id = :scheduled_id"),
            {"scheduled_id": scheduled_id},
        ).scalar_one()
        assert active is True


def test_owner_stop_with_both_grants_removes_the_planned_pair(
    client: TestClient, db: Engine
) -> None:
    seeded = _schedule_with_hidden_link(client, db, "olivia", "owner")
    _grant(db, seeded["user_id"], seeded["hidden"])
    stopped = client.delete(
        f"/api/scheduled/{seeded['scheduled_id']}/future",
        headers=_login(client, "olivia"),
        params={"confirm": "true"},
    )
    assert stopped.status_code == 200, stopped.text
    assert stopped.json()["active"] is False
    with db.connect() as conn:
        remaining = conn.execute(
            text("SELECT COUNT(*) FROM ledger_entries WHERE id IN (:source, :dest)"),
            {"source": seeded["source"], "dest": seeded["dest"]},
        ).scalar_one()
        assert int(remaining) == 0
