"""NMR-451: per-user agent credentials respect user_accounts. Account C stays hidden."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.auth.owner_write import OWNER_WRITE_REFUSAL
from app.domain.balance import business_today
from client import NmrHttpClient
from tests.projection_apply import confirmed_apply
from catalog import REGISTERED_TOOLS
import privacy_gate
import server
from tools import (
    add_transactions,
    answer_cpa_followup,
    apply_projection,
    apply_rules,
    forecast_what_if,
    forward_runway,
    assign_envelope,
    budget_guard_rebalance,
    categorize_rows,
    clear_posted,
    close_month,
    create_category_rule,
    create_client_account,
    delete_transaction,
    dismiss_duplicate_pair,
    explain_category,
    export_month_package,
    get_auth_status,
    get_ready_to_assign,
    get_reconciliation,
    get_server_capabilities,
    get_snapshot,
    get_transaction,
    import_bank_feed,
    list_categories,
    list_category_rules,
    list_envelope_history,
    list_envelopes,
    list_scheduled,
    list_transactions,
    privacy_status,
    read_balances,
    read_month_summary,
    read_transactions,
    reconcile_statement,
    merge_categories,
    morning_snapshot,
    record_statement,
    remove_import_batch,
    send_package_to_accountant,
    match_scheduled_occurrence,
    skip_scheduled_occurrence,
    unmatch_scheduled_occurrence,
    unskip_scheduled_occurrence,
    stop_scheduled,
    suggest_category,
    suggest_month_plan,
    update_transaction,
    upsert_scheduled,
    apply_owner_answers,
    ask_owner,
    voice_query,
)

HIDDEN_NAME = "Restricted Books"
VISIBLE_CATEGORY = "Visible Groceries"
HIDDEN_CATEGORY = "Hidden Only"
PASSWORD = "EditorPassword123!"


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _insert_account(conn, name: str, account_type: str = "checking") -> int:
    return conn.execute(
        text(
            """
            INSERT INTO accounts (name, type, active)
            VALUES (:name, :type, true)
            RETURNING id
            """
        ),
        {"name": name, "type": account_type},
    ).scalar_one()


def _grant(conn, username: str, account_id: int) -> None:
    conn.execute(
        text(
            """
            INSERT INTO user_accounts (user_id, account_id)
            SELECT id, :account_id FROM users WHERE username = :username
            ON CONFLICT DO NOTHING
            """
        ),
        {"username": username, "account_id": account_id},
    )


def _seed_three_accounts(engine: Engine) -> dict[str, int]:
    with engine.begin() as conn:
        checking = _insert_account(conn, "Scope Checking", "checking")
        savings = _insert_account(conn, "Scope Savings", "savings")
        hidden = _insert_account(conn, HIDDEN_NAME, "checking")
        for account_id in (checking, savings, hidden):
            _grant(conn, "admin", account_id)
            _grant(conn, "automation", account_id)
            conn.execute(
                text(
                    """
                    INSERT INTO statements (account_id, period_end, ending_balance)
                    VALUES (:account_id, '2026-08-01', 100.00)
                    """
                ),
                {"account_id": account_id},
            )
        visible_id = conn.execute(
            text("INSERT INTO categories (name) VALUES (:name) RETURNING id"),
            {"name": VISIBLE_CATEGORY},
        ).scalar_one()
        hidden_cat = conn.execute(
            text("INSERT INTO categories (name) VALUES (:name) RETURNING id"),
            {"name": HIDDEN_CATEGORY},
        ).scalar_one()
        owned_entry = conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source
                )
                VALUES (:account_id, -10.00, '2026-08-02', 'Transfer out', 'cleared', 'manual')
                RETURNING id
                """
            ),
            {"account_id": checking},
        ).scalar_one()
        hidden_entry = conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source
                )
                VALUES (:account_id, 10.00, '2026-08-02', 'From Restricted Books', 'cleared', 'manual')
                RETURNING id
                """
            ),
            {"account_id": hidden},
        ).scalar_one()
        conn.execute(
            text("UPDATE ledger_entries SET linked_entry_id = :other WHERE id = :entry_id"),
            {"other": hidden_entry, "entry_id": owned_entry},
        )
        conn.execute(
            text("UPDATE ledger_entries SET linked_entry_id = :other WHERE id = :entry_id"),
            {"other": owned_entry, "entry_id": hidden_entry},
        )
        conn.execute(
            text(
                """
                INSERT INTO ledger_splits (entry_id, category_id, amount)
                VALUES (:entry_id, :category_id, 10.00)
                """
            ),
            {"entry_id": owned_entry, "category_id": visible_id},
        )
        conn.execute(
            text(
                """
                INSERT INTO ledger_splits (entry_id, category_id, amount)
                VALUES (:entry_id, :category_id, 10.00)
                """
            ),
            {"entry_id": hidden_entry, "category_id": hidden_cat},
        )
        owned_scheduled = conn.execute(
            text(
                """
                INSERT INTO scheduled (
                    account_id, payee, amount, cadence, day_of_month, next_date,
                    active, transfer_account_id
                )
                VALUES (
                    :account_id, 'Rent transfer', -25.00, 'monthly', 3, '2026-09-03',
                    true, :transfer_account_id
                )
                RETURNING id
                """
            ),
            {"account_id": checking, "transfer_account_id": hidden},
        ).scalar_one()
        hidden_scheduled = conn.execute(
            text(
                """
                INSERT INTO scheduled (
                    account_id, payee, amount, cadence, day_of_month, next_date, active
                )
                VALUES (
                    :account_id, 'Hidden rent', -40.00, 'monthly', 4, '2026-09-04', true
                )
                RETURNING id
                """
            ),
            {"account_id": hidden},
        ).scalar_one()
        hidden_debt = conn.execute(
            text(
                """
                INSERT INTO debts (
                    name, type, current_balance, original_balance, minimum_payment, due_day,
                    funding_account_id, status
                )
                VALUES ('Hidden Loan', 'loan', 50.00, 50.00, 5.00, 1, :account_id, 'active')
                RETURNING id
                """
            ),
            {"account_id": hidden},
        ).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO user_debts (user_id, debt_id)
                SELECT id, :debt_id FROM users WHERE username = 'admin'
                """
            ),
            {"debt_id": hidden_debt},
        )
    return {
        "checking": checking,
        "savings": savings,
        "hidden": hidden,
        "owned_entry": owned_entry,
        "hidden_entry": hidden_entry,
        "owned_scheduled": owned_scheduled,
        "hidden_scheduled": hidden_scheduled,
        "hidden_debt": hidden_debt,
        "hidden_category": hidden_cat,
    }


def _create_editor(client: TestClient, account_ids: list[int], username: str = "louis") -> int:
    created = client.post(
        "/api/admin/users",
        headers=_admin_headers(client),
        json={
            "username": username,
            "email": f"{username}@example.com",
            "password": PASSWORD,
            "role": "editor",
            "account_ids": account_ids,
        },
    )
    assert created.status_code == 200, created.text
    return created.json()["id"]


def _issue_credential(client: TestClient, user_id: int) -> str:
    issued = client.post(
        f"/api/admin/users/{user_id}/agent-credential",
        headers=_admin_headers(client),
    )
    assert issued.status_code == 200, issued.text
    secret = issued.json()["agent_secret"]
    assert secret
    assert "agent_secret" not in client.get(
        f"/api/admin/users/{user_id}",
        headers=_admin_headers(client),
    ).json()
    return secret


def _auth_headers(client: TestClient, secret: str) -> dict[str, str]:
    response = client.post("/api/agent/auth", json={"agent_secret": secret})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


_ACCOUNT_ID_KEYS = {"account_id", "transfer_account_id", "funding_account_id"}


def _body_hides(body: Any, hidden_id: int, hidden_name: str = HIDDEN_NAME) -> None:
    encoded = json.dumps(body)
    assert hidden_name not in encoded

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                if key in _ACCOUNT_ID_KEYS:
                    assert item != hidden_id
                if key == "accounts" and isinstance(item, list):
                    assert all(row.get("id") != hidden_id for row in item if isinstance(row, dict))
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    walk(body)


def _denied_or_hidden(response: httpx.Response, hidden_id: int) -> None:
    if response.status_code in {403, 404}:
        return
    assert response.status_code == 200, response.text
    _body_hides(response.json(), hidden_id)


_READ_POSTS = frozenset(
    {
        "/api/export",
        "/api/export/month-package",
        "/api/rag/suggest",
        "/api/rag/suggest-month",
        "/api/category-rules/explain",
        "/api/projection/what-if",
    }
)
_COUNT_TABLES = (
    "ledger_entries",
    "accounts",
    "statements",
    "scheduled",
    "debts",
    "budget_envelopes",
    "category_rules",
)


def _is_owner_gated_write(method: str, path: str) -> bool:
    if method in {"PUT", "PATCH", "DELETE"}:
        return True
    return method == "POST" and path not in _READ_POSTS


def _table_counts(db: Engine) -> dict[str, int]:
    with db.connect() as conn:
        return {
            table: int(conn.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar_one())
            for table in _COUNT_TABLES
        }


def _hidden_ledger_rows(db: Engine, hidden_id: int) -> list[tuple[Any, ...]]:
    with db.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT id, amount, payee, status, linked_entry_id
                FROM ledger_entries
                WHERE account_id = :account_id
                ORDER BY id
                """
            ),
            {"account_id": hidden_id},
        ).all()
    return [tuple(row) for row in rows]


def _insert_fulfillable_cross_account_plan(db: Engine, ids: dict[str, int]) -> int:
    """Planned transfer on the granted account, counterpart on the hidden account.

    A same-day cleared row fulfills the granted side. Applying projection must
    not delete or rewrite that hidden counterpart.
    """
    today = business_today().isoformat()
    with db.begin() as conn:
        hidden_planned = conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source
                )
                VALUES (:account_id, 25.00, :occurred_on, 'Rent transfer in', 'planned', 'manual')
                RETURNING id
                """
            ),
            {"account_id": ids["hidden"], "occurred_on": today},
        ).scalar_one()
        owned_planned = conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source, scheduled_id
                )
                VALUES (
                    :account_id, -25.00, :occurred_on, 'Rent transfer', 'planned', 'manual',
                    :scheduled_id
                )
                RETURNING id
                """
            ),
            {
                "account_id": ids["checking"],
                "occurred_on": today,
                "scheduled_id": ids["owned_scheduled"],
            },
        ).scalar_one()
        conn.execute(
            text("UPDATE ledger_entries SET linked_entry_id = :other WHERE id = :entry_id"),
            {"other": hidden_planned, "entry_id": owned_planned},
        )
        conn.execute(
            text("UPDATE ledger_entries SET linked_entry_id = :other WHERE id = :entry_id"),
            {"other": owned_planned, "entry_id": hidden_planned},
        )
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source
                )
                VALUES (:account_id, -25.00, :occurred_on, 'Rent transfer', 'cleared', 'manual')
                """
            ),
            {"account_id": ids["checking"], "occurred_on": today},
        )
    return int(hidden_planned)


def _body_hides_foreign_ids(body: Any, hidden_id: int, hidden_entry_ids: set[int]) -> None:
    encoded = json.dumps(body)
    assert HIDDEN_NAME not in encoded

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                if key in _ACCOUNT_ID_KEYS and item == hidden_id:
                    raise AssertionError(f"{key} leaked the hidden account")
                if key == "linked_entry_id" and item in hidden_entry_ids:
                    raise AssertionError("linked_entry_id leaked a hidden entry")
                if key == "accounts" and isinstance(item, list):
                    assert all(row.get("id") != hidden_id for row in item if isinstance(row, dict))
                if (
                    key == "id"
                    and item in hidden_entry_ids
                    and "payee" in value
                    and "account_id" in value
                ):
                    raise AssertionError("response included a hidden ledger row")
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    walk(body)


def _assert_transaction_and_projection_hide_third_account(
    client: TestClient,
    db: Engine,
    ids: dict[str, int],
    headers: dict[str, str],
    mcp: NmrHttpClient,
) -> None:
    hidden = ids["hidden"]
    hidden_planned = _insert_fulfillable_cross_account_plan(db, ids)
    before = _hidden_ledger_rows(db, hidden)
    hidden_entry_ids = {row[0] for row in before}
    assert ids["hidden_entry"] in hidden_entry_ids
    assert hidden_planned in hidden_entry_ids

    hidden_get = client.get(f"/api/mcp/ledger/{ids['hidden_entry']}", headers=headers)
    assert hidden_get.status_code in {403, 404}
    _body_hides_foreign_ids(hidden_get.json(), hidden, hidden_entry_ids)

    owned_get = client.get(f"/api/mcp/ledger/{ids['owned_entry']}", headers=headers)
    assert owned_get.status_code == 200, owned_get.text
    assert owned_get.json()["linked"] == {"redacted": True}
    assert owned_get.json()["linked_entry_id"] is None
    _body_hides_foreign_ids(owned_get.json(), hidden, hidden_entry_ids)

    for dry_run in (True, False):
        denied = client.post(
            "/api/projection/apply",
            headers=headers,
            json={"account_id": hidden, "dry_run": dry_run},
        )
        assert denied.status_code == 403, denied.text
        assert denied.json() == OWNER_WRITE_REFUSAL
        _body_hides_foreign_ids(denied.json(), hidden, hidden_entry_ids)
    assert _hidden_ledger_rows(db, hidden) == before

    hidden_tx = get_transaction(mcp, ids["hidden_entry"])
    assert hidden_tx.get("code") == "ACCESS_DENIED"
    assert hidden_tx.get("detail") == "Access denied"
    assert "id" not in hidden_tx
    _body_hides_foreign_ids(hidden_tx, hidden, hidden_entry_ids)

    owned_tx = get_transaction(mcp, ids["owned_entry"])
    assert owned_tx["id"] == ids["owned_entry"]
    assert owned_tx["account_id"] == ids["checking"]
    assert owned_tx["linked"] == {"redacted": True}
    assert owned_tx["linked_entry_id"] is None
    _body_hides_foreign_ids(owned_tx, hidden, hidden_entry_ids)

    try:
        apply_projection(mcp, {"account_id": hidden, "dry_run": False})
    except httpx.HTTPStatusError as exc:
        assert exc.response.status_code == 403
        assert exc.response.json() == OWNER_WRITE_REFUSAL
        assert "ACCESS_DENIED" in str(exc)
        _body_hides_foreign_ids(exc.response.json(), hidden, hidden_entry_ids)
    else:
        raise AssertionError("apply_projection must deny the hidden account")
    assert _hidden_ledger_rows(db, hidden) == before

    for dry_run in (True, False):
        try:
            apply_projection(mcp, {"account_id": ids["checking"], "dry_run": dry_run})
        except httpx.HTTPStatusError as exc:
            assert exc.response.json() == OWNER_WRITE_REFUSAL
            assert "ACCESS_DENIED" in str(exc)
        else:
            raise AssertionError("an editor agent must not apply projection")
        refused = client.post(
            "/api/projection/apply",
            headers=headers,
            json={"account_id": ids["checking"], "dry_run": dry_run},
        )
        assert refused.status_code == 403, refused.text
        assert refused.json() == OWNER_WRITE_REFUSAL
    assert _hidden_ledger_rows(db, hidden) == before

    created_owner = client.post(
        "/api/admin/users",
        headers=_admin_headers(client),
        json={
            "username": "scope_owner",
            "email": "scope_owner@example.com",
            "password": PASSWORD,
            "role": "owner",
            "account_ids": [ids["checking"], ids["savings"]],
        },
    )
    assert created_owner.status_code == 200, created_owner.text
    owner_token = client.post(
        "/api/auth/login",
        json={"username": "scope_owner", "password": PASSWORD},
    ).json()["access_token"]
    owner_headers = {"Authorization": f"Bearer {owner_token}"}
    owner_mcp = NmrHttpClient(http=client, token=owner_token)

    preview = apply_projection(owner_mcp, {"account_id": ids["checking"], "dry_run": True})
    assert preview["account_id"] == ids["checking"]
    assert preview["dry_run"] is True
    _body_hides_foreign_ids(preview, hidden, hidden_entry_ids)
    assert _hidden_ledger_rows(db, hidden) == before

    applied = apply_projection(
        owner_mcp,
        {
            "account_id": ids["checking"],
            "dry_run": False,
            "preview_token": preview["preview_token"],
        },
    )
    assert applied["account_id"] == ids["checking"]
    assert applied["dry_run"] is False
    _body_hides_foreign_ids(applied, hidden, hidden_entry_ids)
    assert _hidden_ledger_rows(db, hidden) == before

    http_applied = confirmed_apply(
        client,
        owner_headers,
        {"account_id": ids["checking"]},
    )
    assert http_applied.status_code == 200, http_applied.text
    assert http_applied.json()["account_id"] == ids["checking"]
    _body_hides_foreign_ids(http_applied.json(), hidden, hidden_entry_ids)
    assert _hidden_ledger_rows(db, hidden) == before


def test_shared_secret_still_authenticates_automation(client: TestClient) -> None:
    response = client.post("/api/agent/auth", json={"agent_secret": "test-agent-shared-secret-32chars"})
    assert response.status_code == 200
    me = client.get(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {response.json()['access_token']}"},
    )
    assert me.json()["username"] == "automation"


def test_per_user_credential_authenticates_that_user_only(client: TestClient, db: Engine) -> None:
    ids = _seed_three_accounts(db)
    user_id = _create_editor(client, [ids["checking"], ids["savings"]])
    secret = _issue_credential(client, user_id)
    headers = _auth_headers(client, secret)
    me = client.get("/api/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["username"] == "louis"
    assert me.json()["role"] == "editor"

    accounts = client.get("/api/mcp/accounts", headers=headers)
    assert accounts.status_code == 200
    seen = {row["id"] for row in accounts.json()["accounts"]}
    assert seen == {ids["checking"], ids["savings"]}

    automation = client.post(
        "/api/agent/auth",
        json={"agent_secret": "test-agent-shared-secret-32chars"},
    ).json()["access_token"]
    auto_accounts = client.get("/api/mcp/accounts", headers={"Authorization": f"Bearer {automation}"})
    assert ids["hidden"] in {row["id"] for row in auto_accounts.json()["accounts"]}


def test_relogin_keeps_the_credential_id_until_rotation(client: TestClient, db: Engine) -> None:
    """The signed cid is the credential row id. A new secret gets a new id."""
    import jwt

    from app.auth.jwt import CREDENTIAL_CLAIM
    from app.config import get_settings

    ids = _seed_three_accounts(db)
    user_id = _create_editor(client, [ids["checking"]])
    secret = _issue_credential(client, user_id)
    first = client.post("/api/agent/auth", json={"agent_secret": secret})
    second = client.post("/api/agent/auth", json={"agent_secret": secret})
    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json()["credential_id"] == second.json()["credential_id"]
    settings = get_settings()
    claims = jwt.decode(first.json()["access_token"], settings.secret_key, algorithms=[settings.algorithm])
    assert claims[CREDENTIAL_CLAIM] == first.json()["credential_id"]
    assert claims[CREDENTIAL_CLAIM] != claims["sub"]
    rotated = _issue_credential(client, user_id)
    third = client.post("/api/agent/auth", json={"agent_secret": rotated})
    assert third.status_code == 200
    assert third.json()["credential_id"] != first.json()["credential_id"]


def test_credential_rotate_and_revoke(client: TestClient, db: Engine) -> None:
    ids = _seed_three_accounts(db)
    user_id = _create_editor(client, [ids["checking"]])
    first = _issue_credential(client, user_id)
    assert client.post("/api/agent/auth", json={"agent_secret": first}).status_code == 200
    second = _issue_credential(client, user_id)
    assert first != second
    assert client.post("/api/agent/auth", json={"agent_secret": first}).status_code == 401
    assert client.post("/api/agent/auth", json={"agent_secret": second}).status_code == 200
    revoked = client.delete(
        f"/api/admin/users/{user_id}/agent-credential",
        headers=_admin_headers(client),
    )
    assert revoked.status_code == 200
    assert client.post("/api/agent/auth", json={"agent_secret": second}).status_code == 401


def test_credential_cannot_map_to_automation_user(client: TestClient, db: Engine) -> None:
    with db.connect() as conn:
        auto_id = conn.execute(text("SELECT id FROM users WHERE is_automation = true")).scalar_one()
    issued = client.post(
        f"/api/admin/users/{auto_id}/agent-credential",
        headers=_admin_headers(client),
    )
    assert issued.status_code == 404
    planted = "automation-must-not-use-this"
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO user_agent_credentials (user_id, secret_hash)
                SELECT id, :secret_hash FROM users WHERE is_automation = true
                """
            ),
            {"secret_hash": hashlib.sha256(planted.encode()).hexdigest()},
        )
    rejected = client.post("/api/agent/auth", json={"agent_secret": planted})
    assert rejected.status_code == 401


def test_grant_created_account_skips_users_with_agent_credentials(
    client: TestClient, db: Engine
) -> None:
    ids = _seed_three_accounts(db)
    peer_id = _create_editor(client, [ids["checking"]], username="peer")
    louis_id = _create_editor(client, [ids["checking"], ids["savings"]], username="louis")
    _issue_credential(client, louis_id)
    created = client.post(
        "/api/accounts",
        headers=_admin_headers(client),
        json={"name": "New Household", "type": "cash"},
    )
    assert created.status_code == 200, created.text
    new_id = created.json()["id"]
    with db.connect() as conn:
        def granted(user_id: int) -> bool:
            return (
                conn.execute(
                    text(
                        """
                        SELECT 1 FROM user_accounts
                        WHERE user_id = :user_id AND account_id = :account_id
                        """
                    ),
                    {"user_id": user_id, "account_id": new_id},
                ).scalar()
                == 1
            )

        assert granted(peer_id)
        assert not granted(louis_id)
        auto_id = conn.execute(text("SELECT id FROM users WHERE is_automation = true")).scalar_one()
        assert granted(auto_id)


def test_scoped_user_http_paths_hide_third_account(client: TestClient, db: Engine) -> None:
    ids = _seed_three_accounts(db)
    hidden = ids["hidden"]
    user_id = _create_editor(client, [ids["checking"], ids["savings"]])
    headers = _auth_headers(client, _issue_credential(client, user_id))

    calls: list[tuple[str, str, dict[str, Any] | None, dict[str, Any] | None]] = [
        ("GET", f"/api/mcp/accounts/{hidden}", None, None),
        ("GET", f"/api/mcp/accounts/{hidden}/balance", None, None),
        ("GET", "/api/mcp/accounts", None, None),
        ("POST", "/api/ledger", {"account_id": hidden, "amount": "-1.00", "occurred_on": "2026-08-03"}, None),
        (
            "POST",
            "/api/ledger/batch",
            {
                "account_id": hidden,
                "import_key": "batch-hidden",
                "entries": [{"client_id": "c1", "amount": "-1.00", "occurred_on": "2026-08-03"}],
            },
            None,
        ),
        ("GET", f"/api/mcp/accounts/{hidden}/transactions", None, None),
        ("GET", f"/api/mcp/accounts/{hidden}/month-summary", None, {"month": "2026-08"}),
        ("GET", f"/api/mcp/accounts/{ids['checking']}/transactions", None, None),
        ("GET", f"/api/mcp/accounts/{ids['checking']}/month-summary", None, {"month": "2026-08"}),
        ("GET", "/api/mcp/ledger", None, {"account_id": hidden}),
        ("GET", "/api/mcp/ledger", None, {"account_id": ids["checking"]}),
        ("PATCH", f"/api/ledger/{ids['hidden_entry']}", {"payee": "nope"}, None),
        ("DELETE", f"/api/ledger/{ids['hidden_entry']}", None, None),
        ("POST", "/api/ledger/dismiss-pair", {"id_a": ids["hidden_entry"], "id_b": ids["owned_entry"]}, None),
        (
            "POST",
            "/api/ledger/import-batch/remove",
            {"account_id": hidden, "import_key": "batch-hidden"},
            None,
        ),
        (
            "POST",
            "/api/scheduled",
            {"account_id": hidden, "payee": "Nope", "amount": "-1.00", "next_date": "2026-09-05"},
            None,
        ),
        ("GET", "/api/scheduled", None, {"account_id": hidden}),
        ("GET", "/api/scheduled", None, None),
        ("PATCH", f"/api/scheduled/{ids['hidden_scheduled']}", {"payee": "nope"}, None),
        ("DELETE", f"/api/scheduled/{ids['hidden_scheduled']}/future", None, None),
        ("DELETE", f"/api/scheduled/{ids['hidden_scheduled']}", None, None),
        ("GET", "/api/envelopes", None, {"account_id": hidden, "month": "2026-08"}),
        ("GET", "/api/envelopes/history", None, {"account_id": hidden, "month": "2026-08"}),
        (
            "PUT",
            "/api/envelopes",
            {"account_id": hidden, "month": "2026-08", "category": VISIBLE_CATEGORY, "assigned": "1.00"},
            None,
        ),
        ("POST", "/api/budget-months/open", {"account_id": hidden, "month": "2026-08"}, None),
        ("POST", "/api/budget-months/close", {"account_id": hidden, "month": "2026-08"}, None),
        ("GET", "/api/projection", None, {"account_id": hidden}),
        (
            "POST",
            "/api/statements",
            {"account_id": hidden, "period_end": "2026-08-31", "ending_balance": "1.00"},
            None,
        ),
        ("GET", "/api/reconciliation", None, {"account_id": hidden, "period_end": "2026-08-01"}),
        ("GET", "/api/snapshot", None, {"account_id": hidden}),
        ("GET", "/api/snapshot", None, None),
        ("POST", "/api/export", {"account_ids": [hidden]}, None),
        ("POST", "/api/export/month-package", {"account_id": hidden, "month": "2026-08"}, None),
        ("POST", "/api/export/month-package/send", {"account_id": hidden, "month": "2026-08"}, None),
        (
            "GET",
            f"/api/mcp/accounts/{hidden}/cpa-followup",
            None,
            {"question_type": "refunds_net", "period": "2026-08"},
        ),
        (
            "PUT",
            f"/api/accounts/{hidden}/accountant-contact",
            {"name": "FAKE CPA", "email": "fake-cpa@example.com"},
            None,
        ),
        ("GET", f"/api/mcp/accounts/{hidden}/accountant-contact", None, None),
        ("POST", "/api/rag/suggest-month", {"account_id": hidden, "month": "2026-08"}, None),
        ("POST", "/api/rag/suggest", {"payee": "Mystery Shop", "amount": "-10.00"}, None),
        ("POST", "/api/rag/confirm", {"entry_id": ids["hidden_entry"], "category": HIDDEN_CATEGORY}, None),
        ("GET", "/api/debts", None, None),
        ("GET", f"/api/debts/{ids['hidden_debt']}", None, None),
        ("PATCH", f"/api/debts/{ids['hidden_debt']}", {"name": "Renamed"}, None),
        (
            "POST",
            f"/api/debts/{ids['hidden_debt']}/payments",
            {"amount": "1.00", "account_id": hidden, "occurred_on": "2026-08-03"},
            None,
        ),
        ("POST", "/api/category-rules/explain", {"payee": "Mystery Shop", "amount": "-10.00"}, None),
        ("GET", "/api/ops/build", None, None),
        (
            "POST",
            "/api/debts",
            {
                "name": "Sneak",
                "type": "loan",
                "current_balance": "1.00",
                "minimum_payment": "1.00",
                "due_day": 1,
                "funding_account_id": hidden,
            },
            None,
        ),
        ("GET", "/api/categories", None, None),
        ("GET", f"/api/mcp/ledger/{ids['hidden_entry']}", None, None),
        ("GET", f"/api/mcp/ledger/{ids['owned_entry']}", None, None),
        ("POST", "/api/projection/apply", {"account_id": hidden, "dry_run": True}, None),
        ("POST", "/api/projection/apply", {"account_id": hidden, "dry_run": False}, None),
        (
            "POST",
            "/api/accounts/bank-feed",
            {
                "account_id": hidden,
                "format": "csv",
                "content": "date,payee,amount\n2026-09-02,Nope,-1.00\n",
            },
            None,
        ),
        (
            "POST",
            "/api/accounts/client",
            {
                "name": "Louis Onboarding",
                "type": "checking",
                "opening_balance": "0.00",
                "opening_date": "2026-08-01",
            },
            None,
        ),
        (
            "POST",
            "/api/projection/what-if",
            {
                "account_id": hidden,
                "horizon_date": "2026-12-31",
                "items": [{"amount": "-1.00", "start": "2026-12-01", "cadence": "once"}],
            },
            None,
        ),
        ("POST", "/api/categories/merge", {"source": HIDDEN_CATEGORY, "target": VISIBLE_CATEGORY}, None),
        ("GET", "/api/category-rules", None, None),
        ("GET", "/api/ops/backup", None, None),
        ("GET", "/api/connection", None, None),
    ]
    before_counts = _table_counts(db)
    for method, path, payload, params in calls:
        response = client.request(method, path, headers=headers, json=payload, params=params)
        if _is_owner_gated_write(method, path):
            assert response.status_code == 403, response.text
            assert response.json() == OWNER_WRITE_REFUSAL
            assert _table_counts(db) == before_counts
        else:
            _denied_or_hidden(response, hidden)
    assert _table_counts(db) == before_counts

    ledger = client.get("/api/mcp/ledger", headers=headers, params={"account_id": ids["checking"]})
    assert ledger.status_code == 200, ledger.text
    owned = next(row for row in ledger.json()["entries"] if row["id"] == ids["owned_entry"])
    assert owned["linked"] == {"redacted": True}
    assert owned["linked_entry_id"] is None

    scheduled = client.get("/api/scheduled", headers=headers)
    assert scheduled.status_code == 200, scheduled.text
    template = next(row for row in scheduled.json()["scheduled"] if row["id"] == ids["owned_scheduled"])
    assert template["transfer_account_id"] is None
    assert HIDDEN_NAME not in json.dumps(scheduled.json())

    categories = client.get("/api/categories", headers=headers)
    names = {row["name"] for row in categories.json()["categories"]}
    assert VISIBLE_CATEGORY in names
    assert HIDDEN_CATEGORY not in names

    merged = client.post(
        "/api/categories/merge",
        headers=headers,
        json={"source": HIDDEN_CATEGORY, "target": VISIBLE_CATEGORY},
    )
    assert merged.status_code == 403
    assert merged.json() == OWNER_WRITE_REFUSAL
    assert _table_counts(db) == before_counts
    with db.connect() as conn:
        still = conn.execute(
            text(
                """
                SELECT 1 FROM ledger_splits
                WHERE entry_id = :entry_id AND category_id = :category_id
                """
            ),
            {"entry_id": ids["hidden_entry"], "category_id": ids["hidden_category"]},
        ).scalar()
    assert still == 1

    admin = _admin_headers(client)
    admin_ledger = client.get(
        "/api/ledger",
        headers=admin,
        params={"account_id": ids["checking"]},
    )
    admin_owned = next(row for row in admin_ledger.json()["entries"] if row["id"] == ids["owned_entry"])
    assert admin_owned["linked"]["account_id"] == hidden
    assert admin_owned["linked"]["account_name"] == HIDDEN_NAME

    token = headers["Authorization"].removeprefix("Bearer ")
    _assert_transaction_and_projection_hide_third_account(
        client,
        db,
        ids,
        headers,
        NmrHttpClient(http=client, token=token),
    )


def _scoped_feedback(mcp: NmrHttpClient) -> dict[str, Any]:
    """send_feedback signs in itself. Point that check at this test client."""
    original = server._agent_client
    previous = os.environ.get("NMR_MCP_FEEDBACK_LOG")
    handle = tempfile.NamedTemporaryFile(prefix="mcp-feedback-", suffix=".jsonl", delete=False)
    handle.close()
    os.environ["NMR_MCP_FEEDBACK_LOG"] = handle.name
    server._agent_client = lambda: mcp
    try:
        result = server._call_tool(
            "send_feedback",
            {
                "kind": "confusing",
                "tool": "list_transactions",
                "note": "The date filter is hard to find.",
            },
        )
    finally:
        server._agent_client = original
        privacy_gate.bind_client(None)
        if previous is None:
            os.environ.pop("NMR_MCP_FEEDBACK_LOG", None)
        else:
            os.environ["NMR_MCP_FEEDBACK_LOG"] = previous
        os.unlink(handle.name)
    block = result[0] if isinstance(result, list) else result[0][0]
    return json.loads(block.text)


def test_scoped_user_mcp_tools_hide_third_account(client: TestClient, db: Engine) -> None:
    ids = _seed_three_accounts(db)
    hidden = ids["hidden"]
    user_id = _create_editor(client, [ids["checking"], ids["savings"]])
    secret = _issue_credential(client, user_id)
    token = client.post("/api/agent/auth", json={"agent_secret": secret}).json()["access_token"]
    mcp = NmrHttpClient(http=client, token=token)
    before_counts = _table_counts(db)

    def guarded(fn, *, write: bool = False) -> Any:
        try:
            result = fn()
        except httpx.HTTPStatusError as exc:
            if write:
                assert exc.response.status_code == 403
                assert exc.response.json() == OWNER_WRITE_REFUSAL
                assert "ACCESS_DENIED" in str(exc) or "ACCESS_DENIED" in exc.response.text
                assert _table_counts(db) == before_counts
            else:
                assert exc.response.status_code in {403, 404}
            return {"denied": exc.response.status_code}
        if write:
            assert isinstance(result, dict)
            assert result.get("status") == 403
            assert result.get("code") == "ACCESS_DENIED"
            assert _table_counts(db) == before_counts
        return result

    results = {
        "get_server_capabilities": get_server_capabilities(),
        "get_auth_status": get_auth_status(mcp),
        "get_snapshot": guarded(lambda: get_snapshot(mcp)),
        "add_transactions": guarded(
            lambda: add_transactions(
                mcp,
                {
                    "account_id": hidden,
                    "import_key": "mcp-hidden",
                    "entries": [{"client_id": "m1", "amount": "-1.00", "occurred_on": "2026-08-04"}],
                },
            ),
            write=True,
        ),
        "get_transaction": get_transaction(mcp, ids["hidden_entry"]),
        "list_transactions": list_transactions(mcp, {"account_id": hidden}),
        "read_transactions": read_transactions(mcp, {"account_id": hidden}),
        "read_month_summary": read_month_summary(mcp, {"account_id": hidden, "month": "2026-08"}),
        "read_balances": read_balances(mcp, {"account_id": hidden, "as_of": "2026-08-15"}),
        "update_transaction": guarded(
            lambda: update_transaction(mcp, {"id": ids["hidden_entry"], "payee": "nope"}),
            write=True,
        ),
        "delete_transaction": guarded(
            lambda: delete_transaction(mcp, {"id": ids["hidden_entry"], "confirm": True}),
            write=True,
        ),
        "remove_import_batch": guarded(
            lambda: remove_import_batch(mcp, {"account_id": hidden, "import_key": "mcp-hidden"}),
            write=True,
        ),
        "dismiss_duplicate_pair": guarded(
            lambda: dismiss_duplicate_pair(
                mcp, {"id_a": ids["hidden_entry"], "id_b": ids["owned_entry"]}
            ),
            write=True,
        ),
        "assign_envelope": guarded(
            lambda: assign_envelope(
                mcp,
                {
                    "account_id": hidden,
                    "month": "2026-08",
                    "category": VISIBLE_CATEGORY,
                    "assigned": "1.00",
                },
            ),
            write=True,
        ),
        "list_envelopes": guarded(lambda: list_envelopes(mcp, {"account_id": hidden, "month": "2026-08"})),
        "list_envelope_history": guarded(
            lambda: list_envelope_history(mcp, {"account_id": hidden, "month": "2026-08"})
        ),
        "get_ready_to_assign": guarded(
            lambda: get_ready_to_assign(mcp, {"account_id": hidden, "month": "2026-08"})
        ),
        "close_month": guarded(
            lambda: close_month(mcp, {"account_id": hidden, "month": "2026-08"}),
            write=True,
        ),
        "upsert_scheduled": guarded(
            lambda: upsert_scheduled(
                mcp,
                {"account_id": hidden, "payee": "Nope", "amount": "-1.00", "next_date": "2026-09-06"},
            ),
            write=True,
        ),
        "list_scheduled": guarded(lambda: list_scheduled(mcp, {"account_id": hidden})),
        "list_scheduled_owned": guarded(lambda: list_scheduled(mcp, {})),
        "stop_scheduled": guarded(
            lambda: stop_scheduled(mcp, {"id": ids["hidden_scheduled"], "confirm": True}),
            write=True,
        ),
        "match_scheduled_occurrence": guarded(
            lambda: match_scheduled_occurrence(
                mcp,
                {
                    "occurrence_id": ids["hidden_entry"],
                    "bank_entry_id": ids["owned_entry"],
                    "confirm": True,
                },
            ),
            write=True,
        ),
        "skip_scheduled_occurrence": guarded(
            lambda: skip_scheduled_occurrence(
                mcp, {"occurrence_id": ids["hidden_entry"], "confirm": True}
            ),
            write=True,
        ),
        "unmatch_scheduled_occurrence": guarded(
            lambda: unmatch_scheduled_occurrence(
                mcp, {"occurrence_id": ids["hidden_entry"], "confirm": True}
            ),
            write=True,
        ),
        "unskip_scheduled_occurrence": guarded(
            lambda: unskip_scheduled_occurrence(
                mcp, {"occurrence_id": ids["hidden_entry"], "confirm": True}
            ),
            write=True,
        ),
        "list_categories": list_categories(mcp),
        "merge_categories": guarded(
            lambda: merge_categories(mcp, {"source": HIDDEN_CATEGORY, "target": VISIBLE_CATEGORY}),
            write=True,
        ),
        "list_category_rules": list_category_rules(mcp),
        "create_category_rule": guarded(
            lambda: create_category_rule(
                mcp,
                {"match_text": "groceries", "category": VISIBLE_CATEGORY, "is_global": True},
            )
        ),
        "explain_category": explain_category(mcp, {"payee": "Transfer out", "amount": "-10.00"}),
        "suggest_category": suggest_category(mcp, {"payee": "Mystery Shop", "amount": "-10.00"}),
        "suggest_month_plan": guarded(
            lambda: suggest_month_plan(mcp, {"account_id": hidden, "month": "2026-08"})
        ),
        "record_statement": guarded(
            lambda: record_statement(
                mcp,
                {"account_id": hidden, "period_end": "2026-08-31", "ending_balance": "1.00"},
            ),
            write=True,
        ),
        "get_reconciliation": guarded(
            lambda: get_reconciliation(mcp, {"account_id": hidden, "period_end": "2026-08-01"})
        ),
        "apply_projection": guarded(
            lambda: apply_projection(mcp, {"account_id": hidden, "dry_run": False}),
            write=True,
        ),
        "create_client_account": guarded(
            lambda: create_client_account(
                mcp,
                {
                    "name": "Louis Onboarding",
                    "type": "checking",
                    "opening_balance": "0.00",
                    "opening_date": "2026-08-01",
                },
            ),
            write=True,
        ),
        "import_bank_feed": guarded(
            lambda: import_bank_feed(
                mcp,
                {
                    "account_id": hidden,
                    "format": "csv",
                    "content": "date,payee,amount\n2026-09-02,Nope,-1.00\n",
                },
            ),
            write=True,
        ),
        "apply_rules": apply_rules(mcp, {"account_id": hidden}),
        "categorize_rows": categorize_rows(
            mcp,
            {"rows": [{"id": ids["hidden_entry"], "category_id": ids["hidden_category"]}]},
        ),
        "export_month_package": guarded(
            lambda: export_month_package(mcp, {"account_id": hidden, "month": "2026-08"})
        ),
        "send_package_to_accountant": guarded(
            lambda: send_package_to_accountant(mcp, {"account_id": hidden, "month": "2026-08"}),
            write=True,
        ),
        "answer_cpa_followup": guarded(
            lambda: answer_cpa_followup(
                mcp,
                {"account_id": hidden, "question_type": "owner_draws", "period": "2026-08"},
            )
        ),
        "forecast_what_if": guarded(
            lambda: forecast_what_if(
                mcp,
                {
                    "account_id": hidden,
                    "horizon_date": "2026-12-31",
                    "items": [{"amount": "-1.00", "start": "2026-12-01", "cadence": "once"}],
                },
            )
        ),
        "forward_runway": guarded(
            lambda: forward_runway(mcp, {"account_id": hidden, "horizon_days": 30})
        ),
        "privacy_status": privacy_status(mcp),
        "ask_owner": ask_owner(mcp, {"account_id": hidden}),
        "apply_owner_answers": apply_owner_answers(
            mcp,
            {
                "answers": [
                    {"id": ids["hidden_entry"], "category_id": ids["hidden_category"]}
                ]
            },
        ),
        "voice_query": voice_query(
            mcp, {"question": "What is available?", "account_id": hidden}
        ),
        "send_feedback": _scoped_feedback(mcp),
        "morning_snapshot": guarded(lambda: morning_snapshot(mcp, {"account_id": hidden})),
        "clear_posted": clear_posted(
            mcp,
            {
                "account_id": hidden,
                "items": [
                    {
                        "date": "2026-09-02",
                        "amount": "-1.00",
                        "payee": "Nope",
                        "status": "posted",
                    }
                ],
            },
        ),
        "reconcile_statement": guarded(
            lambda: reconcile_statement(
                mcp,
                {
                    "account_id": hidden,
                    "period_start": "2026-10-01",
                    "period_end": "2026-10-31",
                    "opening_balance": "0.00",
                    "closing_balance": "0.00",
                    "statement": "date,amount,payee\n",
                },
            )
        ),
        "budget_guard_rebalance": guarded(
            lambda: budget_guard_rebalance(mcp, {"account_id": hidden, "month": "2026-09"}),
            write=True,
        ),
    }
    for name in ("apply_rules", "categorize_rows", "apply_owner_answers"):
        assert results[name]["status"] == 403
        assert results[name]["code"] == "ACCESS_DENIED"
        assert _table_counts(db) == before_counts
    assert results["reconcile_statement"] == {
        "status": 403,
        "code": "ACCESS_DENIED",
        "detail": "Use the NMR app to reconcile statements.",
    }
    assert _table_counts(db) == before_counts
    assert set(REGISTERED_TOOLS) <= set(results)
    for name, payload in results.items():
        if isinstance(payload, dict) and payload.get("denied") in {403, 404}:
            continue
        if isinstance(payload, dict) and payload.get("code") in {"ACCESS_DENIED", "INSUFFICIENT_PERMISSIONS"}:
            continue
        _body_hides(payload, hidden)
    assert results["get_auth_status"]["username"] == "louis"
    snap_ids = {row["id"] for row in results["get_snapshot"]["accounts"]}
    assert hidden not in snap_ids
    assert ids["checking"] in snap_ids
    names = {row["name"] for row in results["list_categories"]["categories"]}
    assert HIDDEN_CATEGORY not in names
    assert VISIBLE_CATEGORY in names
    owned_templates = results["list_scheduled_owned"]["scheduled"]
    template = next(row for row in owned_templates if row["id"] == ids["owned_scheduled"])
    assert template["transfer_account_id"] is None
    listed = list_transactions(mcp, {"account_id": ids["checking"]})
    owned = next(row for row in listed["entries"] if row["id"] == ids["owned_entry"])
    assert owned["linked"] == {"redacted": True}
    assert results["get_transaction"].get("code") == "ACCESS_DENIED"
    assert results["get_transaction"].get("detail") == "Access denied"
    assert "id" not in results["get_transaction"]
    _body_hides(results["get_transaction"], hidden)
    assert results["apply_projection"] == {"denied": 403}
    _assert_transaction_and_projection_hide_third_account(client, db, ids, {"Authorization": f"Bearer {token}"}, mcp)
    with db.connect() as conn:
        still = conn.execute(
            text("SELECT name FROM categories WHERE id = :id"),
            {"id": ids["hidden_category"]},
        ).scalar_one()
    assert still == HIDDEN_CATEGORY


def test_plaintext_credential_is_not_stored(client: TestClient, db: Engine) -> None:
    ids = _seed_three_accounts(db)
    user_id = _create_editor(client, [ids["checking"]])
    secret = _issue_credential(client, user_id)
    with db.connect() as conn:
        stored = conn.execute(
            text("SELECT secret_hash FROM user_agent_credentials WHERE user_id = :user_id"),
            {"user_id": user_id},
        ).scalar_one()
    assert secret not in stored
    assert stored != secret
