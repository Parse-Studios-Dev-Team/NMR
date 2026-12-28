"""Category rules apply to one account unless explicitly marked global."""

from pathlib import Path

import httpx
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.auth.owner_write import OWNER_WRITE_REFUSAL
from client import NmrHttpClient
from tools import (
    add_transactions,
    apply_rules,
    create_category_rule,
    create_client_account,
    reset_current_account,
)


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _seed_account(engine: Engine, name: str, username: str = "admin") -> int:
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
        user_id = conn.execute(
            text("SELECT id FROM users WHERE username = :username"),
            {"username": username},
        ).scalar_one()
        conn.execute(
            text("INSERT INTO user_accounts (user_id, account_id) VALUES (:user_id, :account_id)"),
            {"user_id": user_id, "account_id": account_id},
        )
        conn.execute(
            text(
                """
                INSERT INTO statements (account_id, period_end, ending_balance)
                VALUES (:account_id, '2026-08-01', 1000.00)
                """
            ),
            {"account_id": account_id},
        )
    return int(account_id)


def _post_row(client: TestClient, headers: dict[str, str], account_id: int, payee: str) -> dict:
    response = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "-20.00",
            "occurred_on": "2026-08-10",
            "payee": payee,
            "status": "cleared",
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["entry"]


def test_account_rule_does_not_categorize_another_accounts_rows(client: TestClient, db: Engine) -> None:
    headers = _admin_headers(client)
    account_a = _seed_account(db, "Shop A")
    account_b = _seed_account(db, "Shop B")
    created = client.post(
        "/api/category-rules",
        headers=headers,
        json={
            "match_text": "Publix",
            "category": "Groceries",
            "direction": "debit",
            "account_id": account_a,
        },
    )
    assert created.status_code == 200, created.text

    entry_b = _post_row(client, headers, account_b, "Publix Super Market")
    assert entry_b["splits"] == []
    entry_a = _post_row(client, headers, account_a, "Publix Super Market")
    assert entry_a["splits"] == [{"category": "Groceries", "amount": "20.00"}]
    rule = created.json()["rule"]
    assert rule["account_id"] == account_a
    assert rule["is_global"] is False


def test_global_rule_categorizes_every_account(client: TestClient, db: Engine) -> None:
    headers = _admin_headers(client)
    account_a = _seed_account(db, "Shop A")
    account_b = _seed_account(db, "Shop B")
    created = client.post(
        "/api/category-rules",
        headers=headers,
        json={
            "match_text": "Publix",
            "category": "Groceries",
            "direction": "debit",
            "is_global": True,
        },
    )
    assert created.status_code == 200, created.text
    rule = created.json()["rule"]
    assert rule["is_global"] is True
    assert rule["account_id"] is None

    entry_a = _post_row(client, headers, account_a, "Publix Super Market")
    entry_b = _post_row(client, headers, account_b, "Publix Super Market")
    assert entry_a["splits"] == [{"category": "Groceries", "amount": "20.00"}]
    assert entry_b["splits"] == [{"category": "Groceries", "amount": "20.00"}]


def test_list_category_rules_filters_by_account_and_includes_globals(
    client: TestClient, db: Engine
) -> None:
    headers = _admin_headers(client)
    account_a = _seed_account(db, "Shop A")
    account_b = _seed_account(db, "Shop B")
    rule_a = client.post(
        "/api/category-rules",
        headers=headers,
        json={"match_text": "Publix", "category": "Shop Supplies", "account_id": account_a},
    ).json()["rule"]["id"]
    rule_b = client.post(
        "/api/category-rules",
        headers=headers,
        json={"match_text": "Shell", "category": "Fuel", "account_id": account_b},
    ).json()["rule"]["id"]
    global_rule = client.post(
        "/api/category-rules",
        headers=headers,
        json={"match_text": "Rent", "category": "Housing", "is_global": True},
    ).json()["rule"]["id"]

    listed = client.get("/api/category-rules", headers=headers, params={"account_id": account_a})
    assert listed.status_code == 200, listed.text
    ids = {row["id"] for row in listed.json()["rules"]}
    assert rule_a in ids
    assert global_rule in ids
    assert rule_b not in ids


def _count(db: Engine, table: str) -> int:
    with db.connect() as conn:
        return int(conn.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar_one())


def _admin_mcp(client: TestClient) -> NmrHttpClient:
    token = _admin_headers(client)["Authorization"].removeprefix("Bearer ")
    return NmrHttpClient(http=client, token=token)


def _agent(client: TestClient) -> NmrHttpClient:
    token = client.post(
        "/api/agent/auth",
        json={"agent_secret": "test-agent-shared-secret-32chars"},
    ).json()["access_token"]
    return NmrHttpClient(http=client, token=token)


def _rule_account_ids(client: TestClient) -> list[int | None]:
    token = client.post(
        "/api/agent/auth",
        json={"agent_secret": "test-agent-shared-secret-32chars"},
    ).json()["access_token"]
    listed = client.get(
        "/api/category-rules",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert listed.status_code == 200, listed.text
    return [row["account_id"] for row in listed.json()["rules"]]


def test_mcp_omitted_account_id_does_not_copy_the_rule_onto_every_account(
    client: TestClient, db: Engine
) -> None:
    reset_current_account()
    first = _seed_account(db, "Owned Shop", "automation")
    second = _seed_account(db, "Second Shop", "automation")
    _seed_account(db, "Other Shop", "admin")
    result = create_category_rule(
        _agent(client),
        {"match_text": "FAKEPAY PAYROLL", "match_type": "contains", "category": "Payroll"},
    )
    assert result.get("attached_account_ids") is None
    assert "every account" in str(result.get("detail", "")).lower()
    assert _rule_account_ids(client) == []
    assert first not in _rule_account_ids(client)
    assert second not in _rule_account_ids(client)


def test_mcp_rule_without_account_id_is_rejected_after_an_account_was_opened(
    client: TestClient, db: Engine
) -> None:
    reset_current_account()
    mcp = _agent(client)
    before_accounts = _count(db, "accounts")
    before_rules = _count(db, "category_rules")
    with pytest.raises(httpx.HTTPStatusError) as caught:
        create_client_account(mcp, {"name": "Client A Shop", "type": "checking"})
    assert "ACCESS_DENIED" in str(caught.value)
    assert caught.value.response.json() == OWNER_WRITE_REFUSAL
    assert _count(db, "accounts") == before_accounts
    admin = _admin_headers(client)
    for name in ("Client A Shop", "Client B Shop"):
        opened = client.post(
            "/api/accounts",
            headers=admin,
            json={"name": name, "type": "checking"},
        )
        assert opened.status_code == 200, opened.text
    result = create_category_rule(
        mcp,
        {"match_text": "FAKE RENT", "category": "Rent"},
    )
    assert result.get("status") == 400
    detail = str(result.get("detail", "")).lower()
    assert "account_id" in detail
    assert _rule_account_ids(client) == []
    assert _count(db, "category_rules") == before_rules


def test_mcp_rule_for_the_current_account_does_not_file_another_clients_row(
    client: TestClient, db: Engine
) -> None:
    reset_current_account()
    auto = _agent(client)
    before_accounts = _count(db, "accounts")
    with pytest.raises(httpx.HTTPStatusError) as caught:
        create_client_account(auto, {"name": "Client A Books", "type": "checking"})
    assert "ACCESS_DENIED" in str(caught.value)
    assert caught.value.response.json() == OWNER_WRITE_REFUSAL
    assert _count(db, "accounts") == before_accounts
    mcp = _admin_mcp(client)
    admin = _admin_headers(client)
    opened_a = create_client_account(mcp, {"name": "Client A Books", "type": "checking"})
    added = add_transactions(
        mcp,
        {
            "account_id": opened_a["id"],
            "import_key": "rent-a",
            "default_status": "cleared",
            "entries": [
                {
                    "client_id": "rent-1",
                    "amount": "-900.00",
                    "occurred_on": "2026-09-03",
                    "payee": "FAKE RENT",
                }
            ],
        },
    )
    entry_id = added["created"][0]["id"]
    opened_b = create_client_account(mcp, {"name": "Client B Books", "type": "checking"})
    before_rules = _count(db, "category_rules")
    with pytest.raises(httpx.HTTPStatusError) as ruled:
        create_category_rule(
            auto,
            {"match_text": "FAKE RENT", "category": "Rent", "account_id": opened_b["id"]},
        )
    assert "ACCESS_DENIED" in str(ruled.value)
    assert _count(db, "category_rules") == before_rules
    created = create_category_rule(
        mcp,
        {"match_text": "FAKE RENT", "category": "Rent", "account_id": opened_b["id"]},
    )
    assert created["rule"]["account_id"] == opened_b["id"]
    assert created["rule"]["account_id"] != opened_a["id"]
    applied = apply_rules(mcp, {"account_id": opened_a["id"]})
    assert applied.get("updated", applied.get("changed", 0)) in (0, [])
    refused = apply_rules(auto, {"account_id": opened_a["id"]})
    assert refused["status"] == 403
    assert refused["code"] == "ACCESS_DENIED"
    entry = client.get(f"/api/ledger/{entry_id}", headers=admin)
    assert entry.status_code == 200, entry.text
    assert entry.json()["splits"] == []


def test_mcp_rejects_a_global_rule(client: TestClient, db: Engine) -> None:
    reset_current_account()
    mcp = _agent(client)
    before_accounts = _count(db, "accounts")
    before_rules = _count(db, "category_rules")
    with pytest.raises(httpx.HTTPStatusError) as caught:
        create_client_account(mcp, {"name": "Client A Only", "type": "checking"})
    assert "ACCESS_DENIED" in str(caught.value)
    assert caught.value.response.json() == OWNER_WRITE_REFUSAL
    assert _count(db, "accounts") == before_accounts
    opened = client.post(
        "/api/accounts",
        headers=_admin_headers(client),
        json={"name": "Client A Only", "type": "checking"},
    )
    assert opened.status_code == 200, opened.text
    result = create_category_rule(
        mcp,
        {"match_text": "FAKE RENT", "category": "Rent", "is_global": True},
    )
    assert result.get("status") == 400
    detail = str(result.get("detail", "")).lower()
    assert "global" in detail
    assert "admin" in detail
    assert _rule_account_ids(client) == []
    assert _count(db, "category_rules") == before_rules


def test_create_rule_requires_account_or_explicit_global(client: TestClient, db: Engine) -> None:
    headers = _admin_headers(client)
    missing = client.post(
        "/api/category-rules",
        headers=headers,
        json={"match_text": "Publix", "category": "Groceries"},
    )
    assert missing.status_code == 400
    assert "account_id" in missing.json()["detail"]

    account_id = _seed_account(db, "Shop A")
    both = client.post(
        "/api/category-rules",
        headers=headers,
        json={
            "match_text": "Publix",
            "category": "Groceries",
            "account_id": account_id,
            "is_global": True,
        },
    )
    assert both.status_code == 400
    assert "global" in both.json()["detail"].lower()


def test_create_rule_rejects_unowned_account(client: TestClient, db: Engine) -> None:
    headers = _admin_headers(client)
    with db.begin() as conn:
        foreign_id = conn.execute(
            text(
                """
                INSERT INTO accounts (name, type, active)
                VALUES ('Not mine', 'checking', true)
                RETURNING id
                """
            )
        ).scalar_one()
    denied = client.post(
        "/api/category-rules",
        headers=headers,
        json={"match_text": "Publix", "category": "Groceries", "account_id": foreign_id},
    )
    assert denied.status_code == 403


def test_explain_uses_only_that_account_plus_globals(client: TestClient, db: Engine) -> None:
    headers = _admin_headers(client)
    account_a = _seed_account(db, "Shop A")
    account_b = _seed_account(db, "Shop B")
    client.post(
        "/api/category-rules",
        headers=headers,
        json={"match_text": "Publix", "category": "Shop Supplies", "account_id": account_a},
    )
    global_rule = client.post(
        "/api/category-rules",
        headers=headers,
        json={"match_text": "Publix", "category": "Groceries", "is_global": True},
    ).json()["rule"]

    explained = client.post(
        "/api/category-rules/explain",
        headers=headers,
        json={"payee": "Publix", "amount": "-12.00", "account_id": account_b},
    )
    assert explained.status_code == 200, explained.text
    assert explained.json()["category"] == "Groceries"
    assert explained.json()["rule_id"] == global_rule["id"]

    home = client.post(
        "/api/category-rules/explain",
        headers=headers,
        json={"payee": "Publix", "amount": "-12.00", "account_id": account_a},
    )
    assert home.json()["category"] == "Shop Supplies"


def test_list_and_explain_reject_unowned_account(client: TestClient, db: Engine) -> None:
    headers = _admin_headers(client)
    with db.begin() as conn:
        foreign_id = conn.execute(
            text("INSERT INTO accounts (name, type, active) VALUES ('Hidden', 'checking', true) RETURNING id")
        ).scalar_one()
    listed = client.get("/api/category-rules", headers=headers, params={"account_id": foreign_id})
    assert listed.status_code == 403
    explained = client.post(
        "/api/category-rules/explain",
        headers=headers,
        json={"payee": "Publix", "amount": "-1.00", "account_id": foreign_id},
    )
    assert explained.status_code == 403


def test_confirmed_suggestion_mints_a_rule_for_that_account_only(client: TestClient, db: Engine) -> None:
    headers = _admin_headers(client)
    account_a = _seed_account(db, "Shop A")
    account_b = _seed_account(db, "Shop B")
    created = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_a,
            "amount": "-8.50",
            "occurred_on": "2026-09-01",
            "payee": "Head West 2",
            "status": "cleared",
        },
    )
    assert created.status_code == 200, created.text
    entry_id = created.json()["entry"]["id"]
    confirmed = client.post(
        "/api/rag/confirm",
        headers=headers,
        json={"entry_id": entry_id, "category": "Nicotine", "mint_rule": True},
    )
    assert confirmed.status_code == 200, confirmed.text

    other = _post_row(client, headers, account_b, "Head West 2")
    assert other["splits"] == []
    rule = confirmed.json()["rule"]
    assert rule["account_id"] == account_a
    assert rule["is_global"] is False
    same = _post_row(client, headers, account_a, "Head West 2")
    assert same["splits"] == [{"category": "Nicotine", "amount": "20.00"}]


def test_mcp_create_category_rule_for_one_account_skips_the_other(client: TestClient, db: Engine) -> None:
    account_a = _seed_account(db, "Shop A", username="admin")
    account_b = _seed_account(db, "Shop B", username="admin")
    with db.begin() as conn:
        automation_id = conn.execute(text("SELECT id FROM users WHERE username = 'automation'")).scalar_one()
        conn.execute(
            text("INSERT INTO user_accounts (user_id, account_id) VALUES (:user_id, :account_id)"),
            {"user_id": automation_id, "account_id": account_a},
        )
        conn.execute(
            text("INSERT INTO user_accounts (user_id, account_id) VALUES (:user_id, :account_id)"),
            {"user_id": automation_id, "account_id": account_b},
        )
    auto = NmrHttpClient(
        http=client,
        token=client.post(
            "/api/agent/auth",
            json={"agent_secret": "test-agent-shared-secret-32chars"},
        ).json()["access_token"],
    )
    before_rules = _count(db, "category_rules")
    with pytest.raises(httpx.HTTPStatusError) as caught:
        create_category_rule(
            auto,
            {"match_text": "Publix", "category": "Groceries", "direction": "debit", "account_id": account_a},
        )
    assert "ACCESS_DENIED" in str(caught.value)
    assert caught.value.response.json() == OWNER_WRITE_REFUSAL
    assert _count(db, "category_rules") == before_rules
    headers = _admin_headers(client)
    mcp = NmrHttpClient(http=client, token=headers["Authorization"].removeprefix("Bearer "))
    created = create_category_rule(
        mcp,
        {"match_text": "Publix", "category": "Groceries", "direction": "debit", "account_id": account_a},
    )
    other = _post_row(client, headers, account_b, "Publix")
    assert other["splits"] == []
    assert created["rule"]["account_id"] == account_a
    assert created["rule"]["is_global"] is False
    listed = client.get("/api/category-rules", headers=headers, params={"account_id": account_b})
    assert listed.status_code == 200, listed.text
    assert all(row["id"] != created["rule"]["id"] for row in listed.json()["rules"])
    listed_a = client.get("/api/category-rules", headers=headers, params={"account_id": account_a})
    assert created["rule"]["id"] in {row["id"] for row in listed_a.json()["rules"]}


def _alembic_config() -> Config:
    backend = Path(__file__).resolve().parents[1]
    cfg = Config(str(backend / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend / "alembic"))
    return cfg


def test_category_rule_scope_migration_upgrades_and_downgrades(db: Engine) -> None:
    """Legacy household rules had no account. Upgrade marks them global so they keep matching."""
    with db.begin() as conn:
        conn.execute(text("DROP TABLE IF EXISTS alembic_version"))
        conn.execute(text("ALTER TABLE category_rules DROP CONSTRAINT IF EXISTS category_rules_scope_chk"))
        conn.execute(text("ALTER TABLE category_rules DROP CONSTRAINT IF EXISTS category_rules_account_id_fkey"))
        conn.execute(text("DROP INDEX IF EXISTS idx_category_rules_account_id"))
        conn.execute(text("ALTER TABLE category_rules DROP COLUMN IF EXISTS is_global"))
        conn.execute(text("ALTER TABLE category_rules DROP COLUMN IF EXISTS account_id"))
        user_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        category_id = conn.execute(
            text("INSERT INTO categories (name) VALUES ('Legacy Groceries') RETURNING id")
        ).scalar_one()
        rule_id = conn.execute(
            text(
                """
                INSERT INTO category_rules (user_id, match_text, match_type, category_id)
                VALUES (:user_id, 'Legacy Market', 'contains', :category_id)
                RETURNING id
                """
            ),
            {"user_id": user_id, "category_id": category_id},
        ).scalar_one()

    cfg = _alembic_config()
    try:
        command.upgrade(cfg, "head")
        with db.connect() as conn:
            row = conn.execute(
                text("SELECT match_text, account_id, is_global FROM category_rules WHERE id = :id"),
                {"id": rule_id},
            ).mappings().one()
            constraint = conn.execute(
                text(
                    """
                    SELECT 1 FROM pg_constraint
                    WHERE conname = 'category_rules_scope_chk'
                    """
                )
            ).scalar()
        assert row["match_text"] == "Legacy Market"
        assert row["account_id"] is None
        assert row["is_global"] is True
        assert constraint == 1

        command.downgrade(cfg, "base")
        with db.connect() as conn:
            survived = conn.execute(
                text("SELECT match_text FROM category_rules WHERE id = :id"),
                {"id": rule_id},
            ).scalar_one()
            columns = {
                column
                for (column,) in conn.execute(
                    text(
                        """
                        SELECT column_name FROM information_schema.columns
                        WHERE table_schema = 'public' AND table_name = 'category_rules'
                        """
                    )
                )
            }
        assert survived == "Legacy Market"
        assert "account_id" not in columns
        assert "is_global" not in columns
    finally:
        command.upgrade(cfg, "head")
