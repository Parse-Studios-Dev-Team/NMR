"""NMR-287 / NMR-298: offline full RAG — citation contract, remaining evidence, no write."""

from datetime import date
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.domain.balance import business_today
from app.domain.rag import grounded_response, retrieve_evidence, suggest_category
from tests.test_envelopes import _assign, _envelopes, _income, _seed_account


def _prior_month_start(today: date) -> str:
    if today.month == 1:
        return date(today.year - 1, 12, 1).isoformat()
    return date(today.year, today.month - 1, 1).isoformat()


def test_grounded_response_rejects_citation_not_in_evidence() -> None:
    evidence = [
        {"id": 10, "payee": "Wawa", "amount": "-4.50", "category": "Nicotine"},
    ]
    generated = {
        "category": "Nicotine",
        "reason": "Looks like nicotine.",
        "citation_ids": [10, 99],
    }
    result = grounded_response(evidence, generated)
    assert result["ok"] is False
    assert result["category"] is None


def test_grounded_response_accepts_subset_and_keeps_reason() -> None:
    evidence = [
        {"id": 10, "payee": "Wawa", "amount": "-4.50", "category": "Nicotine"},
        {"id": 11, "payee": "Wawa", "amount": "-18.00", "category": "Dining"},
    ]
    generated = {
        "category": "Nicotine",
        "reason": "Small Wawa matches the nicotine cluster.",
        "citation_ids": [10],
    }
    result = grounded_response(evidence, generated)
    assert result["ok"] is True
    assert result["category"] == "Nicotine"
    assert result["citation_ids"] == [10]
    assert "nicotine" in result["reason"].lower()


def test_empty_evidence_is_unknown() -> None:
    result = grounded_response([], {"category": "Dining", "reason": "guess", "citation_ids": []})
    assert result["ok"] is False
    assert result["category"] is None
    assert result["reason"] == "unknown"


def test_grounded_response_rejects_invented_category() -> None:
    evidence = [
        {"id": 10, "payee": "Publix", "amount": "-17.48", "category": "Groceries", "kind": "neighbor"},
        {"id": 5, "kind": "remaining", "category": "Groceries", "remaining": "212.00"},
    ]
    generated = {
        "category": "Travel",
        "reason": "Groceries remaining so this must be a trip.",
        "citation_ids": [10, 5],
    }
    result = grounded_response(evidence, generated)
    assert result["category"] != "Travel"
    assert result["ok"] is False
    assert result["category"] is None


def test_grounded_response_accepts_remaining_citation() -> None:
    evidence = [
        {"id": 10, "payee": "Publix", "amount": "-17.48", "category": "Groceries", "kind": "neighbor"},
        {"id": 5, "kind": "remaining", "category": "Groceries", "remaining": "212.00"},
    ]
    generated = {
        "category": "Groceries",
        "reason": "Publix neighbors; Groceries remaining $212.",
        "citation_ids": [10, 5],
    }
    result = grounded_response(evidence, generated)
    assert result["ok"] is True
    assert result["category"] == "Groceries"
    assert result["citation_ids"] == [10, 5]


def test_retrieve_is_user_scoped(db: Engine) -> None:
    with db.begin() as conn:
        mine = conn.execute(
            text("INSERT INTO accounts (name, type, active) VALUES ('Mine', 'checking', true) RETURNING id")
        ).scalar_one()
        theirs = conn.execute(
            text("INSERT INTO accounts (name, type, active) VALUES ('Theirs', 'checking', true) RETURNING id")
        ).scalar_one()
        admin = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        conn.execute(
            text("INSERT INTO user_accounts (user_id, account_id) VALUES (:u, :a)"),
            {"u": admin, "a": mine},
        )
        cat = conn.execute(
            text("INSERT INTO categories (name, archived) VALUES ('Groceries', false) RETURNING id")
        ).scalar_one()
        for account_id, payee in ((mine, "Publix mine"), (theirs, "Publix theirs")):
            entry = conn.execute(
                text(
                    """
                    INSERT INTO ledger_entries (account_id, amount, occurred_on, payee, status, source)
                    VALUES (:account_id, -17.48, '2026-08-30', :payee, 'cleared', 'manual')
                    RETURNING id
                    """
                ),
                {"account_id": account_id, "payee": payee},
            ).scalar_one()
            conn.execute(
                text(
                    "INSERT INTO ledger_splits (entry_id, category_id, amount) VALUES (:e, :c, 17.48)"
                ),
                {"e": entry, "c": cat},
            )
        evidence = retrieve_evidence(conn, admin, "Publix", Decimal("-17.48"))
    payees = {row["payee"] for row in evidence}
    assert "Publix mine" in payees
    assert "Publix theirs" not in payees


def test_suggest_fails_instead_of_falling_back_when_generator_missing() -> None:
    import pytest

    from app.domain.rag import RagUnavailable

    evidence = [
        {"id": 10, "payee": "Publix", "amount": "-17.48", "category": "Groceries"},
    ]
    with pytest.raises(RagUnavailable):
        suggest_category(
            evidence,
            payee="Publix",
            amount=Decimal("-17.48"),
            generate=lambda **_kwargs: None,
        )


def test_lexical_hint_is_explicitly_labelled() -> None:
    evidence = [
        {"id": 10, "payee": "Publix", "amount": "-17.48", "category": "Groceries"},
    ]
    result = suggest_category(evidence, payee="Publix", amount=Decimal("-17.48"), generate=None)
    assert result["rag_path"] == "lexical"
    assert result["model_available"] is False


def test_suggest_endpoint_returns_null_when_rag_down(db: Engine, monkeypatch) -> None:
    from app.routers import rag as rag_router

    monkeypatch.setattr(rag_router, "default_generate", lambda **_k: None)
    monkeypatch.setattr(
        rag_router,
        "retrieve_evidence",
        lambda *_a, **_k: [{"id": 10, "payee": "Publix", "amount": "-17.48", "category": "Groceries"}],
    )
    with db.connect() as conn:
        admin = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        result = rag_router.post_suggest(
            rag_router.SuggestIn(payee="Publix", amount="-17.48"),
            current_user={"id": int(admin)},
            db=conn,
        )
    assert result["suggestion"] is None
    assert result["category"] is None
    assert result["reason"]
    assert result["why"]
    assert result.get("wrote") is not True


def test_exact_payee_match_prefers_dining_over_entertainment_neighbors() -> None:
    evidence = [
        {"id": 1, "payee": "Starbucks", "amount": "-6.45", "category": "Dining", "kind": "neighbor"},
        {"id": 2, "payee": "Netflix", "amount": "-15.49", "category": "Entertainment", "kind": "neighbor"},
        {"id": 3, "payee": "Netflix", "amount": "-15.49", "category": "Entertainment", "kind": "neighbor"},
    ]
    voted = suggest_category(
        evidence,
        payee="STARBUCKS",
        amount=Decimal("-6.45"),
        generate=None,
    )
    assert voted["ok"] is True
    assert voted["category"] == "Dining"
    assert voted["citation_ids"] == [1]

    overridden = suggest_category(
        evidence,
        payee="Starbucks",
        amount=Decimal("-6.45"),
        generate=lambda **_kwargs: {
            "category": "Entertainment",
            "reason": "Amount looks like Netflix.",
            "citation_ids": [2, 3],
        },
    )
    assert overridden["category"] == "Dining"
    assert overridden["citation_ids"] == [1]
    assert overridden["model_available"] is False


def test_suggest_with_remaining_evidence_does_not_write() -> None:
    evidence = [
        {"id": 10, "payee": "Publix", "amount": "-17.48", "category": "Groceries", "kind": "neighbor"},
        {"id": 5, "kind": "remaining", "category": "Groceries", "remaining": "212.00"},
    ]
    result = suggest_category(
        evidence,
        payee="Publix Super Market",
        amount=Decimal("-21.00"),
        generate=lambda **_kwargs: {
            "category": "Groceries",
            "reason": "Publix neighbors; Groceries remaining $212.",
            "citation_ids": [10, 5],
        },
    )
    assert result["ok"] is True
    assert result["wrote"] is False
    assert result["category"] == "Groceries"
    assert 5 in result["citation_ids"]


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _seed_owned_account(conn, *, payee: str, amount: str, category: str, username: str = "admin") -> int:
    account_id = conn.execute(
        text("INSERT INTO accounts (name, type, active) VALUES (:n, 'checking', true) RETURNING id"),
        {"n": payee},
    ).scalar_one()
    user_id = conn.execute(text("SELECT id FROM users WHERE username = :u"), {"u": username}).scalar_one()
    conn.execute(
        text("INSERT INTO user_accounts (user_id, account_id) VALUES (:u, :a)"),
        {"u": user_id, "a": account_id},
    )
    cat = conn.execute(text("SELECT id FROM categories WHERE name = :c"), {"c": category}).scalar()
    if cat is None:
        cat = conn.execute(
            text("INSERT INTO categories (name, archived) VALUES (:c, false) RETURNING id"),
            {"c": category},
        ).scalar_one()
    entry_id = conn.execute(
        text(
            """
            INSERT INTO ledger_entries (account_id, amount, occurred_on, payee, status, source)
            VALUES (:account_id, :amount, '2026-08-30', :payee, 'cleared', 'manual')
            RETURNING id
            """
        ),
        {"account_id": account_id, "payee": payee, "amount": amount},
    ).scalar_one()
    conn.execute(
        text("INSERT INTO ledger_splits (entry_id, category_id, amount) VALUES (:e, :c, :amt)"),
        {"e": entry_id, "c": cat, "amt": abs(float(amount))},
    )
    return int(entry_id)


def test_retrieve_ranks_embedded_neighbours_over_unrelated_payee(db: Engine) -> None:
    from app.domain.embeddings import upsert_entry_embedding

    with db.begin() as conn:
        admin = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        publix = _seed_owned_account(conn, payee="Publix #142", amount="-17.48", category="Groceries")
        _seed_owned_account(conn, payee="Tesla Supercharger", amount="-5.26", category="Vehicle")
        upsert_entry_embedding(conn, publix)
        upsert_entry_embedding(conn, conn.execute(text("SELECT MAX(id) FROM ledger_entries")).scalar_one())
        evidence = retrieve_evidence(conn, admin, "Publix Super Market", Decimal("-21.00"))
    assert evidence
    assert evidence[0]["category"] == "Groceries"
    assert "Publix" in evidence[0]["payee"]


def _stub_model(monkeypatch) -> None:
    """RAG is mandatory over HTTP; stand in for Ollama with a grounded stub."""

    def fake(*, evidence, payee, amount, **_k):
        neighbors = [r for r in evidence if r.get("kind") != "remaining" and r.get("category")]
        if not neighbors:
            return None
        category = str(neighbors[0]["category"])
        return {
            "category": category,
            "reason": f"Cited rows use {category}.",
            "citation_ids": [int(r["id"]) for r in evidence],
        }

    monkeypatch.setattr("app.routers.rag.default_generate", fake)



def test_suggest_exact_starbucks_payee_is_dining_not_entertainment(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _stub_model(monkeypatch)
    from app.domain.embeddings import upsert_entry_embedding

    headers = _admin_headers(client)
    with db.begin() as conn:
        starbucks = _seed_owned_account(conn, payee="Starbucks", amount="-18.65", category="Dining")
        entertainment = [
            _seed_owned_account(conn, payee="Netflix", amount="-6.45", category="Entertainment")
            for _ in range(5)
        ]
        for entry_id in (starbucks, *entertainment):
            upsert_entry_embedding(conn, entry_id)
    response = client.post(
        "/api/rag/suggest",
        headers=headers,
        json={"payee": "STARBUCKS", "amount": "-6.45"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is True
    assert body["category"] == "Dining"
    neighbors = [row for row in body["evidence"] if row.get("kind") == "neighbor"]
    assert neighbors
    assert neighbors[0]["payee"] == "Starbucks"
    assert all(row["payee"].casefold() == "starbucks" for row in neighbors)
    assert starbucks in body["citation_ids"]


def test_confirm_writes_split_and_mints_equals_rule(client: TestClient, db: Engine) -> None:
    headers = _admin_headers(client)
    with db.begin() as conn:
        account_id = conn.execute(
            text("INSERT INTO accounts (name, type, active) VALUES ('Checking', 'checking', true) RETURNING id")
        ).scalar_one()
        admin = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        conn.execute(
            text("INSERT INTO user_accounts (user_id, account_id) VALUES (:u, :a)"),
            {"u": admin, "a": account_id},
        )
        entry_id = conn.execute(
            text(
                """
                INSERT INTO ledger_entries (account_id, amount, occurred_on, payee, status, source)
                VALUES (:account_id, -8.50, '2026-09-01', 'Head West 2', 'cleared', 'manual')
                RETURNING id
                """
            ),
            {"account_id": account_id},
        ).scalar_one()
    response = client.post(
        "/api/rag/confirm",
        headers=headers,
        json={"entry_id": entry_id, "category": "Nicotine", "mint_rule": True},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["wrote"] is True
    assert body["entry"]["splits"][0]["category"] == "Nicotine"
    assert body["rule"]["match_text"] == "Head West 2"
    assert body["rule"]["match_type"] == "equals"
    assert body["rule"]["category"] == "Nicotine"
    listed = client.get("/api/ledger", headers=headers, params={"account_id": account_id})
    row = next(item for item in listed.json()["entries"] if item["id"] == entry_id)
    assert row["splits"][0]["category"] == "Nicotine"


def test_confirm_is_user_scoped(client: TestClient, db: Engine) -> None:
    headers = _admin_headers(client)
    with db.begin() as conn:
        account_id = conn.execute(
            text("INSERT INTO accounts (name, type, active) VALUES ('Theirs', 'checking', true) RETURNING id")
        ).scalar_one()
        entry_id = conn.execute(
            text(
                """
                INSERT INTO ledger_entries (account_id, amount, occurred_on, payee, status, source)
                VALUES (:account_id, -3.00, '2026-09-01', 'Wawa', 'cleared', 'manual')
                RETURNING id
                """
            ),
            {"account_id": account_id},
        ).scalar_one()
    response = client.post(
        "/api/rag/confirm",
        headers=headers,
        json={"entry_id": entry_id, "category": "Dining"},
    )
    assert response.status_code == 404


def test_uncategorized_debt_min_suggests_debt_payment_not_housing(
    client: TestClient, db: Engine
) -> None:
    headers = _admin_headers(client)
    with db.begin() as conn:
        admin = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        labeled = _seed_owned_account(conn, payee="Rent", amount="-1650.00", category="Housing")
        account_id = conn.execute(
            text("SELECT account_id FROM ledger_entries WHERE id = :id"),
            {"id": labeled},
        ).scalar_one()
        debt_id = conn.execute(
            text(
                """
                INSERT INTO debts (
                    name, type, current_balance, original_balance, apr, minimum_payment, due_day, status
                )
                VALUES ('Student loan', 'student', 6400.00, 6400.00, 4.50, 85.00, 22, 'active')
                RETURNING id
                """
            )
        ).scalar_one()
        conn.execute(
            text("INSERT INTO user_debts (user_id, debt_id) VALUES (:u, :d)"),
            {"u": admin, "d": debt_id},
        )
        new_id = conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source, debt_id
                )
                VALUES (:account_id, -85.00, '2026-09-22', 'Student loan', 'planned', 'manual', :debt_id)
                RETURNING id
                """
            ),
            {"account_id": account_id, "debt_id": debt_id},
        ).scalar_one()
    listed = client.get("/api/ledger", headers=headers, params={"account_id": account_id})
    assert listed.status_code == 200, listed.text
    row = next(item for item in listed.json()["entries"] if item["id"] == new_id)
    assert row["splits"] == []
    assert row["suggestion"]["ok"] is True
    assert row["suggestion"]["category"] == "Debt"
    assert row["suggestion"]["category"] != "Housing"


def test_ledger_list_includes_suggestion_for_uncategorized(client: TestClient, db: Engine) -> None:
    from app.domain.embeddings import upsert_entry_embedding

    headers = _admin_headers(client)
    with db.begin() as conn:
        admin = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        labeled = _seed_owned_account(conn, payee="Publix", amount="-17.48", category="Groceries")
        upsert_entry_embedding(conn, labeled)
        account_id = conn.execute(text("SELECT account_id FROM ledger_entries WHERE id = :id"), {"id": labeled}).scalar_one()
        new_id = conn.execute(
            text(
                """
                INSERT INTO ledger_entries (account_id, amount, occurred_on, payee, status, source)
                VALUES (:account_id, -22.10, '2026-09-02', 'Publix #99', 'cleared', 'manual')
                RETURNING id
                """
            ),
            {"account_id": account_id},
        ).scalar_one()
    listed = client.get("/api/ledger", headers=headers, params={"account_id": account_id})
    assert listed.status_code == 200, listed.text
    row = next(item for item in listed.json()["entries"] if item["id"] == new_id)
    assert row["splits"] == []
    assert row["suggestion"]["ok"] is True
    assert row["suggestion"]["category"] == "Groceries"
    assert row["suggestion"]["wrote"] is False


def test_rag_suggest_http_does_not_write(client: TestClient, db: Engine) -> None:
    with db.begin() as conn:
        before = conn.execute(text("SELECT COUNT(*) FROM ledger_entries")).scalar_one()
    response = client.post(
        "/api/rag/suggest",
        headers=_admin_headers(client),
        json={"payee": "Head West 2", "amount": "-31.36"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert "category" in body
    assert "citation_ids" in body
    assert body.get("wrote") is not True
    with db.connect() as conn:
        after = conn.execute(text("SELECT COUNT(*) FROM ledger_entries")).scalar_one()
    assert after == before


def _current_envelope_id(db: Engine, account_id: int, month: str, category: str) -> int:
    with db.connect() as conn:
        return int(
            conn.execute(
                text(
                    """
                    SELECT e.id
                    FROM budget_envelopes e
                    INNER JOIN budget_months m ON m.id = e.budget_month_id
                    INNER JOIN categories c ON c.id = e.category_id
                    WHERE m.account_id = :account_id
                      AND m.month = CAST(:month AS date)
                      AND c.name = :category
                    """
                ),
                {"account_id": account_id, "month": f"{month}-01", "category": category},
            ).scalar_one()
        )


def _current_assigned(db: Engine, account_id: int, month: str, category: str) -> Decimal:
    with db.connect() as conn:
        value = conn.execute(
            text(
                """
                SELECT e.assigned
                FROM budget_envelopes e
                INNER JOIN budget_months m ON m.id = e.budget_month_id
                INNER JOIN categories c ON c.id = e.category_id
                WHERE m.account_id = :account_id
                  AND m.month = CAST(:month AS date)
                  AND c.name = :category
                """
            ),
            {"account_id": account_id, "month": f"{month}-01", "category": category},
        ).scalar_one()
    return Decimal(str(value))


def test_retrieve_includes_current_envelope_remaining(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    today = business_today()
    month = today.strftime("%Y-%m")
    occurred = today.isoformat()
    prior = _prior_month_start(today)
    _income(client, headers, account_id, occurred)
    _assign(client, headers, account_id, month, "800.00")
    spent = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "-588.00",
            "occurred_on": occurred,
            "payee": "Costco",
            "status": "cleared",
            "splits": [{"category": "Groceries", "amount": "588.00"}],
        },
    )
    assert spent.status_code == 200, spent.text
    neighbor = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "-17.48",
            "occurred_on": prior,
            "payee": "Publix",
            "status": "cleared",
            "splits": [{"category": "Groceries", "amount": "17.48"}],
        },
    )
    assert neighbor.status_code == 200, neighbor.text
    envelope_id = _current_envelope_id(db, account_id, month, "Groceries")

    with db.connect() as conn:
        admin = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        evidence = retrieve_evidence(conn, admin, "Publix", Decimal("-21.00"))

    assert any(row.get("payee") == "Publix" for row in evidence)
    remaining_rows = [row for row in evidence if row.get("kind") == "remaining"]
    groceries = next(row for row in remaining_rows if row["category"] == "Groceries")
    assert groceries["id"] == envelope_id
    assert groceries["remaining"] == "212.00"
    assert groceries["category"] == "Groceries"


def test_suggest_http_cites_remaining_and_does_not_change_assigned(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _stub_model(monkeypatch)
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    today = business_today()
    month = today.strftime("%Y-%m")
    occurred = today.isoformat()
    prior = _prior_month_start(today)
    _income(client, headers, account_id, occurred)
    _assign(client, headers, account_id, month, "800.00")
    spent = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "-588.00",
            "occurred_on": occurred,
            "payee": "Costco",
            "status": "cleared",
            "splits": [{"category": "Groceries", "amount": "588.00"}],
        },
    )
    assert spent.status_code == 200, spent.text
    neighbor = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "-17.48",
            "occurred_on": prior,
            "payee": "Publix",
            "status": "cleared",
            "splits": [{"category": "Groceries", "amount": "17.48"}],
        },
    )
    assert neighbor.status_code == 200, neighbor.text
    before_assigned = _current_assigned(db, account_id, month, "Groceries")
    envelope_id = _current_envelope_id(db, account_id, month, "Groceries")
    with db.begin() as conn:
        before_history = conn.execute(
            text("SELECT COUNT(*) FROM budget_envelope_assignment_history")
        ).scalar_one()

    response = client.post(
        "/api/rag/suggest",
        headers=headers,
        json={"payee": "Publix Super Market", "amount": "-21.00"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["wrote"] is False
    remaining_rows = [row for row in body["evidence"] if row.get("kind") == "remaining"]
    groceries = next(row for row in remaining_rows if row["category"] == "Groceries")
    assert groceries["id"] == envelope_id
    assert groceries["remaining"] == "212.00"
    assert envelope_id in {row["id"] for row in body["evidence"]}

    month_after = _envelopes(client, headers, account_id, month)
    assigned = next(row for row in month_after["envelopes"] if row["category"] == "Groceries")
    assert Decimal(str(assigned["assigned"])) == Decimal("800.00")
    assert Decimal(str(assigned["assigned"])) == before_assigned
    with db.connect() as conn:
        after_history = conn.execute(
            text("SELECT COUNT(*) FROM budget_envelope_assignment_history")
        ).scalar_one()
    assert after_history == before_history


def test_rag_categorize_http_does_not_write(client: TestClient, db: Engine) -> None:
    counts = "SELECT (SELECT COUNT(*) FROM ledger_entries), (SELECT COUNT(*) FROM ledger_splits)"
    with db.begin() as conn:
        before = tuple(conn.execute(text(counts)).one())
    response = client.post(
        "/api/rag/categorize?use_model=false",
        headers=_admin_headers(client),
        json=[{"id": "f1", "date": "2026-10-20", "payee": "Head West 2", "memo": "acct 123456789012",
               "amount": "-31.36"}],
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["wrote"] is False and body["results"][0]["id"] == "f1"
    assert "123456789012" not in response.text and "31.36" not in response.text
    with db.connect() as conn:
        after = tuple(conn.execute(text(counts)).one())
    assert after == before
