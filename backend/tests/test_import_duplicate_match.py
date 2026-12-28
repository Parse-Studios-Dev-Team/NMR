"""Import-time duplicate matching for CSV and manual batches.

A later batch that repeats an existing row on posted_on or occurred_on, amount,
and normalized payee is skipped. allow_duplicates inserts those repeats.
"""

from datetime import date
from decimal import Decimal

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.auth.owner_write import OWNER_WRITE_REFUSAL

from app.domain.bank_feed import import_bank_feed
from app.domain.ledger import (
    import_batch,
    is_import_duplicate_candidate,
    normalize_payee,
    same_import_duplicate,
)
from client import NmrHttpClient
from server import tool_definitions
from tools import add_transactions


def test_normalize_payee_ignores_case_punctuation_and_extra_whitespace() -> None:
    assert normalize_payee("  FAKE  GROCER! ") == "fake grocer"
    assert normalize_payee("fake-grocer") == "fake grocer"
    assert normalize_payee("FAKE GROCER") == normalize_payee("fake grocer")
    assert normalize_payee("Fake   Grocer #12") == "fake grocer 12"
    assert normalize_payee("AT&T") == "at t"
    assert normalize_payee(None) == ""
    assert normalize_payee("Fake Cafe") != normalize_payee("Fake Cafe Two")


def test_same_import_duplicate_matches_posted_or_occurred_amount_and_payee() -> None:
    existing = {
        "amount": Decimal("-12.34"),
        "payee": "FAKE GROCER #12",
        "occurred_on": date(2026, 9, 30),
        "posted_on": date(2026, 10, 1),
    }
    assert same_import_duplicate(
        {
            "amount": "-12.34",
            "payee": "  fake grocer 12 ",
            "occurred_on": "2026-10-03",
            "posted_on": "2026-10-01",
        },
        existing,
    )
    assert same_import_duplicate(
        {
            "amount": Decimal("-12.34"),
            "payee": "fake-grocer #12",
            "occurred_on": date(2026, 9, 30),
            "posted_on": None,
        },
        existing,
    )
    assert not same_import_duplicate(
        {
            "amount": "-12.35",
            "payee": "fake grocer 12",
            "occurred_on": "2026-09-30",
            "posted_on": "2026-10-01",
        },
        existing,
    )
    assert not same_import_duplicate(
        {
            "amount": "-12.34",
            "payee": "Fake Cafe",
            "occurred_on": "2026-09-30",
            "posted_on": "2026-10-01",
        },
        existing,
    )
    assert not same_import_duplicate(
        {
            "amount": "-12.34",
            "payee": "fake grocer 12",
            "occurred_on": "2026-09-29",
            "posted_on": "2026-10-02",
        },
        existing,
    )


def test_only_imported_cleared_or_processing_rows_are_duplicate_candidates() -> None:
    assert (
        is_import_duplicate_candidate(
            {"status": "planned", "source": "manual", "import_key": None, "posted_on": None}
        )
        is False
    )
    assert (
        is_import_duplicate_candidate(
            {
                "status": "cleared",
                "source": "manual",
                "import_key": None,
                "posted_on": date(2026, 8, 10),
            }
        )
        is False
    )
    assert (
        is_import_duplicate_candidate(
            {
                "status": "cleared",
                "source": "import",
                "import_key": "feed-1",
                "posted_on": date(2026, 8, 10),
            }
        )
        is True
    )
    assert (
        is_import_duplicate_candidate(
            {
                "status": "planned",
                "source": "import",
                "import_key": "feed-1",
                "posted_on": None,
            }
        )
        is True
    )


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _seed_account(engine: Engine) -> int:
    with engine.begin() as conn:
        account_id = conn.execute(
            text(
                """
                INSERT INTO accounts (name, type, active)
                VALUES ('Checking', 'checking', true)
                RETURNING id
                """
            )
        ).scalar_one()
        admin_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        conn.execute(
            text("INSERT INTO user_accounts (user_id, account_id) VALUES (:user_id, :account_id)"),
            {"user_id": admin_id, "account_id": account_id},
        )
        automation_id = conn.execute(
            text("SELECT id FROM users WHERE username = 'automation'")
        ).scalar_one()
        conn.execute(
            text("INSERT INTO user_accounts (user_id, account_id) VALUES (:user_id, :account_id)"),
            {"user_id": automation_id, "account_id": account_id},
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


def _original_entries() -> list[dict]:
    return [
        {
            "client_id": "row-1",
            "payee": "FAKE GROCER",
            "amount": "-10.00",
            "occurred_on": "2026-08-10",
            "posted_on": "2026-08-11",
        },
        {
            "client_id": "row-2",
            "payee": "FAKE CAFE #4",
            "amount": "-20.50",
            "occurred_on": "2026-08-12",
        },
        {
            "client_id": "row-3",
            "payee": "FAKE MARKET",
            "amount": "15.00",
            "occurred_on": "2026-08-13",
            "posted_on": "2026-08-13",
        },
    ]


def _normalized_duplicate_entries() -> list[dict]:
    return [
        {
            "client_id": "csv-1",
            "payee": "  fake   grocer ",
            "amount": "-10.00",
            "occurred_on": "2026-08-09",
            "posted_on": "2026-08-11",
        },
        {
            "client_id": "csv-2",
            "payee": "fake cafe 4",
            "amount": "-20.50",
            "occurred_on": "2026-08-12",
        },
        {
            "client_id": "csv-3",
            "payee": "Fake-Market!",
            "amount": "15.00",
            "occurred_on": "2026-08-14",
            "posted_on": "2026-08-13",
        },
    ]


def _batch(account_id: int, entries: list[dict], import_key: str, **extra: object) -> dict:
    body = {
        "account_id": account_id,
        "import_key": import_key,
        "default_status": "cleared",
        "entries": entries,
    }
    body.update(extra)
    return body


def _row_count(engine: Engine, account_id: int) -> int:
    with engine.connect() as conn:
        return int(
            conn.execute(
                text("SELECT COUNT(*) FROM ledger_entries WHERE account_id = :account_id"),
                {"account_id": account_id},
            ).scalar_one()
        )


def _admin_id(engine: Engine) -> int:
    with engine.connect() as conn:
        return int(conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one())


def test_import_batch_normalized_duplicate_creates_zero_rows(db: Engine) -> None:
    account_id = _seed_account(db)
    user_id = _admin_id(db)
    entries = _original_entries()
    with db.begin() as conn:
        first = import_batch(conn, user_id, _batch(account_id, entries, "feed-august"))
        available = first["snapshot"]["available"]
        second = import_batch(
            conn,
            user_id,
            _batch(account_id, _normalized_duplicate_entries(), "csv-august"),
        )
    assert len(first["created"]) == len(entries)
    assert second["created"] == []
    assert second["matched_existing"] == len(entries)
    assert second["matched_existing_ids"] == [row["id"] for row in first["created"]]
    assert Decimal(str(second["snapshot"]["available"])) == Decimal(str(available))
    assert _row_count(db, account_id) == len(entries)


def test_batch_endpoint_duplicate_import_keeps_balance_and_reports_matches(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    entries = _original_entries()
    first = client.post(
        "/api/ledger/batch",
        headers=headers,
        json=_batch(account_id, entries, "feed-august"),
    )
    assert first.status_code == 200, first.text
    created = first.json()["created"]
    balance = client.get(
        f"/api/accounts/{account_id}/balance",
        headers=headers,
        params={"as_of": "2026-08-15"},
    )
    assert balance.status_code == 200, balance.text
    available = balance.json()["available"]

    second = client.post(
        "/api/ledger/batch",
        headers=headers,
        json=_batch(account_id, _normalized_duplicate_entries(), "csv-august"),
    )
    assert second.status_code == 200, second.text
    body = second.json()
    assert body["created"] == []
    assert body["matched_existing"] == len(entries)
    assert body["matched_existing_ids"] == [row["id"] for row in created]
    again = client.get(
        f"/api/accounts/{account_id}/balance",
        headers=headers,
        params={"as_of": "2026-08-15"},
    )
    assert Decimal(str(again.json()["available"])) == Decimal(str(available))
    assert _row_count(db, account_id) == len(entries)


def test_batch_endpoint_allow_duplicates_inserts_matching_rows(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    entries = _original_entries()
    first = client.post(
        "/api/ledger/batch",
        headers=headers,
        json=_batch(account_id, entries, "feed-august"),
    )
    assert first.status_code == 200, first.text
    before = Decimal(str(first.json()["snapshot"]["available"]))

    second = client.post(
        "/api/ledger/batch",
        headers=headers,
        json=_batch(
            account_id,
            _normalized_duplicate_entries(),
            "csv-august-repeat",
            allow_duplicates=True,
        ),
    )
    assert second.status_code == 200, second.text
    body = second.json()
    assert len(body["created"]) == len(entries)
    assert body["matched_existing"] == 0
    assert body["matched_existing_ids"] == []
    assert _row_count(db, account_id) == len(entries) * 2
    assert Decimal(str(body["snapshot"]["available"])) != before


def test_same_batch_identical_rows_both_insert_when_none_exist(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    entries = [
        {"client_id": "apple-1", "payee": "FAKE CAFE", "amount": "-4.00", "occurred_on": "2026-08-10"},
        {"client_id": "apple-2", "payee": "fake cafe", "amount": "-4.00", "occurred_on": "2026-08-10"},
    ]
    response = client.post(
        "/api/ledger/batch",
        headers=headers,
        json=_batch(account_id, entries, "one-statement"),
    )
    assert response.status_code == 200, response.text
    assert len(response.json()["created"]) == 2
    assert response.json()["matched_existing"] == 0
    assert _row_count(db, account_id) == 2


def test_manual_cleared_row_does_not_block_a_later_bank_import(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    cleared = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "1800.00",
            "occurred_on": "2026-08-10",
            "posted_on": "2026-08-10",
            "payee": "PAYCHECK ACME",
            "status": "cleared",
            "source": "manual",
        },
    )
    assert cleared.status_code == 200, cleared.text
    imported = client.post(
        "/api/ledger/batch",
        headers=headers,
        json=_batch(
            account_id,
            [
                {
                    "client_id": "paycheck",
                    "payee": "paycheck acme",
                    "amount": "1800.00",
                    "occurred_on": "2026-08-10",
                    "posted_on": "2026-08-10",
                }
            ],
            "floor-paycheck",
        ),
    )
    assert imported.status_code == 200, imported.text
    body = imported.json()
    assert body["matched_existing"] == 0
    assert len(body["created"]) == 1
    assert _row_count(db, account_id) == 2


def _password_mcp(client: TestClient) -> NmrHttpClient:
    token = _admin_headers(client)["Authorization"].removeprefix("Bearer ")
    return NmrHttpClient(http=client, token=token)


def _assert_automation_cannot_add(client: TestClient, db: Engine, account_id: int) -> None:
    before = _row_count(db, account_id)
    with pytest.raises(httpx.HTTPStatusError) as caught:
        add_transactions(
            _agent_client(client),
            _batch(
                account_id,
                [
                    {
                        "client_id": "refused",
                        "payee": "NOPE",
                        "amount": "-1.00",
                        "occurred_on": "2026-08-01",
                    }
                ],
                "automation-refused",
            ),
        )
    assert "ACCESS_DENIED" in str(caught.value)
    assert caught.value.response.json() == OWNER_WRITE_REFUSAL
    assert _row_count(db, account_id) == before


def _agent_client(client: TestClient) -> NmrHttpClient:
    token = client.post(
        "/api/agent/auth",
        json={"agent_secret": "test-agent-shared-secret-32chars"},
    ).json()["access_token"]
    return NmrHttpClient(http=client, token=token)


def test_add_transactions_skips_duplicate_batch_unless_allow_duplicates(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    _assert_automation_cannot_add(client, db, account_id)
    mcp = _password_mcp(client)
    entries = _original_entries()
    first = add_transactions(mcp, _batch(account_id, entries, "feed-august"))
    assert len(first["created"]) == len(entries)
    available = first["snapshot"]["available"]

    second = add_transactions(
        mcp, _batch(account_id, _normalized_duplicate_entries(), "csv-august")
    )
    assert second["created"] == []
    assert second["matched_existing"] == len(entries)
    assert second["matched_existing_ids"] == [row["id"] for row in first["created"]]
    assert Decimal(str(second["snapshot"]["available"])) == Decimal(str(available))
    assert _row_count(db, account_id) == len(entries)

    third = add_transactions(
        mcp,
        _batch(
            account_id,
            _normalized_duplicate_entries(),
            "csv-august-repeat",
            allow_duplicates=True,
        ),
    )
    assert len(third["created"]) == len(entries)
    assert third["matched_existing"] == 0
    assert _row_count(db, account_id) == len(entries) * 2


def test_one_existing_coffee_matches_at_most_once(db: Engine) -> None:
    """Two identical new coffees against one existing row: one match, one insert."""
    account_id = _seed_account(db)
    user_id = _admin_id(db)
    coffee = {
        "payee": "FAKE COFFEE",
        "amount": "-5.00",
        "occurred_on": "2026-10-05",
        "posted_on": "2026-10-05",
    }
    with db.begin() as conn:
        first = import_batch(
            conn,
            user_id,
            _batch(account_id, [{**coffee, "client_id": "cup-1"}], "books"),
        )
        second = import_batch(
            conn,
            user_id,
            _batch(
                account_id,
                [
                    {**coffee, "client_id": "cup-2"},
                    {**coffee, "client_id": "cup-3"},
                ],
                "new-file",
            ),
        )
        empty = import_batch(
            conn,
            user_id,
            _batch(
                account_id,
                [
                    {
                        "client_id": "tea-1",
                        "payee": "FAKE TEA",
                        "amount": "-4.00",
                        "occurred_on": "2026-10-06",
                    },
                    {
                        "client_id": "tea-2",
                        "payee": "FAKE TEA",
                        "amount": "-4.00",
                        "occurred_on": "2026-10-06",
                    },
                ],
                "teas",
            ),
        )
    assert len(first["created"]) == 1
    assert len(second["created"]) == 1
    assert second["matched_existing"] == 1
    assert second["matched_existing_ids"] == [first["created"][0]["id"]]
    assert len(empty["created"]) == 2
    assert empty["matched_existing"] == 0
    assert _row_count(db, account_id) == 4


def test_same_import_key_resync_matches_original_and_creates_the_new_coffee(
    db: Engine,
) -> None:
    """Day 2 repeats the coffee under the same key and adds an identical new one.

    The original client id is the match (skipped). The new coffee is created.
    """
    account_id = _seed_account(db)
    user_id = _admin_id(db)
    first_csv = "date,payee,amount\n2026-10-05,FAKE COFFEE,-5.00\n"
    second_csv = (
        "date,payee,amount\n"
        "2026-10-05,FAKE COFFEE,-5.00\n"
        "2026-10-05,FAKE COFFEE,-5.00\n"
    )
    with db.begin() as conn:
        first = import_bank_feed(conn, user_id, account_id, "csv", first_csv, "day-sync")
        second = import_bank_feed(conn, user_id, account_id, "csv", second_csv, "day-sync")
    assert first["created"] == 1
    assert first["matched_existing"] == 0
    assert second["created"] == 1
    assert second["skipped"] == 1
    assert second["matched_existing"] == 0
    assert _row_count(db, account_id) == 2


def test_add_transactions_same_key_matches_original_and_creates_the_new_coffee(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    _assert_automation_cannot_add(client, db, account_id)
    mcp = _password_mcp(client)
    coffee = {
        "payee": "FAKE COFFEE",
        "amount": "-5.00",
        "occurred_on": "2026-10-05",
        "posted_on": "2026-10-05",
    }
    first = add_transactions(
        mcp, _batch(account_id, [{**coffee, "client_id": "cup-1"}], "day-sync")
    )
    assert len(first["created"]) == 1
    second = add_transactions(
        mcp,
        _batch(
            account_id,
            [
                {**coffee, "client_id": "cup-1"},
                {**coffee, "client_id": "cup-2"},
            ],
            "day-sync",
        ),
    )
    assert len(second["created"]) == 1
    assert len(second["existing"]) == 1
    assert second["matched_existing"] == 0
    assert _row_count(db, account_id) == 2

    other = _seed_account(db)
    add_transactions(mcp, _batch(other, [{**coffee, "client_id": "cup-1"}], "day-sync"))
    reversed_batch = add_transactions(
        mcp,
        _batch(
            other,
            [
                {**coffee, "client_id": "cup-2"},
                {**coffee, "client_id": "cup-1"},
            ],
            "day-sync",
        ),
    )
    assert len(reversed_batch["created"]) == 1
    assert len(reversed_batch["existing"]) == 1
    assert reversed_batch["matched_existing"] == 0
    assert _row_count(db, other) == 2


def test_default_bank_feed_key_resync_keeps_the_second_coffee(db: Engine) -> None:
    account_id = _seed_account(db)
    user_id = _admin_id(db)
    first_csv = "date,payee,amount\n2026-10-05,FAKE COFFEE,-5.00\n"
    second_csv = (
        "date,payee,amount\n"
        "2026-10-05,FAKE COFFEE,-5.00\n"
        "2026-10-05,FAKE COFFEE,-5.00\n"
    )
    with db.begin() as conn:
        first = import_bank_feed(conn, user_id, account_id, "csv", first_csv)
        second = import_bank_feed(conn, user_id, account_id, "csv", second_csv)
    assert first["created"] == 1
    assert second["created"] == 1
    assert second["skipped"] == 1
    assert second["matched_existing"] == 0
    assert _row_count(db, account_id) == 2


def test_bank_feed_second_identical_coffee_is_created(db: Engine) -> None:
    account_id = _seed_account(db)
    user_id = _admin_id(db)
    first_csv = "date,payee,amount\n2026-10-05,FAKE COFFEE,-5.00\n"
    second_csv = (
        "date,payee,amount\n"
        "2026-10-05,FAKE COFFEE,-5.00\n"
        "2026-10-05,FAKE COFFEE,-5.00\n"
    )
    with db.begin() as conn:
        first = import_bank_feed(conn, user_id, account_id, "csv", first_csv, "books-csv")
        second = import_bank_feed(conn, user_id, account_id, "csv", second_csv, "new-csv")
    assert first["created"] == 1
    assert first["matched_existing"] == 0
    assert second["created"] == 1
    assert second["matched_existing"] == 1
    assert _row_count(db, account_id) == 2


def test_add_transactions_schema_documents_match_and_allow_duplicates() -> None:
    tool = next(item for item in tool_definitions() if item.name == "add_transactions")
    description = tool.description or ""
    assert "matched_existing" in description
    assert "allow_duplicates" in description
    lowered = description.lower()
    assert "posted_on" in lowered
    assert "occurred_on" in lowered
    assert "payee" in lowered
    schema = tool.model_dump(by_alias=True)["inputSchema"]
    allow = schema["properties"]["allow_duplicates"]
    assert allow["type"] == "boolean"
    assert "normalized payee" in allow["description"]
