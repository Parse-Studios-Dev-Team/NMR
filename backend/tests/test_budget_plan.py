"""NMR-297: suggest a month from assignment history. Suggest never writes."""

from datetime import date, datetime, timezone
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.auth.password import hash_password
from app.domain.budget_plan import copy_last_assigned, grounded_month_plan, suggest_month_plan
from tests.test_envelopes import _admin_headers, _assign, _envelopes, _income, _seed_account


def test_empty_evidence_is_no_plan() -> None:
    result = grounded_month_plan([], {"reason": "guess", "plan": [{"category": "Groceries", "assigned": "800.00", "citation_ids": [1]}]})
    assert result["ok"] is False
    assert result["plan"] == []
    assert result["citation_ids"] == []
    assert result["reason"] == "unknown"


def test_copy_last_assigned_cites_envelope_ids_when_history_empty() -> None:
    evidence = [
        {
            "id": 10,
            "kind": "envelope",
            "envelope_id": 10,
            "category": "Groceries",
            "previous_assigned": "0.00",
            "new_assigned": "1400.00",
            "month": "2026-08",
        },
        {
            "id": 11,
            "kind": "envelope",
            "envelope_id": 11,
            "category": "Dining",
            "previous_assigned": "0.00",
            "new_assigned": "200.00",
            "month": "2026-08",
        },
    ]
    plan = copy_last_assigned(evidence)
    by_category = {row["category"]: row for row in plan}
    assert Decimal(by_category["Groceries"]["assigned"]) == Decimal("1400.00")
    assert by_category["Groceries"]["citation_ids"] == [10]
    assert Decimal(by_category["Dining"]["assigned"]) == Decimal("200.00")
    assert by_category["Dining"]["citation_ids"] == [11]


def test_copy_last_assigned_uses_latest_revision() -> None:
    evidence = [
        {
            "id": 1,
            "kind": "history",
            "envelope_id": 10,
            "category": "Groceries",
            "previous_assigned": "0.00",
            "new_assigned": "800.00",
            "month": "2026-08",
        },
        {
            "id": 2,
            "kind": "history",
            "envelope_id": 10,
            "category": "Groceries",
            "previous_assigned": "800.00",
            "new_assigned": "1400.00",
            "month": "2026-08",
        },
        {
            "id": 3,
            "kind": "history",
            "envelope_id": 11,
            "category": "Dining",
            "previous_assigned": "0.00",
            "new_assigned": "200.00",
            "month": "2026-08",
        },
    ]
    plan = copy_last_assigned(evidence)
    by_category = {row["category"]: row for row in plan}
    assert Decimal(by_category["Groceries"]["assigned"]) == Decimal("1400.00")
    assert by_category["Groceries"]["citation_ids"] == [2]
    assert Decimal(by_category["Dining"]["assigned"]) == Decimal("200.00")
    assert by_category["Dining"]["citation_ids"] == [3]


def test_grounded_plan_rejects_invented_totals_and_copies_last() -> None:
    evidence = [
        {
            "id": 2,
            "kind": "history",
            "envelope_id": 10,
            "category": "Groceries",
            "previous_assigned": "800.00",
            "new_assigned": "1400.00",
            "month": "2026-08",
        },
    ]
    result = grounded_month_plan(
        evidence,
        {
            "reason": "Raise groceries again.",
            "plan": [{"category": "Groceries", "assigned": "2200.00", "citation_ids": [2]}],
        },
    )
    assert result["ok"] is True
    assert result["plan"][0]["assigned"] == "1400.00"
    assert result["plan"][0]["citation_ids"] == [2]
    assert "2200" not in result["plan"][0]["assigned"]


def test_grounded_plan_rejects_citation_not_in_evidence() -> None:
    evidence = [
        {
            "id": 2,
            "kind": "history",
            "envelope_id": 10,
            "category": "Groceries",
            "previous_assigned": "800.00",
            "new_assigned": "1400.00",
            "month": "2026-08",
        },
    ]
    result = grounded_month_plan(
        evidence,
        {
            "reason": "Cited a missing row.",
            "plan": [{"category": "Groceries", "assigned": "1400.00", "citation_ids": [2, 99]}],
        },
    )
    assert result["plan"][0]["citation_ids"] == [2]
    assert 99 not in result["citation_ids"]


def test_grounded_plan_rejects_rta_in_generated_reason() -> None:
    evidence = [
        {
            "id": 2,
            "kind": "history",
            "envelope_id": 10,
            "category": "Groceries",
            "previous_assigned": "800.00",
            "new_assigned": "1400.00",
            "month": "2026-08",
        },
    ]
    result = grounded_month_plan(
        evidence,
        {
            "reason": "Leave 200 ready to assign after groceries.",
            "plan": [{"category": "Groceries", "assigned": "1400.00", "citation_ids": [2]}],
        },
    )
    assert "ready to assign" not in result["reason"].lower()
    assert "available" not in result["reason"].lower()
    assert "projected" not in result["reason"].lower()
    assert result["plan"][0]["assigned"] == "1400.00"


def test_suggest_degrades_when_generator_missing() -> None:
    evidence = [
        {
            "id": 2,
            "kind": "history",
            "envelope_id": 10,
            "category": "Groceries",
            "previous_assigned": "800.00",
            "new_assigned": "1400.00",
            "month": "2026-08",
        },
    ]
    result = suggest_month_plan(evidence, generate=lambda **_kwargs: None)
    assert result["model_available"] is False
    assert result["ok"] is True
    assert result["wrote"] is False
    assert result["plan"][0]["category"] == "Groceries"
    assert result["plan"][0]["assigned"] == "1400.00"
    assert result["plan"][0]["citation_ids"] == [2]


def test_suggest_uses_grounded_generator_plan() -> None:
    evidence = [
        {
            "id": 1,
            "kind": "history",
            "envelope_id": 10,
            "category": "Groceries",
            "previous_assigned": "0.00",
            "new_assigned": "800.00",
            "month": "2026-08",
        },
        {
            "id": 2,
            "kind": "history",
            "envelope_id": 10,
            "category": "Groceries",
            "previous_assigned": "800.00",
            "new_assigned": "1400.00",
            "month": "2026-08",
        },
    ]
    generated = {
        "reason": "Keep the mid-month Groceries revision.",
        "plan": [{"category": "Groceries", "assigned": "1400.00", "citation_ids": [2]}],
    }
    result = suggest_month_plan(evidence, generate=lambda **_kwargs: generated)
    assert result["model_available"] is True
    assert result["ok"] is True
    assert result["wrote"] is False
    assert result["reason"] == "Keep the mid-month Groceries revision."
    assert result["citation_ids"] == [2]


def _history_count(db: Engine, account_id: int) -> int:
    with db.connect() as conn:
        return int(
            conn.execute(
                text("SELECT COUNT(*) FROM budget_envelope_assignment_history WHERE account_id = :account_id"),
                {"account_id": account_id},
            ).scalar_one()
        )


def test_suggest_month_http_copies_last_assigned_and_cites_history(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income(client, headers, account_id, "2026-08-01")
    _assign(client, headers, account_id, "2026-08", "800.00")
    _assign(client, headers, account_id, "2026-08", "1400.00")
    dining = client.put(
        "/api/envelopes",
        headers=headers,
        json={"account_id": account_id, "month": "2026-08", "category": "Dining", "assigned": "200.00"},
    )
    assert dining.status_code == 200, dining.text

    history = client.get(
        "/api/envelopes/history",
        headers=headers,
        params={"account_id": account_id, "month": "2026-08", "category": "Groceries"},
    ).json()["history"]
    latest_groceries = history[-1]["id"]

    before_history = _history_count(db, account_id)
    target_before = _envelopes(client, headers, account_id, "2026-09")
    assert target_before["envelopes"] == []

    response = client.post(
        "/api/rag/suggest-month",
        headers=headers,
        json={"account_id": account_id, "month": "2026-09"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["wrote"] is False
    assert body["ok"] is True
    assert body["source_month"] == "2026-08"
    assert body["target_month"] == "2026-09"
    groceries = next(row for row in body["plan"] if row["category"] == "Groceries")
    assert Decimal(str(groceries["assigned"])) == Decimal("1400.00")
    assert groceries["citation_ids"] == [latest_groceries]
    assert latest_groceries in body["citation_ids"]
    evidence_ids = {row["id"] for row in body["evidence"]}
    assert evidence_ids.issuperset(set(body["citation_ids"]))
    assert all(row["kind"] == "history" for row in body["evidence"])
    assert any(row.get("envelope_id") for row in body["evidence"])

    target_after = _envelopes(client, headers, account_id, "2026-09")
    assert target_after["envelopes"] == []
    assert _history_count(db, account_id) == before_history


def _seed_imported_envelopes(db: Engine, account_id: int, month: str, assignments: dict[str, str]) -> dict[str, int]:
    """V1 migrate writes envelopes and imprints, not assignment history."""
    month_start = date.fromisoformat(f"{month}-01")
    envelope_ids: dict[str, int] = {}
    with db.begin() as conn:
        month_id = conn.execute(
            text(
                """
                INSERT INTO budget_months (account_id, month, opened_at, history_imported)
                VALUES (:account_id, :month, :opened_at, true)
                RETURNING id
                """
            ),
            {
                "account_id": account_id,
                "month": month_start,
                "opened_at": datetime.combine(month_start, datetime.min.time(), tzinfo=timezone.utc),
            },
        ).scalar_one()
        for category, assigned in assignments.items():
            category_id = conn.execute(
                text("SELECT id FROM categories WHERE name = :name"),
                {"name": category},
            ).scalar_one_or_none()
            if category_id is None:
                category_id = conn.execute(
                    text(
                        """
                        INSERT INTO categories (name, archived)
                        VALUES (:name, false)
                        RETURNING id
                        """
                    ),
                    {"name": category},
                ).scalar_one()
            envelope_id = conn.execute(
                text(
                    """
                    INSERT INTO budget_envelopes (budget_month_id, category_id, assigned)
                    VALUES (:month_id, :category_id, :assigned)
                    RETURNING id
                    """
                ),
                {"month_id": month_id, "category_id": category_id, "assigned": assigned},
            ).scalar_one()
            conn.execute(
                text(
                    """
                    INSERT INTO budget_envelope_imprints (budget_month_id, category_id, imprint)
                    VALUES (:month_id, :category_id, :imprint)
                    """
                ),
                {"month_id": month_id, "category_id": category_id, "imprint": assigned},
            )
            envelope_ids[category] = int(envelope_id)
    return envelope_ids


def test_suggest_month_http_copies_prior_envelopes_when_history_empty(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    envelope_ids = _seed_imported_envelopes(
        db,
        account_id,
        "2026-08",
        {"Groceries": "1400.00", "Dining": "200.00"},
    )
    assert _history_count(db, account_id) == 0

    target_before = _envelopes(client, headers, account_id, "2026-09")
    assert target_before["envelopes"] == []

    response = client.post(
        "/api/rag/suggest-month",
        headers=headers,
        json={"account_id": account_id, "month": "2026-09"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["wrote"] is False
    assert body["ok"] is True
    assert body["source_month"] == "2026-08"
    assert body["target_month"] == "2026-09"
    by_category = {row["category"]: row for row in body["plan"]}
    assert Decimal(str(by_category["Groceries"]["assigned"])) == Decimal("1400.00")
    assert by_category["Groceries"]["citation_ids"] == [envelope_ids["Groceries"]]
    assert Decimal(str(by_category["Dining"]["assigned"])) == Decimal("200.00")
    assert by_category["Dining"]["citation_ids"] == [envelope_ids["Dining"]]
    assert set(body["citation_ids"]) == set(envelope_ids.values())
    evidence_ids = {row["id"] for row in body["evidence"]}
    assert evidence_ids == set(envelope_ids.values())
    assert all(row["kind"] == "envelope" for row in body["evidence"])
    assert {row["envelope_id"] for row in body["evidence"]} == set(envelope_ids.values())

    target_after = _envelopes(client, headers, account_id, "2026-09")
    assert target_after["envelopes"] == []
    assert _history_count(db, account_id) == 0

    written = client.put(
        "/api/envelopes",
        headers=headers,
        json={
            "account_id": account_id,
            "month": "2026-09",
            "category": "Groceries",
            "assigned": by_category["Groceries"]["assigned"],
        },
    )
    assert written.status_code == 200, written.text
    groceries = next(row for row in written.json()["envelopes"] if row["category"] == "Groceries")
    assert Decimal(str(groceries["assigned"])) == Decimal("1400.00")
    assert "confirm-month" not in written.request.url.path


def test_suggest_month_http_empty_without_history(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    response = client.post(
        "/api/rag/suggest-month",
        headers=headers,
        json={"account_id": account_id, "month": "2026-09"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is False
    assert body["wrote"] is False
    assert body["plan"] == []
    assert body["citation_ids"] == []
    assert body["evidence"] == []


def test_suggest_month_http_idor(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _assign(client, headers, account_id, "2026-08", "800.00")
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO users (username, email, password_hash, role, is_active)
                VALUES ('stranger', 'stranger@example.com', :password_hash, 'viewer', true)
                """
            ),
            {"password_hash": hash_password("StrangerPassword123!")},
        )
    stranger = {
        "Authorization": (
            "Bearer "
            + client.post(
                "/api/auth/login",
                json={"username": "stranger", "password": "StrangerPassword123!"},
            ).json()["access_token"]
        )
    }
    response = client.post(
        "/api/rag/suggest-month",
        headers=stranger,
        json={"account_id": account_id, "month": "2026-09"},
    )
    assert response.status_code == 403


def test_confirm_uses_existing_put_only(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income(client, headers, account_id, "2026-09-01")
    _assign(client, headers, account_id, "2026-08", "800.00")
    _assign(client, headers, account_id, "2026-08", "1400.00")
    suggested = client.post(
        "/api/rag/suggest-month",
        headers=headers,
        json={"account_id": account_id, "month": "2026-09"},
    ).json()
    assert suggested["wrote"] is False
    groceries = next(row for row in suggested["plan"] if row["category"] == "Groceries")

    written = client.put(
        "/api/envelopes",
        headers=headers,
        json={
            "account_id": account_id,
            "month": "2026-09",
            "category": groceries["category"],
            "assigned": groceries["assigned"],
        },
    )
    assert written.status_code == 200, written.text
    month = written.json()
    assigned = next(row for row in month["envelopes"] if row["category"] == "Groceries")
    assert Decimal(str(assigned["assigned"])) == Decimal("1400.00")
    assert "confirm-month" not in written.request.url.path
    assert written.request.method == "PUT"
