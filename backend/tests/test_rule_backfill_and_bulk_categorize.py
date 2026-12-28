"""Back-fill category rules onto existing rows, and categorize many rows in one call.

Rules used to run only when a row was inserted, so uncategorized counts did not
move after the owner saved a rule. apply_rules fills that gap for one account.
categorize_rows records the owner's answers in one transaction.
"""

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from catalog import REGISTERED_TOOLS
from client import NmrHttpClient
from server import tool_definitions
from tools import categorize_rows


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _seed_account(engine: Engine, name: str, *, grant_automation: bool = False) -> int:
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
        usernames = ["admin", "automation"] if grant_automation else ["admin"]
        for username in usernames:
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


def _seed_ungranted_account(engine: Engine) -> int:
    with engine.begin() as conn:
        return int(
            conn.execute(
                text(
                    """
                    INSERT INTO accounts (name, type, active)
                    VALUES ('Not mine', 'checking', true)
                    RETURNING id
                    """
                )
            ).scalar_one()
        )


def _post_row(
    client: TestClient,
    headers: dict[str, str],
    account_id: int,
    payee: str,
    *,
    splits: list[dict[str, str]] | None = None,
    amount: str = "-20.00",
) -> dict:
    payload: dict = {
        "account_id": account_id,
        "amount": amount,
        "occurred_on": "2026-08-10",
        "payee": payee,
        "status": "cleared",
    }
    if splits is not None:
        payload["splits"] = splits
    response = client.post("/api/ledger", headers=headers, json=payload)
    assert response.status_code == 200, response.text
    return response.json()["entry"]


def _uncategorized_total(client: TestClient, headers: dict[str, str], account_id: int) -> int:
    response = client.get(
        f"/api/accounts/{account_id}/transactions",
        headers=headers,
        params={"uncategorized": "true", "limit": 100},
    )
    assert response.status_code == 200, response.text
    return int(response.json()["total"])


def _splits(client: TestClient, headers: dict[str, str], entry_id: int) -> list[dict]:
    response = client.get(f"/api/ledger/{entry_id}", headers=headers)
    assert response.status_code == 200, response.text
    return list(response.json()["splits"])


def _split_count(engine: Engine) -> int:
    with engine.connect() as conn:
        return int(conn.execute(text("SELECT COUNT(*) FROM ledger_splits")).scalar_one())


def _audit_count(engine: Engine) -> int:
    with engine.connect() as conn:
        return int(conn.execute(text("SELECT COUNT(*) FROM audit_log")).scalar_one())


def _insert_row(engine: Engine, account_id: int, payee: str) -> int:
    with engine.begin() as conn:
        return int(
            conn.execute(
                text(
                    """
                    INSERT INTO ledger_entries (
                        account_id, amount, occurred_on, payee, status, source
                    )
                    VALUES (:account_id, -20.00, '2026-08-10', :payee, 'cleared', 'import')
                    RETURNING id
                    """
                ),
                {"account_id": account_id, "payee": payee},
            ).scalar_one()
        )


def _agent_client(client: TestClient) -> NmrHttpClient:
    token = client.post(
        "/api/agent/auth",
        json={"agent_secret": "test-agent-shared-secret-32chars"},
    ).json()["access_token"]
    return NmrHttpClient(http=client, token=token)


def _admin_client(client: TestClient) -> NmrHttpClient:
    return NmrHttpClient(
        http=client,
        token=_admin_headers(client)["Authorization"].removeprefix("Bearer "),
    )


def test_apply_rules_lowers_uncategorized_by_exactly_the_rule_hits(
    client: TestClient, db: Engine
) -> None:
    headers = _admin_headers(client)
    account_id = _seed_account(db, "Shop A")
    publix_a = _post_row(client, headers, account_id, "PUBLIX #12")
    publix_b = _post_row(client, headers, account_id, "Publix Super Market")
    shell = _post_row(client, headers, account_id, "Shell")
    manual = _post_row(
        client,
        headers,
        account_id,
        "Publix Super Market",
        splits=[{"category": "Household", "amount": "20.00"}],
    )
    before = _uncategorized_total(client, headers, account_id)
    assert before == 3

    created = client.post(
        "/api/category-rules",
        headers=headers,
        json={
            "match_text": "Publix",
            "category": "Groceries",
            "direction": "debit",
            "account_id": account_id,
        },
    )
    assert created.status_code == 200, created.text

    applied = client.post(
        "/api/category-rules/apply",
        headers=headers,
        json={"account_id": account_id},
    )
    assert applied.status_code == 200, applied.text
    body = applied.json()
    after = _uncategorized_total(client, headers, account_id)
    assert before - after == body["rule_hits"]
    assert body["rule_hits"] == 2
    assert body["changed"] == body["rule_hits"]
    assert body["uncategorized_before"] == before
    assert body["uncategorized_after"] == after
    assert set(body["changed_ids"]) == {publix_a["id"], publix_b["id"]}
    assert shell["id"] not in body["changed_ids"]
    assert manual["id"] not in body["changed_ids"]
    assert _splits(client, headers, publix_a["id"]) == [{"category": "Groceries", "amount": "20.00"}]
    assert _splits(client, headers, publix_b["id"]) == [{"category": "Groceries", "amount": "20.00"}]
    assert _splits(client, headers, shell["id"]) == []
    assert _splits(client, headers, manual["id"]) == [{"category": "Household", "amount": "20.00"}]
    assert body["skipped_manual"] >= 1

    again = client.post(
        "/api/category-rules/apply",
        headers=headers,
        json={"account_id": account_id},
    )
    assert again.status_code == 200, again.text
    assert again.json()["changed"] == 0
    assert _uncategorized_total(client, headers, account_id) == after


def test_apply_rules_dry_run_writes_nothing(client: TestClient, db: Engine) -> None:
    headers = _admin_headers(client)
    account_id = _seed_account(db, "Shop A")
    entry = _post_row(client, headers, account_id, "PUBLIX #12")
    client.post(
        "/api/category-rules",
        headers=headers,
        json={
            "match_text": "Publix",
            "category": "Groceries",
            "direction": "debit",
            "account_id": account_id,
        },
    )
    splits_before = _split_count(db)
    audits_before = _audit_count(db)
    before = _uncategorized_total(client, headers, account_id)

    preview = client.post(
        "/api/category-rules/apply",
        headers=headers,
        json={"account_id": account_id, "dry_run": True},
    )
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["dry_run"] is True
    assert body["rule_hits"] == 1
    assert body["changed_ids"] == [entry["id"]]
    assert body["changes"][0]["id"] == entry["id"]
    assert body["changes"][0]["category"] == "Groceries"
    assert body["changes"][0]["rule_id"] is not None
    assert _uncategorized_total(client, headers, account_id) == before
    assert _splits(client, headers, entry["id"]) == []
    assert _split_count(db) == splits_before
    assert _audit_count(db) == audits_before


def test_apply_rules_on_account_a_does_not_touch_account_b(client: TestClient, db: Engine) -> None:
    headers = _admin_headers(client)
    account_a = _seed_account(db, "Shop A")
    account_b = _seed_account(db, "Shop B")
    row_a = _post_row(client, headers, account_a, "PUBLIX #12")
    row_b = _post_row(client, headers, account_b, "PUBLIX #12")
    rent_a = _post_row(client, headers, account_a, "October Rent")
    rent_b = _post_row(client, headers, account_b, "October Rent")
    client.post(
        "/api/category-rules",
        headers=headers,
        json={
            "match_text": "Publix",
            "category": "Shop Supplies",
            "account_id": account_a,
            "priority": 1,
        },
    )
    client.post(
        "/api/category-rules",
        headers=headers,
        json={
            "match_text": "Publix",
            "category": "Groceries",
            "is_global": True,
            "priority": 1,
        },
    )
    client.post(
        "/api/category-rules",
        headers=headers,
        json={"match_text": "Rent", "category": "Housing", "is_global": True},
    )
    other_account_rule = client.post(
        "/api/category-rules",
        headers=headers,
        json={"match_text": "Rent", "category": "Fuel", "account_id": account_b, "priority": 50},
    )
    assert other_account_rule.status_code == 200, other_account_rule.text

    applied = client.post(
        "/api/category-rules/apply",
        headers=headers,
        json={"account_id": account_a},
    )
    assert applied.status_code == 200, applied.text
    body = applied.json()
    assert _uncategorized_total(client, headers, account_a) == 0
    assert body["rule_hits"] == 2
    assert set(body["changed_ids"]) == {row_a["id"], rent_a["id"]}
    assert _splits(client, headers, row_a["id"]) == [{"category": "Shop Supplies", "amount": "20.00"}]
    assert _splits(client, headers, rent_a["id"]) == [{"category": "Housing", "amount": "20.00"}]
    assert _splits(client, headers, row_b["id"]) == []
    assert _splits(client, headers, rent_b["id"]) == []
    assert _uncategorized_total(client, headers, account_b) == 2


def test_apply_rules_scope_all_refreshes_rule_category_and_skips_manual(
    client: TestClient, db: Engine
) -> None:
    headers = _admin_headers(client)
    account_id = _seed_account(db, "Shop A")
    client.post(
        "/api/category-rules",
        headers=headers,
        json={
            "match_text": "Publix",
            "category": "Groceries",
            "account_id": account_id,
            "priority": 0,
        },
    )
    ruled = _post_row(client, headers, account_id, "PUBLIX #12")
    manual = _post_row(
        client,
        headers,
        account_id,
        "Publix Super Market",
        splits=[{"category": "Household", "amount": "20.00"}],
    )
    assert _splits(client, headers, ruled["id"]) == [{"category": "Groceries", "amount": "20.00"}]
    client.post(
        "/api/category-rules",
        headers=headers,
        json={
            "match_text": "Publix",
            "category": "Shop Supplies",
            "account_id": account_id,
            "priority": 5,
        },
    )

    untouched = client.post(
        "/api/category-rules/apply",
        headers=headers,
        json={"account_id": account_id, "scope": "uncategorized"},
    )
    assert untouched.status_code == 200, untouched.text
    assert untouched.json()["changed"] == 0
    assert _splits(client, headers, ruled["id"]) == [{"category": "Groceries", "amount": "20.00"}]
    assert _splits(client, headers, manual["id"]) == [{"category": "Household", "amount": "20.00"}]

    refreshed = client.post(
        "/api/category-rules/apply",
        headers=headers,
        json={"account_id": account_id, "scope": "all"},
    )
    assert refreshed.status_code == 200, refreshed.text
    body = refreshed.json()
    assert body["changed_ids"] == [ruled["id"]]
    assert manual["id"] not in body["changed_ids"]
    assert body["skipped_manual"] >= 1
    assert _splits(client, headers, ruled["id"]) == [{"category": "Shop Supplies", "amount": "20.00"}]
    assert _splits(client, headers, manual["id"]) == [{"category": "Household", "amount": "20.00"}]


def test_apply_rules_scope_all_keeps_an_owner_answer_from_categorize_rows(
    client: TestClient, db: Engine
) -> None:
    headers = _admin_headers(client)
    account_id = _seed_account(db, "Shop A", grant_automation=True)
    entry = _post_row(client, headers, account_id, "PUBLIX #12")
    client.post(
        "/api/category-rules",
        headers=headers,
        json={
            "match_text": "Publix",
            "category": "Groceries",
            "account_id": account_id,
            "priority": 1,
        },
    )
    filled = client.post(
        "/api/category-rules/apply",
        headers=headers,
        json={"account_id": account_id},
    )
    assert filled.status_code == 200, filled.text
    assert _splits(client, headers, entry["id"]) == [{"category": "Groceries", "amount": "20.00"}]
    with db.begin() as conn:
        category_id = int(
            conn.execute(
                text(
                    """
                    INSERT INTO categories (name, archived, rollover)
                    VALUES ('Household', false, false)
                    RETURNING id
                    """
                )
            ).scalar_one()
        )
    answer = {"rows": [{"id": entry["id"], "category_id": category_id}]}
    splits_before = _split_count(db)
    refused = categorize_rows(_agent_client(client), answer)
    assert refused["status"] == 403
    assert refused["code"] == "ACCESS_DENIED"
    assert _split_count(db) == splits_before
    assert _splits(client, headers, entry["id"]) == [{"category": "Groceries", "amount": "20.00"}]
    answered = categorize_rows(_admin_client(client), answer)
    assert answered.get("error") is None
    assert _splits(client, headers, entry["id"]) == [{"category": "Household", "amount": "20.00"}]
    client.post(
        "/api/category-rules",
        headers=headers,
        json={
            "match_text": "Publix",
            "category": "Shop Supplies",
            "account_id": account_id,
            "priority": 9,
        },
    )
    refreshed = client.post(
        "/api/category-rules/apply",
        headers=headers,
        json={"account_id": account_id, "scope": "all"},
    )
    assert refreshed.status_code == 200, refreshed.text
    assert refreshed.json()["changed_ids"] == []
    assert _splits(client, headers, entry["id"]) == [{"category": "Household", "amount": "20.00"}]


def test_apply_rules_ungranted_account_is_403(client: TestClient, db: Engine) -> None:
    headers = _admin_headers(client)
    foreign_id = _seed_ungranted_account(db)
    entry_id = _insert_row(db, foreign_id, "PUBLIX #12")
    client.post(
        "/api/category-rules",
        headers=headers,
        json={"match_text": "Publix", "category": "Groceries", "is_global": True},
    )
    denied = client.post(
        "/api/category-rules/apply",
        headers=headers,
        json={"account_id": foreign_id},
    )
    assert denied.status_code == 403
    assert denied.json()["detail"] == "Access denied"
    assert _split_count(db) == 0
    with db.connect() as conn:
        still = conn.execute(
            text("SELECT COUNT(*) FROM ledger_splits WHERE entry_id = :id"),
            {"id": entry_id},
        ).scalar_one()
    assert int(still) == 0


def test_categorize_rows_applies_fifteen_answers_in_one_call(client: TestClient, db: Engine) -> None:
    headers = _admin_headers(client)
    account_id = _seed_account(db, "Shop A", grant_automation=True)
    entries = [_post_row(client, headers, account_id, f"Vendor {index}", amount="-3.00") for index in range(15)]
    category = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "-1.00",
            "occurred_on": "2026-08-11",
            "payee": "Category seed",
            "status": "cleared",
            "splits": [{"category": "Contract Labor", "amount": "1.00"}],
        },
    )
    assert category.status_code == 200, category.text
    with db.connect() as conn:
        category_id = int(
            conn.execute(
                text("SELECT id FROM categories WHERE name = 'Contract Labor'")
            ).scalar_one()
        )
    assert _uncategorized_total(client, headers, account_id) == 15

    answer = {"rows": [{"id": entry["id"], "category_id": category_id} for entry in entries]}
    splits_before = _split_count(db)
    refused = categorize_rows(_agent_client(client), answer)
    assert refused["status"] == 403
    assert refused["code"] == "ACCESS_DENIED"
    assert _split_count(db) == splits_before
    assert _uncategorized_total(client, headers, account_id) == 15
    applied = categorize_rows(_admin_client(client), answer)
    assert applied.get("error") is None
    assert applied["changed"] == 15
    assert len(applied["results"]) == 15
    assert {row["id"] for row in applied["results"]} == {entry["id"] for entry in entries}
    assert all(row["ok"] is True and row["category_id"] == category_id for row in applied["results"])
    assert all(row["category"] == "Contract Labor" for row in applied["results"])
    assert _uncategorized_total(client, headers, account_id) == 0
    assert _splits(client, headers, entries[0]["id"]) == [{"category": "Contract Labor", "amount": "3.00"}]
    assert _splits(client, headers, entries[14]["id"]) == [{"category": "Contract Labor", "amount": "3.00"}]


def test_categorize_rows_rejects_501_with_detail(client: TestClient, db: Engine) -> None:
    headers = _admin_headers(client)
    account_id = _seed_account(db, "Shop A")
    kept = _post_row(client, headers, account_id, "Vendor")
    with db.connect() as conn:
        category_id = int(
            conn.execute(
                text(
                    """
                    INSERT INTO categories (name, archived, rollover)
                    VALUES ('Contract Labor', false, false)
                    RETURNING id
                    """
                )
            ).scalar_one()
        )
    rows = [{"id": kept["id"] if index == 0 else 900000 + index, "category_id": category_id} for index in range(501)]
    denied = client.post("/api/ledger/categorize", headers=headers, json={"rows": rows})
    assert denied.status_code == 400
    detail = denied.json()["detail"]
    assert "500" in str(detail)
    assert _splits(client, headers, kept["id"]) == []

    via_admin = categorize_rows(_admin_client(client), {"rows": rows})
    assert "500" in str(via_admin.get("detail"))
    assert via_admin.get("status") == 400
    assert _splits(client, headers, kept["id"]) == []
    splits_before = _split_count(db)
    via_tool = categorize_rows(_agent_client(client), {"rows": rows})
    assert via_tool["status"] == 403
    assert via_tool["code"] == "ACCESS_DENIED"
    assert _split_count(db) == splits_before
    assert _splits(client, headers, kept["id"]) == []


def test_categorize_rows_ungranted_account_is_403_and_writes_nothing(
    client: TestClient, db: Engine
) -> None:
    headers = _admin_headers(client)
    account_id = _seed_account(db, "Shop A")
    owned = _post_row(client, headers, account_id, "Vendor")
    foreign_id = _seed_ungranted_account(db)
    hidden = _insert_row(db, foreign_id, "Hidden vendor")
    with db.begin() as conn:
        category_id = int(
            conn.execute(
                text(
                    """
                    INSERT INTO categories (name, archived, rollover)
                    VALUES ('Contract Labor', false, false)
                    RETURNING id
                    """
                )
            ).scalar_one()
        )
    denied = client.post(
        "/api/ledger/categorize",
        headers=headers,
        json={
            "rows": [
                {"id": owned["id"], "category_id": category_id},
                {"id": hidden, "category_id": category_id},
            ]
        },
    )
    assert denied.status_code == 403
    assert "detail" in denied.json()
    assert denied.json()["detail"] == "Access denied"
    assert _splits(client, headers, owned["id"]) == []
    assert _split_count(db) == 0


def test_categorize_rows_unknown_category_returns_detail_and_rolls_back(
    client: TestClient, db: Engine
) -> None:
    headers = _admin_headers(client)
    account_id = _seed_account(db, "Shop A")
    first = _post_row(client, headers, account_id, "Vendor A")
    second = _post_row(client, headers, account_id, "Vendor B")
    with db.begin() as conn:
        category_id = int(
            conn.execute(
                text(
                    """
                    INSERT INTO categories (name, archived, rollover)
                    VALUES ('Contract Labor', false, false)
                    RETURNING id
                    """
                )
            ).scalar_one()
        )
    denied = client.post(
        "/api/ledger/categorize",
        headers=headers,
        json={
            "rows": [
                {"id": first["id"], "category_id": category_id},
                {"id": second["id"], "category_id": 999999},
            ]
        },
    )
    assert denied.status_code == 400
    detail = str(denied.json()["detail"])
    assert "999999" in detail
    assert _splits(client, headers, first["id"]) == []
    assert _splits(client, headers, second["id"]) == []


def test_apply_rules_and_categorize_rows_schemas_are_complete() -> None:
    tools = {tool.name: tool.inputSchema for tool in tool_definitions()}
    apply = tools["apply_rules"]
    categorize = tools["categorize_rows"]
    assert apply["type"] == "object"
    assert apply["properties"]["account_id"]["type"] == "integer"
    assert apply["properties"]["scope"]["enum"] == ["uncategorized", "all"]
    assert apply["properties"]["dry_run"]["type"] == "boolean"
    assert apply["required"] == ["account_id"]
    assert apply["properties"]
    assert categorize["type"] == "object"
    assert categorize["required"] == ["rows"]
    rows = categorize["properties"]["rows"]
    assert rows["type"] == "array"
    assert rows["maxItems"] == 500
    assert rows["items"]["required"] == ["id"]
    assert "category" in rows["items"]["properties"]
    assert rows["items"]["properties"]["id"]["type"] == ["string", "integer"]
    assert rows["items"]["properties"]["category_id"]["type"] == "integer"
    assert "apply_rules" in REGISTERED_TOOLS
    assert "categorize_rows" in REGISTERED_TOOLS
