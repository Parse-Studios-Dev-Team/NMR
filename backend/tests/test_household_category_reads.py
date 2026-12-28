"""Household category reads ignore business books the caller also owns.

Fixtures are fictional. The business neighbour and its envelope are invented
cents, not a lab or household extract.
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.domain.balance import business_today
from app.domain.categories import deterministic_category_suggestion
from app.domain.category_rules import explain_category
from app.domain.embeddings import upsert_entry_embedding
from app.domain.rag import (
    _embedded_evidence,
    _lexical_evidence,
    _remaining_evidence,
    retrieve_evidence,
    suggest_category,
)
from app.domain.vector_index import clear_cache
from app.utils.account_access import bind_household_limit

PAYEE = "Pinetop Fixture Shop"
BUSINESS_CATEGORY = "Fixture Workshop"
BUSINESS_ACCOUNT = "Side Counter Books"
HOUSEHOLD_ACCOUNT = "Fictional Flats Checking"
NEIGHBOR_AMOUNT = Decimal("-73.41")
REMAINING = Decimal("418.27")
QUERY_AMOUNT = "-12.06"
NEUTRAL_WHY = "No category rule or same-account payee history applies."
# Tokens that exist only on the business side. A no-history answer must not
# carry them, and must not change because those rows exist.
_LEAKS = (BUSINESS_CATEGORY, BUSINESS_ACCOUNT, "73.41", "418.27", "Prior ", "Most similar")


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _assert_no_business_signal(body: object) -> None:
    rendered = json.dumps(body)
    for leak in _LEAKS:
        assert leak not in rendered


@pytest.mark.real_household_allow_list
def test_local_category_reads_ignore_business_history(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A business neighbour and its remaining cents never become a suggestion.

    The caller owns both accounts. Local mode's allow list is only the
    household account. With no household history the answer is the same
    neutral no-match payload an empty book returns.
    """
    today = business_today()
    month_start = date(today.year, today.month, 1)
    with db.begin() as conn:
        household_id = conn.execute(
            text(
                """
                INSERT INTO accounts (name, type, active, business)
                VALUES (:name, 'checking', true, false)
                RETURNING id
                """
            ),
            {"name": HOUSEHOLD_ACCOUNT},
        ).scalar_one()
        business_id = conn.execute(
            text(
                """
                INSERT INTO accounts (name, type, active, business)
                VALUES (:name, 'checking', true, true)
                RETURNING id
                """
            ),
            {"name": BUSINESS_ACCOUNT},
        ).scalar_one()
        category_id = conn.execute(
            text(
                "INSERT INTO categories (name, archived) VALUES (:name, false) RETURNING id"
            ),
            {"name": BUSINESS_CATEGORY},
        ).scalar_one()
        entry_id = conn.execute(
            text(
                """
                INSERT INTO ledger_entries
                    (account_id, amount, occurred_on, payee, status, source)
                VALUES (:account_id, :amount, '2020-03-04', :payee, 'cleared', 'manual')
                RETURNING id
                """
            ),
            {
                "account_id": business_id,
                "amount": NEIGHBOR_AMOUNT,
                "payee": PAYEE,
            },
        ).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO ledger_splits (entry_id, category_id, amount)
                VALUES (:entry_id, :category_id, :amount)
                """
            ),
            {
                "entry_id": entry_id,
                "category_id": category_id,
                "amount": abs(NEIGHBOR_AMOUNT),
            },
        )
        month_id = conn.execute(
            text(
                """
                INSERT INTO budget_months (account_id, month)
                VALUES (:account_id, :month)
                RETURNING id
                """
            ),
            {"account_id": business_id, "month": month_start},
        ).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO budget_envelopes (budget_month_id, category_id, assigned)
                VALUES (:month_id, :category_id, :assigned)
                """
            ),
            {"month_id": month_id, "category_id": category_id, "assigned": REMAINING},
        )

    created = client.post(
        "/api/admin/users",
        headers=_admin_headers(client),
        json={
            "username": "fixture-reader",
            "email": "fixture-reader@example.com",
            "password": "EditorPassword123!",
            "role": "editor",
            "account_ids": [household_id, business_id],
        },
    )
    assert created.status_code == 200, created.text
    editor_id = created.json()["id"]
    issued = client.post(
        f"/api/admin/users/{editor_id}/agent-credential",
        headers=_admin_headers(client),
    )
    assert issued.status_code == 200, issued.text
    authed = client.post(
        "/api/agent/auth", json={"agent_secret": issued.json()["agent_secret"]}
    )
    assert authed.status_code == 200, authed.text
    headers = {"Authorization": f"Bearer {authed.json()['access_token']}"}
    monkeypatch.setenv("NMR_HOUSEHOLD_ACCOUNT_IDS", str(household_id))

    suggested = client.post(
        "/api/rag/suggest",
        headers=headers,
        json={"payee": PAYEE, "amount": QUERY_AMOUNT},
    )
    assert suggested.status_code == 200, suggested.text
    suggest_body = suggested.json()
    retrieval = suggest_body.pop("retrieval")
    assert isinstance(retrieval, dict)
    assert suggest_body == {
        "ok": False,
        "suggestion": None,
        "category": None,
        "why": NEUTRAL_WHY,
        "reason": NEUTRAL_WHY,
        "citation_ids": [],
        "model_available": False,
        "rag_path": "no_evidence",
        "evidence": [],
        "wrote": False,
    }
    _assert_no_business_signal(suggest_body)

    explained = client.post(
        "/api/category-rules/explain",
        headers=headers,
        json={"payee": PAYEE, "amount": QUERY_AMOUNT},
    )
    assert explained.status_code == 200, explained.text
    explain_body = explained.json()
    assert explain_body == {"category": None, "explanation": None, "rule_id": None}
    _assert_no_business_signal(explain_body)

    bind_household_limit(True)
    try:
        with db.connect() as conn:
            evidence = retrieve_evidence(
                conn, editor_id, PAYEE, Decimal(QUERY_AMOUNT)
            )
            remaining = _remaining_evidence(
                conn,
                editor_id,
                {BUSINESS_CATEGORY},
                {int(business_id)},
                today,
            )
            voted = suggest_category(
                evidence, PAYEE, Decimal(QUERY_AMOUNT), generate=None
            )
            explained_direct = explain_category(
                conn, editor_id, PAYEE, Decimal(QUERY_AMOUNT)
            )
    finally:
        bind_household_limit(False)

    assert evidence == []
    assert remaining == []
    _assert_no_business_signal(remaining)
    assert voted["category"] is None
    assert voted["reason"] == "unknown"
    assert voted["evidence"] == []
    assert voted["citation_ids"] == []
    assert voted["wrote"] is False
    _assert_no_business_signal(voted)
    assert explained_direct == {"category": None, "explanation": None, "rule_id": None}
    _assert_no_business_signal(explained_direct)


HOUSEHOLD_CATEGORY = "Cedar Groceries"
HOUSEHOLD_PAYEE = "Cedar Basket Market"
HOUSEHOLD_AMOUNT = Decimal("-22.15")
HOUSEHOLD_REMAINING = Decimal("150.08")
MIXED_PAYEE = "Pinetop Fixture Shop"


def _category_id(conn, name: str) -> int:
    return conn.execute(
        text("INSERT INTO categories (name, archived) VALUES (:name, false) RETURNING id"),
        {"name": name},
    ).scalar_one()


def _account_id(conn, name: str, *, business: bool) -> int:
    return conn.execute(
        text(
            """
            INSERT INTO accounts (name, type, active, business)
            VALUES (:name, 'checking', true, :business)
            RETURNING id
            """
        ),
        {"name": name, "business": business},
    ).scalar_one()


def _neighbor(conn, account_id: int, category_id: int, payee: str, amount: Decimal) -> int:
    entry_id = conn.execute(
        text(
            """
            INSERT INTO ledger_entries
                (account_id, amount, occurred_on, payee, status, source)
            VALUES (:account_id, :amount, '2020-03-04', :payee, 'cleared', 'manual')
            RETURNING id
            """
        ),
        {"account_id": account_id, "amount": amount, "payee": payee},
    ).scalar_one()
    conn.execute(
        text(
            """
            INSERT INTO ledger_splits (entry_id, category_id, amount)
            VALUES (:entry_id, :category_id, :amount)
            """
        ),
        {"entry_id": entry_id, "category_id": category_id, "amount": abs(amount)},
    )
    upsert_entry_embedding(conn, int(entry_id))
    return int(entry_id)


def _envelope(conn, account_id: int, category_id: int, assigned: Decimal, month: date) -> None:
    month_id = conn.execute(
        text(
            """
            INSERT INTO budget_months (account_id, month)
            VALUES (:account_id, :month)
            RETURNING id
            """
        ),
        {"account_id": account_id, "month": month},
    ).scalar_one()
    conn.execute(
        text(
            """
            INSERT INTO budget_envelopes (budget_month_id, category_id, assigned)
            VALUES (:month_id, :category_id, :assigned)
            """
        ),
        {"month_id": month_id, "category_id": category_id, "assigned": assigned},
    )


def _rule(conn, user_id: int, account_id: int, category_id: int, payee: str) -> None:
    conn.execute(
        text(
            """
            INSERT INTO category_rules (
                user_id, match_text, match_type, category_id, account_id, is_global, direction
            )
            VALUES (:user_id, :payee, 'equals', :category_id, :account_id, false, 'debit')
            """
        ),
        {
            "user_id": user_id,
            "payee": payee,
            "category_id": category_id,
            "account_id": account_id,
        },
    )


def _agent_headers(
    client: TestClient,
    account_ids: list[int],
    *,
    username: str,
) -> tuple[dict[str, str], int]:
    created = client.post(
        "/api/admin/users",
        headers=_admin_headers(client),
        json={
            "username": username,
            "email": f"{username}@example.com",
            "password": "EditorPassword123!",
            "role": "editor",
            "account_ids": account_ids,
        },
    )
    assert created.status_code == 200, created.text
    editor_id = int(created.json()["id"])
    issued = client.post(
        f"/api/admin/users/{editor_id}/agent-credential",
        headers=_admin_headers(client),
    )
    assert issued.status_code == 200, issued.text
    authed = client.post(
        "/api/agent/auth", json={"agent_secret": issued.json()["agent_secret"]}
    )
    assert authed.status_code == 200, authed.text
    return {"Authorization": f"Bearer {authed.json()['access_token']}"}, editor_id


def _rendered_hides(body: object, forbidden: tuple[str, ...]) -> None:
    rendered = json.dumps(body)
    for token in forbidden:
        assert token not in rendered


@pytest.mark.real_household_allow_list
def test_local_category_reads_return_household_history(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Allowlisted history, its reason, and the envelope remaining all come back.

    The explanation comes from a household rule. The suggestion and the
    remaining cents come from the household neighbour and its envelope.
    """
    monkeypatch.setenv("NMR_EMBEDDING_PROVIDER", "hash")
    monkeypatch.delenv("NMR_EMBEDDING_URL", raising=False)
    clear_cache()
    today = business_today()
    month_start = date(today.year, today.month, 1)
    with db.begin() as conn:
        household_id = _account_id(conn, HOUSEHOLD_ACCOUNT, business=False)
        category_id = _category_id(conn, HOUSEHOLD_CATEGORY)
        _neighbor(conn, household_id, category_id, HOUSEHOLD_PAYEE, HOUSEHOLD_AMOUNT)
        _envelope(conn, household_id, category_id, HOUSEHOLD_REMAINING, month_start)
    headers, editor_id = _agent_headers(
        client, [int(household_id)], username="fixture-household"
    )
    with db.begin() as conn:
        _rule(conn, editor_id, int(household_id), int(category_id), HOUSEHOLD_PAYEE)
    monkeypatch.setenv("NMR_HOUSEHOLD_ACCOUNT_IDS", str(household_id))
    clear_cache()

    suggested = client.post(
        "/api/rag/suggest",
        headers=headers,
        json={"payee": HOUSEHOLD_PAYEE, "amount": str(HOUSEHOLD_AMOUNT)},
    )
    assert suggested.status_code == 200, suggested.text
    suggest_body = suggested.json()
    assert suggest_body["category"] == HOUSEHOLD_CATEGORY
    assert suggest_body["suggestion"] == HOUSEHOLD_CATEGORY
    assert suggest_body["why"] == (
        f"Exact payee history on your accounts suggests {HOUSEHOLD_CATEGORY}."
    )
    assert suggest_body["reason"] == suggest_body["why"]

    explained = client.post(
        "/api/category-rules/explain",
        headers=headers,
        json={
            "payee": HOUSEHOLD_PAYEE,
            "amount": str(HOUSEHOLD_AMOUNT),
            "account_id": int(household_id),
        },
    )
    assert explained.status_code == 200, explained.text
    explain_body = explained.json()
    assert explain_body["category"] == HOUSEHOLD_CATEGORY
    assert HOUSEHOLD_CATEGORY in explain_body["explanation"]
    assert explain_body["rule_id"] is not None

    bind_household_limit(True)
    try:
        with db.connect() as conn:
            evidence = retrieve_evidence(
                conn, editor_id, HOUSEHOLD_PAYEE, HOUSEHOLD_AMOUNT
            )
            voted = suggest_category(
                evidence, HOUSEHOLD_PAYEE, HOUSEHOLD_AMOUNT, generate=None
            )
    finally:
        bind_household_limit(False)
        clear_cache()

    neighbors = [row for row in evidence if row.get("kind") == "neighbor"]
    remaining = [row for row in evidence if row.get("kind") == "remaining"]
    assert neighbors
    assert {row["category"] for row in neighbors} == {HOUSEHOLD_CATEGORY}
    assert {row["amount"] for row in neighbors} == {str(HOUSEHOLD_AMOUNT)}
    assert {row["account_id"] for row in neighbors} == {int(household_id)}
    assert remaining == [
        {
            "id": remaining[0]["id"],
            "kind": "remaining",
            "category": HOUSEHOLD_CATEGORY,
            "remaining": str(HOUSEHOLD_REMAINING),
        }
    ]
    assert voted["category"] == HOUSEHOLD_CATEGORY
    assert voted["reason"] == f"Prior {HOUSEHOLD_PAYEE} rows use {HOUSEHOLD_CATEGORY}."
    assert voted["evidence"] == evidence
    assert str(HOUSEHOLD_REMAINING) in json.dumps(voted)


@pytest.mark.real_household_allow_list
def test_local_category_reads_keep_household_rows_and_drop_business_rows(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The same payee on both books returns only the household side.

    Each filter is called on its own: lexical SQL, embedded final-row SQL,
    envelope SQL, category history, and the suggest HTTP path.
    """
    monkeypatch.setenv("NMR_EMBEDDING_PROVIDER", "hash")
    monkeypatch.delenv("NMR_EMBEDDING_URL", raising=False)
    clear_cache()
    today = business_today()
    month_start = date(today.year, today.month, 1)
    forbidden = (BUSINESS_CATEGORY, BUSINESS_ACCOUNT, "73.41", "418.27")
    with db.begin() as conn:
        household_id = _account_id(conn, HOUSEHOLD_ACCOUNT, business=False)
        business_id = _account_id(conn, BUSINESS_ACCOUNT, business=True)
        household_category_id = _category_id(conn, HOUSEHOLD_CATEGORY)
        business_category_id = _category_id(conn, BUSINESS_CATEGORY)
        _neighbor(conn, household_id, household_category_id, MIXED_PAYEE, HOUSEHOLD_AMOUNT)
        _neighbor(conn, business_id, business_category_id, MIXED_PAYEE, NEIGHBOR_AMOUNT)
        _envelope(
            conn, household_id, household_category_id, HOUSEHOLD_REMAINING, month_start
        )
        _envelope(conn, business_id, business_category_id, REMAINING, month_start)
    headers, editor_id = _agent_headers(
        client, [int(household_id), int(business_id)], username="fixture-mixed"
    )
    with db.begin() as conn:
        _rule(conn, editor_id, int(household_id), int(household_category_id), MIXED_PAYEE)
        _rule(conn, editor_id, int(business_id), int(business_category_id), MIXED_PAYEE)
    monkeypatch.setenv("NMR_HOUSEHOLD_ACCOUNT_IDS", str(household_id))
    clear_cache()

    suggested = client.post(
        "/api/rag/suggest",
        headers=headers,
        json={"payee": MIXED_PAYEE, "amount": str(HOUSEHOLD_AMOUNT)},
    )
    assert suggested.status_code == 200, suggested.text
    suggest_body = suggested.json()
    assert suggest_body["category"] == HOUSEHOLD_CATEGORY
    assert suggest_body["why"] == (
        f"Exact payee history on your accounts suggests {HOUSEHOLD_CATEGORY}."
    )
    _rendered_hides(suggest_body, forbidden)

    explained = client.post(
        "/api/category-rules/explain",
        headers=headers,
        json={
            "payee": MIXED_PAYEE,
            "amount": str(HOUSEHOLD_AMOUNT),
            "account_id": int(household_id),
        },
    )
    assert explained.status_code == 200, explained.text
    explain_body = explained.json()
    assert explain_body["category"] == HOUSEHOLD_CATEGORY
    assert HOUSEHOLD_CATEGORY in explain_body["explanation"]
    _rendered_hides(explain_body, forbidden)

    bind_household_limit(True)
    try:
        with db.connect() as conn:
            lexical = _lexical_evidence(
                conn, editor_id, MIXED_PAYEE, HOUSEHOLD_AMOUNT, 5
            )
            embedded = _embedded_evidence(
                conn, editor_id, MIXED_PAYEE, HOUSEHOLD_AMOUNT, 5
            )
            history = deterministic_category_suggestion(
                conn, editor_id, None, MIXED_PAYEE, HOUSEHOLD_AMOUNT
            )
            envelopes = _remaining_evidence(
                conn,
                editor_id,
                {HOUSEHOLD_CATEGORY, BUSINESS_CATEGORY},
                {int(household_id), int(business_id)},
                today,
            )
            evidence = retrieve_evidence(conn, editor_id, MIXED_PAYEE, HOUSEHOLD_AMOUNT)
            voted = suggest_category(evidence, MIXED_PAYEE, HOUSEHOLD_AMOUNT, generate=None)
            explained_direct = explain_category(
                conn, editor_id, MIXED_PAYEE, HOUSEHOLD_AMOUNT, int(household_id)
            )
    finally:
        bind_household_limit(False)
        clear_cache()

    def _only_household(rows: list[dict]) -> None:
        assert rows
        assert {row["category"] for row in rows} == {HOUSEHOLD_CATEGORY}
        assert {int(row["account_id"]) for row in rows} == {int(household_id)}
        _rendered_hides(rows, forbidden)

    _only_household(lexical)
    assert {row["amount"] for row in lexical} == {str(HOUSEHOLD_AMOUNT)}
    _only_household(embedded)
    assert {row["amount"] for row in embedded} == {str(HOUSEHOLD_AMOUNT)}
    assert history["category"] == HOUSEHOLD_CATEGORY
    assert history["why"] == (
        f"Exact payee history on your accounts suggests {HOUSEHOLD_CATEGORY}."
    )
    _rendered_hides(history, forbidden)
    assert envelopes == [
        {
            "id": envelopes[0]["id"],
            "kind": "remaining",
            "category": HOUSEHOLD_CATEGORY,
            "remaining": str(HOUSEHOLD_REMAINING),
        }
    ]
    _rendered_hides(envelopes, forbidden)
    neighbor_rows = [row for row in evidence if row.get("kind") == "neighbor"]
    remaining_rows = [row for row in evidence if row.get("kind") == "remaining"]
    _only_household(neighbor_rows)
    assert remaining_rows[0]["remaining"] == str(HOUSEHOLD_REMAINING)
    assert remaining_rows[0]["category"] == HOUSEHOLD_CATEGORY
    assert voted["category"] == HOUSEHOLD_CATEGORY
    assert voted["reason"] == f"Prior {MIXED_PAYEE} rows use {HOUSEHOLD_CATEGORY}."
    _rendered_hides(voted, forbidden)
    assert explained_direct["category"] == HOUSEHOLD_CATEGORY
    assert HOUSEHOLD_CATEGORY in explained_direct["explanation"]
    _rendered_hides(explained_direct, forbidden)
