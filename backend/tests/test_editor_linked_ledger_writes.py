"""Editor agents do not write the ledger. Envelope writes are a separate gate.

POST and PATCH on a linked account get the same refusal as an unlinked
account, a transfer, and every other ledger write. A debt_id on that body
does not move a debt funded from an account the editor is not linked to.
Owner sessions still write.
"""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.auth.owner_write import OWNER_WRITE_REFUSAL

PASSWORD = "EditorPassword123!"


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _user(client: TestClient, username: str, role: str, account_ids: list[int]) -> dict[str, str]:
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
    token = client.post(
        "/api/auth/login",
        json={"username": username, "password": PASSWORD},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _agent_for(client: TestClient, username: str, password_headers: dict[str, str]) -> dict[str, str]:
    user_id = client.get("/api/auth/me", headers=password_headers).json()["id"]
    issued = client.post(
        f"/api/admin/users/{user_id}/agent-credential",
        headers=_admin_headers(client),
    )
    assert issued.status_code == 200, issued.text
    authed = client.post("/api/agent/auth", json={"agent_secret": issued.json()["agent_secret"]})
    assert authed.status_code == 200, authed.text
    return {"Authorization": f"Bearer {authed.json()['access_token']}"}


def _grant(db: Engine, username: str, account_ids: list[int]) -> None:
    """user_accounts row. Admin create can leave a link pending owner approval."""
    with db.begin() as conn:
        user_id = conn.execute(
            text("SELECT id FROM users WHERE username = :username"),
            {"username": username},
        ).scalar_one()
        for account_id in account_ids:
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


def _accounts(db: Engine) -> tuple[int, int]:
    with db.begin() as conn:
        personal = conn.execute(
            text(
                """
                INSERT INTO accounts (name, type, active)
                VALUES ('Personal Checking', 'checking', true)
                RETURNING id
                """
            )
        ).scalar_one()
        business = conn.execute(
            text(
                """
                INSERT INTO accounts (name, type, active)
                VALUES ('Business Checking', 'checking', true)
                RETURNING id
                """
            )
        ).scalar_one()
    return int(personal), int(business)


def _post_entry(
    client: TestClient, headers: dict[str, str], account_id: int, payee: str
) -> dict:
    response = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "-12.00",
            "occurred_on": "2026-09-04",
            "payee": payee,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["entry"]


def _row(db: Engine, entry_id: int) -> dict:
    with db.connect() as conn:
        row = conn.execute(
            text("SELECT account_id, payee FROM ledger_entries WHERE id = :id"),
            {"id": entry_id},
        ).mappings().one()
    return dict(row)


def _count(db: Engine, table: str) -> int:
    statements = {
        "ledger_entries": "SELECT COUNT(*) FROM ledger_entries",
        "statements": "SELECT COUNT(*) FROM statements",
        "budget_envelopes": "SELECT COUNT(*) FROM budget_envelopes",
    }
    with db.connect() as conn:
        return int(conn.execute(text(statements[table])).scalar_one())


def test_editor_agent_patch_on_linked_account_is_denied(client: TestClient, db: Engine) -> None:
    personal, business = _accounts(db)
    owner = _user(client, "house", "owner", [personal, business])
    editor = _user(client, "books", "editor", [personal])
    _grant(db, "books", [personal])
    agent = _agent_for(client, "books", editor)
    entry = _post_entry(client, owner, personal, "Wawa")

    response = client.patch(
        f"/api/ledger/{entry['id']}",
        headers=agent,
        json={"payee": "Market"},
    )
    assert response.status_code == 403, response.text
    assert response.json() == OWNER_WRITE_REFUSAL
    stored = _row(db, entry["id"])
    assert stored["payee"] == "Wawa"
    assert stored["account_id"] == personal
    me = client.get("/api/auth/me", headers=agent)
    assert me.status_code == 200, me.text
    assert me.json()["role"] == "editor"


def test_editor_agent_post_on_linked_account_is_denied(client: TestClient, db: Engine) -> None:
    personal, business = _accounts(db)
    _user(client, "house", "owner", [personal, business])
    editor = _user(client, "books", "editor", [personal])
    _grant(db, "books", [personal])
    agent = _agent_for(client, "books", editor)
    before = _count(db, "ledger_entries")

    response = client.post(
        "/api/ledger",
        headers=agent,
        json={
            "account_id": personal,
            "amount": "-8.00",
            "occurred_on": "2026-09-05",
            "payee": "Market",
        },
    )
    assert response.status_code == 403, response.text
    assert response.json() == OWNER_WRITE_REFUSAL
    assert _count(db, "ledger_entries") == before


def test_editor_agent_patch_on_unlinked_account_is_denied(client: TestClient, db: Engine) -> None:
    personal, business = _accounts(db)
    owner = _user(client, "house", "owner", [personal, business])
    editor = _user(client, "books", "editor", [personal])
    _grant(db, "books", [personal])
    agent = _agent_for(client, "books", editor)
    entry = _post_entry(client, owner, business, "Vendor")

    response = client.patch(
        f"/api/ledger/{entry['id']}",
        headers=agent,
        json={"payee": "Sneaky", "account_id": personal},
    )
    assert response.status_code == 403, response.text
    assert response.json() == OWNER_WRITE_REFUSAL
    stored = _row(db, entry["id"])
    assert stored["payee"] == "Vendor"
    assert stored["account_id"] == business


def test_editor_agent_post_on_unlinked_account_is_denied(client: TestClient, db: Engine) -> None:
    personal, business = _accounts(db)
    _user(client, "house", "owner", [personal, business])
    editor = _user(client, "books", "editor", [personal])
    _grant(db, "books", [personal])
    agent = _agent_for(client, "books", editor)
    before = _count(db, "ledger_entries")

    response = client.post(
        "/api/ledger",
        headers=agent,
        json={
            "account_id": business,
            "amount": "-8.00",
            "occurred_on": "2026-09-05",
            "payee": "Vendor",
        },
    )
    assert response.status_code == 403, response.text
    assert response.json() == OWNER_WRITE_REFUSAL
    assert _count(db, "ledger_entries") == before


def test_editor_agent_patch_with_different_account_id_is_denied(
    client: TestClient, db: Engine
) -> None:
    personal, savings = _accounts(db)
    owner = _user(client, "house", "owner", [personal, savings])
    editor = _user(client, "books", "editor", [personal, savings])
    _grant(db, "books", [personal, savings])
    agent = _agent_for(client, "books", editor)
    entry = _post_entry(client, owner, personal, "Wawa")

    response = client.patch(
        f"/api/ledger/{entry['id']}",
        headers=agent,
        json={"account_id": savings, "payee": "Moved"},
    )
    assert response.status_code == 403, response.text
    assert response.json() == OWNER_WRITE_REFUSAL
    stored = _row(db, entry["id"])
    assert stored["account_id"] == personal
    assert stored["payee"] == "Wawa"


def test_editor_agent_patch_moving_entry_to_unlinked_account_is_denied(
    client: TestClient, db: Engine
) -> None:
    personal, business = _accounts(db)
    owner = _user(client, "house", "owner", [personal, business])
    editor = _user(client, "books", "editor", [personal])
    _grant(db, "books", [personal])
    agent = _agent_for(client, "books", editor)
    entry = _post_entry(client, owner, personal, "Wawa")

    response = client.patch(
        f"/api/ledger/{entry['id']}",
        headers=agent,
        json={"account_id": business, "payee": "Moved"},
    )
    assert response.status_code == 403, response.text
    assert response.json() == OWNER_WRITE_REFUSAL
    stored = _row(db, entry["id"])
    assert stored["account_id"] == personal
    assert stored["payee"] == "Wawa"


def test_editor_agent_non_ledger_write_is_denied(client: TestClient, db: Engine) -> None:
    personal, business = _accounts(db)
    _user(client, "house", "owner", [personal, business])
    editor = _user(client, "books", "editor", [personal])
    _grant(db, "books", [personal])
    agent = _agent_for(client, "books", editor)

    statement = client.post(
        "/api/statements",
        headers=agent,
        json={
            "account_id": personal,
            "period_end": "2026-08-31",
            "ending_balance": "100.00",
        },
    )
    assert statement.status_code == 403, statement.text
    assert statement.json() == OWNER_WRITE_REFUSAL

    # Linked envelope assigns are covered separately. This account is not linked.
    envelopes = client.put(
        "/api/envelopes",
        headers=agent,
        json={
            "account_id": business,
            "month": "2026-09",
            "category": "Personal",
            "assigned": "50.00",
        },
    )
    assert envelopes.status_code == 403, envelopes.text
    assert envelopes.json() == OWNER_WRITE_REFUSAL
    assert _count(db, "statements") == 0
    assert _count(db, "budget_envelopes") == 0


def test_owner_ledger_writes_stay_allowed(client: TestClient, db: Engine) -> None:
    personal, business = _accounts(db)
    owner = _user(client, "house", "owner", [personal, business])
    agent = _agent_for(client, "house", owner)
    created = client.post(
        "/api/ledger",
        headers=owner,
        json={
            "account_id": personal,
            "amount": "-4.00",
            "occurred_on": "2026-09-06",
            "payee": "Market",
        },
    )
    assert created.status_code == 200, created.text
    entry_id = created.json()["entry"]["id"]

    patched = client.patch(
        f"/api/ledger/{entry_id}",
        headers=agent,
        json={"payee": "Owner Agent", "account_id": business},
    )
    assert patched.status_code == 200, patched.text
    stored = _row(db, entry_id)
    assert stored["payee"] == "Owner Agent"
    assert stored["account_id"] == personal
    me = client.get("/api/auth/me", headers=owner)
    assert me.json()["role"] == "owner"


def _ledger_state(db: Engine) -> list[tuple]:
    with db.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT id, account_id, amount, payee, status, linked_entry_id
                FROM ledger_entries
                ORDER BY id
                """
            )
        ).all()
    return [tuple(row) for row in rows]


def test_editor_agent_post_and_patch_transfer_to_unlinked_account_is_denied(
    client: TestClient, db: Engine
) -> None:
    personal, business = _accounts(db)
    owner = _user(client, "house", "owner", [personal, business])
    editor = _user(client, "books", "editor", [personal])
    _grant(db, "books", [personal])
    agent = _agent_for(client, "books", editor)
    entry = _post_entry(client, owner, personal, "Wawa")
    before = _ledger_state(db)

    posted = client.post(
        "/api/ledger",
        headers=agent,
        json={
            "account_id": personal,
            "amount": "-8.00",
            "occurred_on": "2026-09-05",
            "payee": "Transfer",
            "transfer_account_id": business,
        },
    )
    assert posted.status_code == 403, posted.text
    assert posted.json() == OWNER_WRITE_REFUSAL
    assert _ledger_state(db) == before

    patched = client.patch(
        f"/api/ledger/{entry['id']}",
        headers=agent,
        json={"transfer_account_id": business, "payee": "Moved"},
    )
    assert patched.status_code == 403, patched.text
    assert patched.json() == OWNER_WRITE_REFUSAL
    assert _ledger_state(db) == before


def test_editor_agent_patch_clearing_transfer_on_unlinked_counterpart_is_denied(
    client: TestClient, db: Engine
) -> None:
    personal, business = _accounts(db)
    owner = _user(client, "house", "owner", [personal, business])
    editor = _user(client, "books", "editor", [personal])
    _grant(db, "books", [personal])
    agent = _agent_for(client, "books", editor)
    created = client.post(
        "/api/ledger",
        headers=owner,
        json={
            "account_id": personal,
            "amount": "-12.00",
            "occurred_on": "2026-09-04",
            "payee": "Wawa",
            "transfer_account_id": business,
        },
    )
    assert created.status_code == 200, created.text
    entry_id = created.json()["entry"]["id"]
    before = _ledger_state(db)
    assert len(before) == 2

    response = client.patch(
        f"/api/ledger/{entry_id}",
        headers=agent,
        json={"status": "cleared"},
    )
    assert response.status_code == 403, response.text
    assert response.json() == OWNER_WRITE_REFUSAL
    assert _ledger_state(db) == before


def test_editor_agent_missing_and_unlinked_patch_share_one_refusal(
    client: TestClient, db: Engine
) -> None:
    personal, business = _accounts(db)
    owner = _user(client, "house", "owner", [personal, business])
    editor = _user(client, "books", "editor", [personal])
    _grant(db, "books", [personal])
    agent = _agent_for(client, "books", editor)
    entry = _post_entry(client, owner, business, "Vendor")
    before = _ledger_state(db)
    body = {"payee": "Sneaky"}

    missing = client.patch("/api/ledger/999999999", headers=agent, json=body)
    unlinked = client.patch(f"/api/ledger/{entry['id']}", headers=agent, json=body)
    assert missing.status_code == 403, missing.text
    assert unlinked.status_code == 403, unlinked.text
    assert missing.content == unlinked.content
    assert missing.json() == OWNER_WRITE_REFUSAL
    assert _ledger_state(db) == before


def test_editor_agent_other_ledger_writes_are_denied(client: TestClient, db: Engine) -> None:
    personal, business = _accounts(db)
    owner = _user(client, "house", "owner", [personal, business])
    editor = _user(client, "books", "editor", [personal])
    _grant(db, "books", [personal])
    agent = _agent_for(client, "books", editor)
    entry = _post_entry(client, owner, personal, "Wawa")
    before = _ledger_state(db)

    deleted = client.delete(f"/api/ledger/{entry['id']}", headers=agent)
    assert deleted.status_code == 403, deleted.text
    assert deleted.json() == OWNER_WRITE_REFUSAL

    batch = client.post(
        "/api/ledger/batch",
        headers=agent,
        json={
            "account_id": personal,
            "import_key": "editor-batch",
            "entries": [
                {
                    "client_id": "row-1",
                    "payee": "Market",
                    "amount": "-3.00",
                    "occurred_on": "2026-09-06",
                }
            ],
        },
    )
    assert batch.status_code == 403, batch.text
    assert batch.json() == OWNER_WRITE_REFUSAL

    categorized = client.post(
        "/api/ledger/categorize",
        headers=agent,
        json={"rows": [{"id": entry["id"], "category": "Groceries"}]},
    )
    assert categorized.status_code == 403, categorized.text
    assert categorized.json() == OWNER_WRITE_REFUSAL

    removed = client.post(
        "/api/ledger/import-batch/remove",
        headers=agent,
        json={"account_id": personal, "import_key": "editor-batch"},
    )
    assert removed.status_code == 403, removed.text
    assert removed.json() == OWNER_WRITE_REFUSAL
    assert _ledger_state(db) == before


def _debt_balance(db: Engine, debt_id: int) -> str:
    with db.connect() as conn:
        value = conn.execute(
            text("SELECT current_balance FROM debts WHERE id = :id"),
            {"id": debt_id},
        ).scalar_one()
    return f"{value:.2f}"


def test_editor_agent_ledger_debt_id_cannot_move_debt_funded_from_unlinked_account(
    client: TestClient, db: Engine
) -> None:
    """NMR-566: a debt grant plus a ledger debt_id must not pay a debt funded elsewhere."""
    personal, business = _accounts(db)
    owner = _user(client, "house", "owner", [personal, business])
    editor = _user(client, "books", "editor", [personal])
    _grant(db, "books", [personal])
    agent = _agent_for(client, "books", editor)
    created = client.post(
        "/api/debts",
        headers=owner,
        json={
            "name": "Chase Sapphire",
            "type": "credit_card",
            "current_balance": "4200.00",
            "apr": "22.90",
            "minimum_payment": "95.00",
            "due_day": 18,
            "funding_account_id": business,
        },
    )
    assert created.status_code == 200, created.text
    debt_id = created.json()["id"]
    assert created.json()["funding_account_id"] == business
    with db.begin() as conn:
        editor_id = conn.execute(
            text("SELECT id FROM users WHERE username = 'books'"),
        ).scalar_one()
        conn.execute(
            text("INSERT INTO user_debts (user_id, debt_id) VALUES (:user_id, :debt_id)"),
            {"user_id": editor_id, "debt_id": debt_id},
        )
        linked_business = conn.execute(
            text(
                """
                SELECT 1 FROM user_accounts
                WHERE user_id = :user_id AND account_id = :account_id
                """
            ),
            {"user_id": editor_id, "account_id": business},
        ).scalar()
    assert linked_business is None
    entry = client.post(
        "/api/ledger",
        headers=owner,
        json={
            "account_id": personal,
            "amount": "-250.00",
            "occurred_on": "2026-09-04",
            "payee": "Chase payment",
            "status": "cleared",
            "splits": [{"category": "Debt", "amount": "250.00"}],
        },
    )
    assert entry.status_code == 200, entry.text
    entry_id = entry.json()["entry"]["id"]
    before = _ledger_state(db)
    assert _debt_balance(db, debt_id) == "4200.00"

    posted = client.post(
        "/api/ledger",
        headers=agent,
        json={
            "account_id": personal,
            "amount": "-250.00",
            "occurred_on": "2026-09-05",
            "payee": "Chase payment",
            "status": "cleared",
            "debt_id": debt_id,
            "splits": [{"category": "Debt", "amount": "250.00"}],
        },
    )
    patched = client.patch(
        f"/api/ledger/{entry_id}",
        headers=agent,
        json={"debt_id": debt_id},
    )
    direct = client.patch(
        f"/api/debts/{debt_id}",
        headers=agent,
        json={"current_balance": "0.00"},
    )
    assert posted.status_code == 403, posted.text
    assert patched.status_code == 403, patched.text
    assert direct.status_code == 403, direct.text
    assert posted.json() == OWNER_WRITE_REFUSAL
    assert patched.json() == OWNER_WRITE_REFUSAL
    assert direct.json() == OWNER_WRITE_REFUSAL
    assert _ledger_state(db) == before
    assert _debt_balance(db, debt_id) == "4200.00"

    owner_paid = client.post(
        "/api/ledger",
        headers=owner,
        json={
            "account_id": personal,
            "amount": "-250.00",
            "occurred_on": "2026-09-05",
            "payee": "Chase payment",
            "status": "cleared",
            "debt_id": debt_id,
            "splits": [{"category": "Debt", "amount": "250.00"}],
        },
    )
    assert owner_paid.status_code == 200, owner_paid.text
    assert _debt_balance(db, debt_id) == "3950.00"
