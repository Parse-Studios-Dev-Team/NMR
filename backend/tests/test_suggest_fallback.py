"""RAG-off suggest_category falls back to rules, then same-account payee history.

NMR_RAG_GENERATE=off must not return a bare 503 once any history exists.
"""

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _seed_account(engine: Engine, name: str) -> int:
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
        admin_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        conn.execute(
            text("INSERT INTO user_accounts (user_id, account_id) VALUES (:user_id, :account_id)"),
            {"user_id": admin_id, "account_id": account_id},
        )
    return int(account_id)


def _categorized_row(
    client: TestClient,
    headers: dict[str, str],
    account_id: int,
    *,
    payee: str,
    amount: str,
    category: str,
    occurred_on: str = "2026-09-15",
) -> None:
    created = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": amount,
            "occurred_on": occurred_on,
            "payee": payee,
            "status": "cleared",
            "splits": [{"category": category, "amount": str(abs(float(amount)))}],
        },
    )
    assert created.status_code == 200, created.text


def _suggest(
    client: TestClient,
    headers: dict[str, str],
    *,
    account_id: int,
    payee: str,
    amount: str,
) -> dict:
    response = client.post(
        "/api/rag/suggest",
        headers=headers,
        json={"account_id": account_id, "payee": payee, "amount": amount},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert "suggestion" in body
    assert body.get("why")
    assert body.get("reason")
    assert body.get("wrote") is not True
    return body


def test_suggest_rag_off_uses_matching_category_rule(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    monkeypatch.setenv("NMR_RAG_GENERATE", "off")
    account_id = _seed_account(db, "Fake Shop Rules")
    headers = _admin_headers(client)
    _categorized_row(
        client,
        headers,
        account_id,
        payee="FAKE SUPPLIER",
        amount="-44.00",
        category="Dining",
    )
    rule = client.post(
        "/api/category-rules",
        headers=headers,
        json={
            "match_text": "FAKE SUPPLIER",
            "match_type": "contains",
            "category": "Shop Supplies",
            "direction": "debit",
            "account_id": account_id,
        },
    )
    assert rule.status_code == 200, rule.text

    body = _suggest(
        client,
        headers,
        account_id=account_id,
        payee="FAKE SUPPLIER #4",
        amount="-18.25",
    )
    assert body["suggestion"] == "Shop Supplies"
    assert body["category"] == "Shop Supplies"
    assert "rule" in body["why"].lower()


def test_suggest_rag_off_uses_normalized_payee_history_on_same_account(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    monkeypatch.setenv("NMR_RAG_GENERATE", "off")
    account_id = _seed_account(db, "Fake Shop History")
    headers = _admin_headers(client)
    _categorized_row(
        client,
        headers,
        account_id,
        payee="Fake Cafe #12",
        amount="-18.00",
        category="Dining",
    )

    body = _suggest(
        client,
        headers,
        account_id=account_id,
        payee="FAKE-CAFE",
        amount="-9.50",
    )
    assert body["suggestion"] == "Dining"
    assert body["category"] == "Dining"
    assert "history" in body["why"].lower()


def test_suggest_rag_off_no_evidence_is_200_null_with_reason(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    monkeypatch.setenv("NMR_RAG_GENERATE", "off")
    account_id = _seed_account(db, "Fake Shop Empty")
    headers = _admin_headers(client)
    _categorized_row(
        client,
        headers,
        account_id,
        payee="Cafe Rio Supplies",
        amount="-12.00",
        category="Dining",
    )

    body = _suggest(
        client,
        headers,
        account_id=account_id,
        payee="Cafe",
        amount="-4.00",
    )
    assert body["suggestion"] is None
    assert body["category"] is None
    assert isinstance(body["reason"], str) and body["reason"].strip()


def test_suggest_rag_off_chargeback_outflow_is_never_sales(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    monkeypatch.setenv("NMR_RAG_GENERATE", "off")
    account_id = _seed_account(db, "Fake Shop Chargebacks")
    headers = _admin_headers(client)
    rule = client.post(
        "/api/category-rules",
        headers=headers,
        json={
            "match_text": "square",
            "match_type": "contains",
            "category": "Sales",
            "direction": "any",
            "account_id": account_id,
        },
    )
    assert rule.status_code == 200, rule.text
    _categorized_row(
        client,
        headers,
        account_id,
        payee="Square",
        amount="200.00",
        category="Sales",
    )
    _categorized_row(
        client,
        headers,
        account_id,
        payee="SQUARE CHARGEBACK",
        amount="-30.00",
        category="Sales",
        occurred_on="2026-09-20",
    )

    body = _suggest(
        client,
        headers,
        account_id=account_id,
        payee="Square chargeback",
        amount="-40.00",
    )
    assert body["suggestion"] != "Sales"
    assert body["category"] != "Sales"


def test_suggest_rag_off_history_does_not_cross_accounts(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    monkeypatch.setenv("NMR_RAG_GENERATE", "off")
    source = _seed_account(db, "Fake Shop Source")
    other = _seed_account(db, "Fake Shop Other")
    headers = _admin_headers(client)
    _categorized_row(
        client,
        headers,
        source,
        payee="Fake Cafe #12",
        amount="-18.00",
        category="Dining",
    )

    body = _suggest(
        client,
        headers,
        account_id=other,
        payee="FAKE-CAFE",
        amount="-9.50",
    )
    assert body["suggestion"] is None
    assert body["category"] is None


def test_suggest_fallback_rejects_an_account_the_user_does_not_own(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    monkeypatch.setenv("NMR_RAG_GENERATE", "off")
    headers = _admin_headers(client)
    with db.begin() as conn:
        foreign = conn.execute(
            text(
                """
                INSERT INTO accounts (name, type, active)
                VALUES ('Someone Else', 'checking', true)
                RETURNING id
                """
            )
        ).scalar_one()
    response = client.post(
        "/api/rag/suggest",
        headers=headers,
        json={"account_id": int(foreign), "payee": "FAKE-CAFE", "amount": "-9.50"},
    )
    assert response.status_code == 403
