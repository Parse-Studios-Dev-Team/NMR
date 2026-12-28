"""Owner questions cover uncategorized rows that have no confident suggestion."""

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _account(db: Engine) -> int:
    with db.begin() as conn:
        account_id = conn.execute(
            text(
                """
                INSERT INTO accounts (name, type, active)
                VALUES ('FAKE QUESTION SHOP', 'checking', true)
                RETURNING id
                """
            )
        ).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO user_accounts (user_id, account_id)
                SELECT id, :account_id FROM users WHERE username = 'admin'
                """
            ),
            {"account_id": account_id},
        )
    return int(account_id)


def _insert_rows(db: Engine, account_id: int, rows: list[tuple[str, str]]) -> None:
    with db.begin() as conn:
        for payee, amount in rows:
            conn.execute(
                text(
                    """
                    INSERT INTO ledger_entries (
                        account_id, amount, occurred_on, posted_on, payee, status, source
                    )
                    VALUES (
                        :account_id, :amount, '2026-09-09', '2026-09-09', :payee, 'cleared', 'import'
                    )
                    """
                ),
                {"account_id": account_id, "amount": amount, "payee": payee},
            )


def _count(db: Engine, account_id: int) -> int:
    with db.connect() as conn:
        return int(
            conn.execute(
                text("SELECT COUNT(*) FROM ledger_entries WHERE account_id = :account_id"),
                {"account_id": account_id},
            ).scalar_one()
        )


def _splits(db: Engine, account_id: int) -> int:
    with db.connect() as conn:
        return int(
            conn.execute(
                text(
                    """
                    SELECT COUNT(*) FROM ledger_splits s
                    INNER JOIN ledger_entries e ON e.id = s.entry_id
                    WHERE e.account_id = :account_id
                    """
                ),
                {"account_id": account_id},
            ).scalar_one()
        )


def test_owner_questions_ask_uncategorized_rows_without_a_confident_suggestion(
    client: TestClient, db: Engine
) -> None:
    headers = _admin_headers(client)
    account_id = _account(db)
    _insert_rows(
        db,
        account_id,
        [
            ("NETFLIX.COM FAKE", "-22.99"),
            ("FAKEPAY PAYROLL", "-40.00"),
            ("SHELL OIL", "-48.12"),
            ("RACETRAC", "-31.40"),
            ("ZELLE TO FAKE FREELANCE DESIGNER", "-941.28"),
        ],
    )
    before = _count(db, account_id)
    response = client.get(
        f"/api/accounts/{account_id}/owner-questions",
        headers=headers,
        params={"month": "2026-09"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["writes"] == 0
    assert body["total_uncategorized"] == 5
    by_payee = {row["payee"]: row for row in body["questions"]}
    assert set(by_payee) == {
        "NETFLIX.COM FAKE",
        "FAKEPAY PAYROLL",
        "SHELL OIL",
        "RACETRAC",
        "ZELLE TO FAKE FREELANCE DESIGNER",
    }
    for row in body["questions"]:
        assert "?" in row["question"]
    designer = by_payee["ZELLE TO FAKE FREELANCE DESIGNER"]["question"].lower()
    assert "contractor" in designer
    assert "contractor" not in by_payee["SHELL OIL"]["question"].lower()
    assert "contractor" not in by_payee["NETFLIX.COM FAKE"]["question"].lower()
    assert _count(db, account_id) == before
    assert _splits(db, account_id) == 0


def test_owner_questions_skip_a_row_that_already_has_a_confident_suggestion(
    client: TestClient, db: Engine
) -> None:
    headers = _admin_headers(client)
    account_id = _account(db)
    created = client.post(
        "/api/category-rules",
        headers=headers,
        json={
            "match_text": "SHELL",
            "category": "Fuel",
            "direction": "debit",
            "account_id": account_id,
        },
    )
    assert created.status_code == 200, created.text
    _insert_rows(
        db,
        account_id,
        [("SHELL OIL", "-48.12"), ("RACETRAC", "-31.40")],
    )
    response = client.get(
        f"/api/accounts/{account_id}/owner-questions",
        headers=headers,
        params={"month": "2026-09"},
    )
    assert response.status_code == 200, response.text
    payees = [row["payee"] for row in response.json()["questions"]]
    assert payees == ["RACETRAC"]
    assert _splits(db, account_id) == 0


def test_another_accounts_rules_do_not_suppress_questions_or_suggestions(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    monkeypatch.setenv("NMR_RAG_GENERATE", "off")
    headers = _admin_headers(client)
    account_a = _account(db)
    account_b = _account(db)
    for match_text, category in (
        ("SHELL", "Fuel"),
        ("NETFLIX", "Subscriptions"),
        ("RACETRAC", "Fuel"),
    ):
        created = client.post(
            "/api/category-rules",
            headers=headers,
            json={
                "match_text": match_text,
                "category": category,
                "direction": "debit",
                "account_id": account_b,
            },
        )
        assert created.status_code == 200, created.text
    _insert_rows(
        db,
        account_a,
        [
            ("SHELL OIL", "-48.12"),
            ("NETFLIX.COM FAKE", "-22.99"),
            ("RACETRAC", "-31.40"),
            ("PUBLIX FAKE", "-64.10"),
        ],
    )
    questions = client.get(
        f"/api/accounts/{account_a}/owner-questions",
        headers=headers,
        params={"month": "2026-09"},
    )
    assert questions.status_code == 200, questions.text
    asked = {row["payee"] for row in questions.json()["questions"]}
    assert asked == {"SHELL OIL", "NETFLIX.COM FAKE", "RACETRAC", "PUBLIX FAKE"}

    suggested = client.post(
        "/api/rag/suggest",
        headers=headers,
        json={"account_id": account_a, "payee": "SHELL OIL", "amount": "-48.12"},
    )
    assert suggested.status_code == 200, suggested.text
    body = suggested.json()
    assert body.get("suggestion") is None
    assert body.get("category") is None
    assert "Fuel" not in str(body.get("why") or "")

    global_rule = client.post(
        "/api/category-rules",
        headers=headers,
        json={"match_text": "SHELL", "category": "Fuel", "direction": "debit", "is_global": True},
    )
    assert global_rule.status_code == 200, global_rule.text
    after_global = client.get(
        f"/api/accounts/{account_a}/owner-questions",
        headers=headers,
        params={"month": "2026-09"},
    )
    assert after_global.status_code == 200, after_global.text
    still_asked = {row["payee"] for row in after_global.json()["questions"]}
    assert "SHELL OIL" not in still_asked
    assert {"NETFLIX.COM FAKE", "RACETRAC", "PUBLIX FAKE"} <= still_asked
    cited = client.post(
        "/api/rag/suggest",
        headers=headers,
        json={"account_id": account_a, "payee": "SHELL OIL", "amount": "-48.12"},
    )
    assert cited.status_code == 200, cited.text
    assert cited.json()["suggestion"] == "Fuel"
