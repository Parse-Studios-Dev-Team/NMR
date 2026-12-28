"""Editor agents may assign and rebalance envelopes only on linked accounts.

Accounts 11 and 12 are the personal accounts. Account 13 is the business
account and stays closed. A password editor, a delete, and every other
owner-only write stay refused.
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


def _agent_for(client: TestClient, password_headers: dict[str, str]) -> dict[str, str]:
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


def _household(db: Engine) -> None:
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
        conn.execute(text("SELECT setval(pg_get_serial_sequence('accounts', 'id'), 13)"))


def _put(
    client: TestClient,
    headers: dict[str, str],
    account_id: int,
    *,
    category: str = "Groceries",
    assigned: str = "40.00",
    extra: dict | None = None,
    params: dict | None = None,
) -> object:
    body = {
        "account_id": account_id,
        "month": "2026-09",
        "category": category,
        "assigned": assigned,
    }
    if extra:
        body.update(extra)
    return client.put("/api/envelopes", headers=headers, json=body, params=params or {})


def _assigned(db: Engine, account_id: int, category: str) -> str | None:
    with db.connect() as conn:
        value = conn.execute(
            text(
                """
                SELECT e.assigned
                FROM budget_envelopes e
                INNER JOIN budget_months m ON m.id = e.budget_month_id
                INNER JOIN categories c ON c.id = e.category_id
                WHERE m.account_id = :account_id AND c.name = :category
                """
            ),
            {"account_id": account_id, "category": category},
        ).scalar_one_or_none()
    return None if value is None else f"{value:.2f}"


def _envelope_id(db: Engine, account_id: int, category: str) -> int:
    with db.connect() as conn:
        return int(
            conn.execute(
                text(
                    """
                    SELECT e.id
                    FROM budget_envelopes e
                    INNER JOIN budget_months m ON m.id = e.budget_month_id
                    INNER JOIN categories c ON c.id = e.category_id
                    WHERE m.account_id = :account_id AND c.name = :category
                    """
                ),
                {"account_id": account_id, "category": category},
            ).scalar_one()
        )


def _audits(db: Engine, user_id: int) -> list[dict]:
    with db.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT action, entity, entity_id, payload
                FROM audit_log
                WHERE user_id = :user_id
                ORDER BY id
                """
            ),
            {"user_id": user_id},
        ).mappings().all()
    return [dict(row) for row in rows]


def test_editor_agent_assigns_envelopes_on_linked_accounts_11_and_12(
    client: TestClient, db: Engine
) -> None:
    _household(db)
    owner = _user(client, "house", "owner", [11, 12, 13])
    editor = _user(client, "books", "editor", [])
    _grant(db, "books", [11, 12])
    agent = _agent_for(client, editor)
    editor_id = client.get("/api/auth/me", headers=agent).json()["id"]

    savings = _put(client, agent, 11, category="Rent", assigned="15.00")
    checking = _put(client, agent, 12, category="Groceries", assigned="40.00")
    assert savings.status_code == 200, savings.text
    assert checking.status_code == 200, checking.text
    assert _assigned(db, 11, "Rent") == "15.00"
    assert _assigned(db, 12, "Groceries") == "40.00"
    audits = _audits(db, editor_id)
    assert [row["action"] for row in audits] == ["assign", "assign"]
    assert {row["entity"] for row in audits} == {"budget_envelope"}
    assert {row["entity_id"] for row in audits} == {
        _envelope_id(db, 11, "Rent"),
        _envelope_id(db, 12, "Groceries"),
    }

    dry = client.post(
        "/api/budget-guard/rebalance",
        headers=agent,
        json={"account_id": 12, "month": "2026-09"},
    )
    assert dry.status_code == 200, dry.text
    proposal_id = dry.json()["proposal_id"]
    applied = client.post(
        "/api/budget-guard/apply",
        headers=agent,
        json={"proposal_id": proposal_id},
    )
    assert applied.status_code == 200, applied.text
    assert applied.json()["account_id"] == 12
    actions = [row["action"] for row in _audits(db, editor_id)]
    assert actions[-2:] == ["propose", "apply"]
    assert _assigned(db, 12, "Groceries") == "40.00"
    owner_id = client.get("/api/auth/me", headers=owner).json()["id"]
    assert _audits(db, owner_id) == []


def test_editor_agent_envelope_write_on_unlinked_account_is_denied(
    client: TestClient, db: Engine
) -> None:
    _household(db)
    _user(client, "house", "owner", [11, 12, 13])
    editor = _user(client, "books", "editor", [])
    _grant(db, "books", [11, 12])
    agent = _agent_for(client, editor)
    editor_id = client.get("/api/auth/me", headers=agent).json()["id"]

    refused = _put(client, agent, 13)
    assert refused.status_code == 403, refused.text
    assert refused.json() == OWNER_WRITE_REFUSAL
    assert _assigned(db, 13, "Groceries") is None

    dry = client.post(
        "/api/budget-guard/rebalance",
        headers=agent,
        json={"account_id": 13, "month": "2026-09"},
    )
    assert dry.status_code == 403, dry.text
    assert dry.json() == OWNER_WRITE_REFUSAL
    assert _audits(db, editor_id) == []
    with db.connect() as conn:
        proposals = conn.execute(text("SELECT COUNT(*) FROM household_proposals")).scalar_one()
    assert proposals == 0


def test_editor_agent_mismatched_envelope_account_is_denied(
    client: TestClient, db: Engine
) -> None:
    _household(db)
    owner = _user(client, "house", "owner", [11, 12, 13])
    editor = _user(client, "books", "editor", [])
    _grant(db, "books", [11, 12])
    agent = _agent_for(client, editor)
    created = _put(client, owner, 13, category="Groceries", assigned="10.00")
    assert created.status_code == 200, created.text
    foreign_id = _envelope_id(db, 13, "Groceries")

    refused = _put(client, agent, 12, extra={"envelope_id": foreign_id})
    assert refused.status_code == 403, refused.text
    assert refused.json() == OWNER_WRITE_REFUSAL
    assert _assigned(db, 12, "Groceries") is None
    assert _assigned(db, 13, "Groceries") == "10.00"

    mismatch = _put(client, agent, 12, params={"account_id": 13})
    assert mismatch.status_code == 403, mismatch.text
    assert mismatch.json() == OWNER_WRITE_REFUSAL
    assert _assigned(db, 12, "Groceries") is None


def test_editor_agent_apply_for_unlinked_or_missing_proposal_is_denied(
    client: TestClient, db: Engine
) -> None:
    _household(db)
    owner = _user(client, "house", "owner", [11, 12, 13])
    editor = _user(client, "books", "editor", [])
    _grant(db, "books", [11, 12])
    agent = _agent_for(client, editor)
    dry = client.post(
        "/api/budget-guard/rebalance",
        headers=owner,
        json={"account_id": 13, "month": "2026-09"},
    )
    assert dry.status_code == 200, dry.text
    unlinked = client.post(
        "/api/budget-guard/apply",
        headers=agent,
        json={"proposal_id": dry.json()["proposal_id"]},
    )
    missing = client.post(
        "/api/budget-guard/apply",
        headers=agent,
        json={"proposal_id": 999999999},
    )
    assert unlinked.status_code == 403, unlinked.text
    assert missing.status_code == 403, missing.text
    assert unlinked.content == missing.content
    assert unlinked.json() == OWNER_WRITE_REFUSAL
    with db.connect() as conn:
        applied = conn.execute(
            text("SELECT applied_at FROM household_proposals WHERE id = :id"),
            {"id": dry.json()["proposal_id"]},
        ).scalar_one()
    assert applied is None


def test_editor_agent_envelope_delete_and_other_owner_writes_stay_denied(
    client: TestClient, db: Engine
) -> None:
    _household(db)
    owner = _user(client, "house", "owner", [11, 12, 13])
    password = _user(client, "books", "editor", [])
    _grant(db, "books", [11, 12])
    agent = _agent_for(client, password)
    created = _put(client, owner, 12, category="Groceries", assigned="10.00")
    assert created.status_code == 200, created.text
    entry = client.post(
        "/api/ledger",
        headers=owner,
        json={
            "account_id": 12,
            "amount": "-4.00",
            "occurred_on": "2026-09-04",
            "payee": "Market",
        },
    )
    assert entry.status_code == 200, entry.text

    merge = client.post(
        "/api/categories/merge",
        headers=agent,
        json={"source": "Groceries", "target": "Dining"},
    )
    assert merge.status_code == 403, merge.text
    assert merge.json() == OWNER_WRITE_REFUSAL
    assert _assigned(db, 12, "Groceries") == "10.00"

    deleted = client.delete(f"/api/ledger/{entry.json()['entry']['id']}", headers=agent)
    assert deleted.status_code == 403, deleted.text
    assert deleted.json() == OWNER_WRITE_REFUSAL

    statement = client.post(
        "/api/statements",
        headers=agent,
        json={"account_id": 12, "period_end": "2026-08-31", "ending_balance": "100.00"},
    )
    assert statement.status_code == 403, statement.text
    assert statement.json() == OWNER_WRITE_REFUSAL

    password_put = _put(client, password, 12)
    assert password_put.status_code == 403, password_put.text
    assert password_put.json() == OWNER_WRITE_REFUSAL
    assert _assigned(db, 12, "Groceries") == "10.00"


def test_owner_envelope_write_is_unchanged(client: TestClient, db: Engine) -> None:
    _household(db)
    owner = _user(client, "house", "owner", [11, 12, 13])
    owner_id = client.get("/api/auth/me", headers=owner).json()["id"]
    response = _put(client, owner, 12, category="Groceries", assigned="25.00")
    assert response.status_code == 200, response.text
    assert _assigned(db, 12, "Groceries") == "25.00"
    assert _audits(db, owner_id) == []
