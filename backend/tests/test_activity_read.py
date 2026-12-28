"""NMR-456: scoped reviewers can list transactions without writing."""

from __future__ import annotations

import json
from calendar import monthrange
from collections.abc import Iterable
from datetime import date
from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from client import NmrHttpClient
from test_budget_month_lifecycle import _freeze_business_today

PASSWORD = "EditorPassword123!"
BUSINESS_PAYEE = "Acme Payroll"
BUSINESS_CATEGORY = "Business Only"
BUSINESS_ACCOUNT = "Business Checking"

_FINGERPRINT_TABLES = (
    "ledger_entries",
    "ledger_splits",
    "ledger_embeddings",
    "budget_months",
    "budget_envelopes",
    "budget_envelope_imprints",
    "budget_envelope_adjustments",
    "budget_envelope_assignment_history",
    "scheduled",
    "audit_log",
    "statements",
    "dismissed_pairs",
    "categories",
    "accounts",
    "user_accounts",
)


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _fingerprint(db: Engine) -> dict[str, str]:
    digests: dict[str, str] = {}
    with db.connect() as conn:
        for table in _FINGERPRINT_TABLES:
            digest = conn.execute(
                text(
                    f"""
                    SELECT md5(COALESCE(string_agg(
                        xmin::text || ':' || row_to_json(t)::text,
                        '|' ORDER BY ctid::text
                    ), ''))
                    FROM {table} t
                    """
                )
            ).scalar_one()
            digests[table] = str(digest)
    return digests


def _seed(db: Engine) -> None:
    """Trap data: a paused planned row, a categorized row with no embedding, and a legacy month.

    month_budget would unflag history_imported and backfill imprints.
    prune_inactive_planned would delete the paused rent row.
    embedding backfill would insert a ledger_embeddings row.
    """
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
        conn.execute(
            text(
                """
                SELECT setval(
                    pg_get_serial_sequence('accounts', 'id'),
                    (SELECT MAX(id) FROM accounts)
                )
                """
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO user_accounts (user_id, account_id)
                SELECT u.id, a.id
                FROM users u
                CROSS JOIN accounts a
                WHERE u.username IN ('admin', 'automation')
                """
            )
        )
        groceries = conn.execute(
            text("INSERT INTO categories (name) VALUES ('Groceries') RETURNING id")
        ).scalar_one()
        tools = conn.execute(
            text("INSERT INTO categories (name) VALUES ('Tools') RETURNING id")
        ).scalar_one()
        household = conn.execute(
            text("INSERT INTO categories (name) VALUES ('Household') RETURNING id")
        ).scalar_one()
        transfer = conn.execute(
            text("INSERT INTO categories (name) VALUES ('Transfer') RETURNING id")
        ).scalar_one()
        business = conn.execute(
            text("INSERT INTO categories (name) VALUES (:name) RETURNING id"),
            {"name": BUSINESS_CATEGORY},
        ).scalar_one()
        paused = conn.execute(
            text(
                """
                INSERT INTO scheduled (
                    account_id, payee, amount, cadence, day_of_month, next_date, active
                )
                VALUES (12, 'Paused rent', -100.00, 'monthly', 28, '2026-09-28', false)
                RETURNING id
                """
            )
        ).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, posted_on, payee, status, source
                ) VALUES
                    (12, 2000.00, '2026-09-01', '2026-09-01', 'Paycheck', 'cleared', 'manual'),
                    (12, -40.00, '2026-09-02', '2026-09-03', 'Publix', 'cleared', 'manual'),
                    (12, -5.00, '2026-09-03', NULL, 'Coffee', 'cleared', 'manual'),
                    (12, 25.00, '2026-09-04', '2026-09-04', 'Transfer in', 'cleared', 'manual'),
                    (12, -30.00, '2026-09-06', '2026-09-06', 'Hardware', 'cleared', 'manual'),
                    (12, -100.00, '2026-09-28', NULL, 'Paused rent', 'planned', 'manual'),
                    (11, 100.00, '2026-09-05', '2026-09-05', 'Interest', 'cleared', 'manual'),
                    (13, -500.00, '2026-09-02', '2026-09-02', :business_payee, 'cleared', 'manual'),
                    (13, -25.00, '2026-09-04', '2026-09-04', 'Transfer out', 'cleared', 'manual')
                """
            ),
            {"business_payee": BUSINESS_PAYEE},
        )
        conn.execute(
            text(
                """
                UPDATE ledger_entries
                SET scheduled_id = :scheduled_id
                WHERE account_id = 12 AND payee = 'Paused rent'
                """
            ),
            {"scheduled_id": paused},
        )
        checking_in = conn.execute(
            text("SELECT id FROM ledger_entries WHERE account_id = 12 AND payee = 'Transfer in'")
        ).scalar_one()
        business_out = conn.execute(
            text("SELECT id FROM ledger_entries WHERE account_id = 13 AND payee = 'Transfer out'")
        ).scalar_one()
        conn.execute(
            text("UPDATE ledger_entries SET linked_entry_id = :other WHERE id = :entry_id"),
            {"other": business_out, "entry_id": checking_in},
        )
        conn.execute(
            text("UPDATE ledger_entries SET linked_entry_id = :other WHERE id = :entry_id"),
            {"other": checking_in, "entry_id": business_out},
        )

        def _split(payee: str, account_id: int, category_id: int, amount: str) -> None:
            conn.execute(
                text(
                    """
                    INSERT INTO ledger_splits (entry_id, category_id, amount)
                    SELECT id, :category_id, :amount
                    FROM ledger_entries
                    WHERE account_id = :account_id AND payee = :payee
                    """
                ),
                {
                    "category_id": category_id,
                    "amount": amount,
                    "account_id": account_id,
                    "payee": payee,
                },
            )

        _split("Publix", 12, groceries, "40.00")
        _split("Hardware", 12, tools, "20.00")
        _split("Hardware", 12, household, "10.00")
        _split("Transfer in", 12, transfer, "25.00")
        _split(BUSINESS_PAYEE, 13, business, "500.00")
        _split("Transfer out", 13, transfer, "25.00")
        month_id = conn.execute(
            text(
                """
                INSERT INTO budget_months (account_id, month, opened_at, history_imported)
                VALUES (12, '2026-09-01', NULL, true)
                RETURNING id
                """
            )
        ).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO budget_envelopes (budget_month_id, category_id, assigned)
                VALUES (:month_id, :category_id, 40.00)
                """
            ),
            {"month_id": month_id, "category_id": groceries},
        )


def _louis(client: TestClient) -> dict[str, str]:
    created = client.post(
        "/api/admin/users",
        headers=_admin_headers(client),
        json={
            "username": "louis",
            "email": "louis@example.com",
            "password": PASSWORD,
            "role": "editor",
            "account_ids": [11, 12],
        },
    )
    assert created.status_code == 200, created.text
    issued = client.post(
        f"/api/admin/users/{created.json()['id']}/agent-credential",
        headers=_admin_headers(client),
    )
    assert issued.status_code == 200, issued.text
    authed = client.post("/api/agent/auth", json={"agent_secret": issued.json()["agent_secret"]})
    assert authed.status_code == 200, authed.text
    return {"Authorization": f"Bearer {authed.json()['access_token']}"}


def _spend(
    category: str | None,
    spent: str,
    planned: str = "0.00",
    budgeted: str | None = None,
    remaining: str | None = None,
) -> dict[str, Any]:
    return {
        "category": category,
        "amount": spent,
        "spent": spent,
        "returned": "0.00",
        "planned": planned,
        "budgeted": budgeted,
        "remaining": remaining,
    }


def _hides_business(body: Any) -> None:
    encoded = json.dumps(body)
    assert BUSINESS_PAYEE not in encoded
    assert BUSINESS_CATEGORY not in encoded
    assert BUSINESS_ACCOUNT not in encoded
    assert "Transfer out" not in encoded


def test_scoped_http_activity_read_writes_nothing_and_forbids_account_13(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _freeze_business_today(monkeypatch, date(2026, 9, 25))
    _seed(db)
    headers = _louis(client)
    before = _fingerprint(db)

    checking = client.get("/api/mcp/accounts/12/transactions", headers=headers)
    assert checking.status_code == 200, checking.text
    checking_body = checking.json()
    assert checking_body["account_id"] == 12
    assert checking_body["total"] == 6
    assert checking_body["offset"] == 0
    assert [row["payee"] for row in checking_body["entries"]] == [
        "Paused rent",
        "Hardware",
        "Transfer in",
        "Coffee",
        "Publix",
        "Paycheck",
    ]
    rent = checking_body["entries"][0]
    assert rent["amount"] == "-100.00"
    assert rent["occurred_on"] == "2026-09-28"
    assert rent["posted_on"] is None
    assert rent["status"] == "planned"
    assert rent["planned"] is True
    assert rent["category"] is None
    assert rent["categories"] == []
    hardware = checking_body["entries"][1]
    assert hardware["planned"] is False
    assert hardware["status"] == "cleared"
    assert hardware["categories"] == ["Tools", "Household"]
    assert hardware["category"] == "Tools, Household"
    publix = next(row for row in checking_body["entries"] if row["payee"] == "Publix")
    assert publix["amount"] == "-40.00"
    assert publix["occurred_on"] == "2026-09-02"
    assert publix["posted_on"] == "2026-09-03"
    assert publix["category"] == "Groceries"
    assert publix["planned"] is False
    _hides_business(checking_body)

    window = client.get(
        "/api/mcp/accounts/12/transactions",
        headers=headers,
        params={"from": "2026-09-02", "to": "2026-09-03"},
    )
    assert window.status_code == 200, window.text
    assert [row["payee"] for row in window.json()["entries"]] == ["Coffee", "Publix"]
    assert window.json()["total"] == 2

    uncategorized = client.get(
        "/api/mcp/accounts/12/transactions",
        headers=headers,
        params={"uncategorized": "true"},
    )
    assert uncategorized.status_code == 200, uncategorized.text
    assert [row["payee"] for row in uncategorized.json()["entries"]] == [
        "Paused rent",
        "Coffee",
        "Paycheck",
    ]
    assert uncategorized.json()["total"] == 3

    page = client.get(
        "/api/mcp/accounts/12/transactions",
        headers=headers,
        params={"limit": 1, "offset": 1},
    )
    assert page.status_code == 200, page.text
    page_body = page.json()
    assert page_body["limit"] == 1
    assert page_body["offset"] == 1
    assert page_body["total"] == 6
    assert page_body["has_more"] is True
    assert [row["payee"] for row in page_body["entries"]] == ["Hardware"]

    capped = client.get(
        "/api/mcp/accounts/12/transactions",
        headers=headers,
        params={"limit": 500},
    )
    assert capped.status_code == 200, capped.text
    assert capped.json()["limit"] == 100
    assert capped.json()["has_more"] is False

    summary = client.get(
        "/api/mcp/accounts/12/month-summary",
        headers=headers,
        params={"month": "2026-09"},
    )
    assert summary.status_code == 200, summary.text
    summary_body = summary.json()
    assert summary_body["account_id"] == 12
    assert summary_body["month"] == "2026-09"
    assert summary_body["income"] == "2000.00"
    assert summary_body["planned_income"] == "0.00"
    assert summary_body["ready_to_assign"] == "1930.00"
    assert summary_body["from_last_month"] == "0.00"
    assert summary_body["to_next_month"] == "1850.00"
    parts = summary_body["ready_to_assign_parts"]
    assert sum(Decimal(v) for v in parts.values()) == Decimal("1930.00")
    assert parts["planned_income"] == "0.00"
    assert summary_body["ready_to_assign_without_planned_income"] == "1930.00"
    assert summary_body["spend_by_category"] == [
        _spend("Groceries", "40.00", budgeted="40.00", remaining="0.00"),
        _spend("Household", "10.00"),
        _spend("Tools", "20.00"),
        _spend(None, "5.00", planned="100.00"),
    ]
    _hides_business(summary_body)

    savings = client.get("/api/mcp/accounts/11/transactions", headers=headers)
    assert savings.status_code == 200, savings.text
    assert [row["payee"] for row in savings.json()["entries"]] == ["Interest"]
    assert savings.json()["entries"][0]["amount"] == "100.00"
    savings_summary = client.get(
        "/api/mcp/accounts/11/month-summary",
        headers=headers,
        params={"month": "2026-09"},
    )
    assert savings_summary.status_code == 200, savings_summary.text
    assert savings_summary.json()["income"] == "100.00"
    assert savings_summary.json()["planned_income"] == "0.00"
    assert savings_summary.json()["ready_to_assign"] == "100.00"
    assert savings_summary.json()["from_last_month"] == "0.00"
    assert savings_summary.json()["to_next_month"] == "100.00"
    assert savings_summary.json()["spend_by_category"] == []

    denied = client.get("/api/mcp/accounts/13/transactions", headers=headers)
    assert denied.status_code == 403, denied.text
    assert BUSINESS_PAYEE not in denied.text
    denied_summary = client.get(
        "/api/mcp/accounts/13/month-summary",
        headers=headers,
        params={"month": "2026-09"},
    )
    assert denied_summary.status_code == 403, denied_summary.text
    bad_offset = client.get(
        "/api/mcp/accounts/12/transactions",
        headers=headers,
        params={"offset": -1},
    )
    assert bad_offset.status_code == 400, bad_offset.text
    bad_month = client.get(
        "/api/mcp/accounts/12/month-summary",
        headers=headers,
        params={"month": "September"},
    )
    assert bad_month.status_code == 400, bad_month.text

    assert _fingerprint(db) == before
    with db.connect() as conn:
        planned = conn.execute(
            text(
                """
                SELECT status FROM ledger_entries
                WHERE account_id = 12 AND payee = 'Paused rent'
                """
            )
        ).scalar_one()
        embeddings = conn.execute(text("SELECT COUNT(*) FROM ledger_embeddings")).scalar_one()
        month = conn.execute(
            text(
                """
                SELECT opened_at, history_imported
                FROM budget_months
                WHERE account_id = 12 AND month = '2026-09-01'
                """
            )
        ).one()
        months = conn.execute(text("SELECT COUNT(*) FROM budget_months")).scalar_one()
    assert planned == "planned"
    assert int(embeddings) == 0
    assert month.opened_at is None
    assert month.history_imported is True
    assert int(months) == 1


def test_scoped_mcp_activity_read_matches_http_and_hides_account_13(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _freeze_business_today(monkeypatch, date(2026, 9, 25))
    from tools import read_month_summary, read_transactions

    _seed(db)
    headers = _louis(client)
    token = headers["Authorization"].removeprefix("Bearer ")
    mcp = NmrHttpClient(http=client, token=token)
    before = _fingerprint(db)

    listed = read_transactions(mcp, {"account_id": 12, "from": "2026-09-01", "to": "2026-09-30"})
    assert listed["total"] == 6
    assert listed["entries"][0]["payee"] == "Paused rent"
    assert listed["entries"][0]["planned"] is True
    _hides_business(listed)
    uncategorized = read_transactions(mcp, {"account_id": 11, "uncategorized": True})
    assert [row["payee"] for row in uncategorized["entries"]] == ["Interest"]
    summary = read_month_summary(mcp, {"account_id": 12, "month": "2026-09"})
    assert summary["income"] == "2000.00"
    assert summary["planned_income"] == "0.00"
    assert summary["ready_to_assign"] == "1930.00"
    assert summary["from_last_month"] == "0.00"
    assert summary["to_next_month"] == "1850.00"
    groceries = next(row for row in summary["spend_by_category"] if row["category"] == "Groceries")
    assert groceries["spent"] == "40.00"
    assert groceries["budgeted"] == "40.00"
    assert groceries["remaining"] == "0.00"
    uncategorized_spend = next(row for row in summary["spend_by_category"] if row["category"] is None)
    assert uncategorized_spend["amount"] == "5.00"
    assert uncategorized_spend["planned"] == "100.00"
    hidden = read_transactions(mcp, {"account_id": 13})
    assert hidden == {"status": 403, "code": "ACCESS_DENIED", "detail": "Access denied"}
    hidden_summary = read_month_summary(mcp, {"account_id": 13, "month": "2026-09"})
    assert hidden_summary == {"status": 403, "code": "ACCESS_DENIED", "detail": "Access denied"}
    assert _fingerprint(db) == before


def _category_id(conn: Any, name: str) -> int:
    return int(
        conn.execute(
            text("INSERT INTO categories (name) VALUES (:name) RETURNING id"),
            {"name": name},
        ).scalar_one()
    )


def _entry(
    conn: Any,
    *,
    account_id: int,
    amount: str,
    occurred_on: str,
    payee: str,
    status: str,
    posted_on: str | None,
    source: str = "manual",
    import_key: str | None = None,
) -> int:
    return int(
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, posted_on, payee, status, source, import_key
                ) VALUES (
                    :account_id, :amount, :occurred_on, :posted_on, :payee, :status, :source, :import_key
                )
                RETURNING id
                """
            ),
            {
                "account_id": account_id,
                "amount": amount,
                "occurred_on": occurred_on,
                "posted_on": posted_on,
                "payee": payee,
                "status": status,
                "source": source,
                "import_key": import_key,
            },
        ).scalar_one()
    )


def _split_entry(conn: Any, entry_id: int, category_id: int, amount: str) -> None:
    conn.execute(
        text(
            """
            INSERT INTO ledger_splits (entry_id, category_id, amount)
            VALUES (:entry_id, :category_id, :amount)
            """
        ),
        {"entry_id": entry_id, "category_id": category_id, "amount": amount},
    )


def _month_rows(client: TestClient, headers: dict[str, str], account_id: int, month: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    offset = 0
    year_str, month_str = month.split("-")
    year = int(year_str)
    month_num = int(month_str)
    start = date(year, month_num, 1).isoformat()
    end = date(year, month_num, monthrange(year, month_num)[1]).isoformat()
    while True:
        page = client.get(
            f"/api/mcp/accounts/{account_id}/transactions",
            headers=headers,
            params={"from": start, "to": end, "limit": 100, "offset": offset},
        )
        assert page.status_code == 200, page.text
        body = page.json()
        rows.extend(body["entries"])
        if not body["has_more"]:
            return rows
        offset += int(body["limit"])


def _signed_sum(rows: Iterable[dict[str, Any]]) -> Decimal:
    return sum((Decimal(row["amount"]) for row in rows), Decimal("0.00"))


def test_month_summary_actuals_match_posted_rows_and_budget_is_read_only(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    """NMR-457 / NMR-458.

    Actual income and category spend are cleared rows inside the inclusive
    occurred_on month. Planned rows, including a same-payee twin and an
    in-flight import, stay in planned fields. Neighboring month dates stay out.
    Stored envelope assigned is budgeted; remaining is budgeted minus spent.
    A missing budget month stays missing.
    """
    _freeze_business_today(monkeypatch, date(2026, 9, 25))
    _seed(db)
    with db.begin() as conn:
        debt = _category_id(conn, "Debt")
        utilities = _category_id(conn, "Utilities")
        dining = _category_id(conn, "Dining")
        software = _category_id(conn, "Software")
        groceries = int(conn.execute(text("SELECT id FROM categories WHERE name = 'Groceries'")).scalar_one())
        _split_entry(
            conn,
            _entry(
                conn,
                account_id=12,
                amount="-1.00",
                occurred_on="2026-08-31",
                payee="August edge",
                status="cleared",
                posted_on="2026-08-31",
            ),
            groceries,
            "1.00",
        )
        _split_entry(
            conn,
            _entry(
                conn,
                account_id=12,
                amount="-9.00",
                occurred_on="2026-10-01",
                payee="October edge",
                status="cleared",
                posted_on="2026-10-01",
            ),
            utilities,
            "9.00",
        )
        _entry(
            conn,
            account_id=12,
            amount="1658.00",
            occurred_on="2026-09-26",
            payee="Planned paycheck",
            status="planned",
            posted_on=None,
        )
        _split_entry(
            conn,
            _entry(
                conn,
                account_id=12,
                amount="-920.77",
                occurred_on="2026-09-28",
                payee="Planned card",
                status="planned",
                posted_on=None,
            ),
            debt,
            "920.77",
        )
        _split_entry(
            conn,
            _entry(
                conn,
                account_id=12,
                amount="-100.00",
                occurred_on="2026-09-10",
                payee="Posted card",
                status="cleared",
                posted_on="2026-09-10",
            ),
            debt,
            "100.00",
        )
        _split_entry(
            conn,
            _entry(
                conn,
                account_id=12,
                amount="-450.00",
                occurred_on="2026-09-30",
                payee="Planned verizon",
                status="planned",
                posted_on=None,
            ),
            utilities,
            "450.00",
        )
        _split_entry(
            conn,
            _entry(
                conn,
                account_id=12,
                amount="-400.00",
                occurred_on="2026-09-30",
                payee="Acme Insurance",
                status="cleared",
                posted_on="2026-09-30",
            ),
            utilities,
            "400.00",
        )
        twin_cleared = _entry(
            conn,
            account_id=12,
            amount="-7.00",
            occurred_on="2026-09-15",
            payee="Twin charge",
            status="cleared",
            posted_on="2026-09-15",
        )
        twin_planned = _entry(
            conn,
            account_id=12,
            amount="-7.00",
            occurred_on="2026-09-15",
            payee="Twin charge",
            status="planned",
            posted_on=None,
        )
        _split_entry(conn, twin_cleared, groceries, "7.00")
        _split_entry(conn, twin_planned, groceries, "7.00")
        combo = _entry(
            conn,
            account_id=12,
            amount="-30.00",
            occurred_on="2026-09-18",
            payee="Combo",
            status="cleared",
            posted_on="2026-09-18",
        )
        _split_entry(conn, combo, debt, "20.00")
        _split_entry(conn, combo, utilities, "10.00")
        _split_entry(
            conn,
            _entry(
                conn,
                account_id=12,
                amount="-3.34",
                occurred_on="2026-09-24",
                payee="Cursor",
                status="planned",
                posted_on=None,
                source="import",
                import_key="demo-checking-2026-09-24",
            ),
            software,
            "3.34",
        )
        planned_in = _entry(
            conn,
            account_id=12,
            amount="80.00",
            occurred_on="2026-09-12",
            payee="Planned transfer in",
            status="planned",
            posted_on=None,
        )
        planned_out = _entry(
            conn,
            account_id=13,
            amount="-80.00",
            occurred_on="2026-09-12",
            payee="Planned transfer out",
            status="planned",
            posted_on=None,
        )
        conn.execute(
            text("UPDATE ledger_entries SET linked_entry_id = :other WHERE id = :entry_id"),
            {"other": planned_out, "entry_id": planned_in},
        )
        conn.execute(
            text("UPDATE ledger_entries SET linked_entry_id = :other WHERE id = :entry_id"),
            {"other": planned_in, "entry_id": planned_out},
        )
        month_id = conn.execute(
            text("SELECT id FROM budget_months WHERE account_id = 12 AND month = '2026-09-01'")
        ).scalar_one()
        for category_id, assigned in ((utilities, "500.00"), (debt, "200.00"), (dining, "25.00")):
            conn.execute(
                text(
                    """
                    INSERT INTO budget_envelopes (budget_month_id, category_id, assigned)
                    VALUES (:month_id, :category_id, :assigned)
                    """
                ),
                {"month_id": month_id, "category_id": category_id, "assigned": assigned},
            )

    headers = _louis(client)
    before = _fingerprint(db)
    with db.connect() as conn:
        months_before = int(conn.execute(text("SELECT COUNT(*) FROM budget_months")).scalar_one())
        envelopes_before = int(conn.execute(text("SELECT COUNT(*) FROM budget_envelopes")).scalar_one())

    summary = client.get(
        "/api/mcp/accounts/12/month-summary",
        headers=headers,
        params={"month": "2026-09"},
    )
    assert summary.status_code == 200, summary.text
    body = summary.json()
    assert body["income"] == "2000.00"
    assert body["planned_income"] == "1658.00"
    # The August edge is the cash on the day before September.
    assert body["from_last_month"] == "-1.00"
    assert body["spend_by_category"] == [
        _spend("Debt", "120.00", planned="920.77", budgeted="200.00", remaining="80.00"),
        _spend("Dining", "0.00", budgeted="25.00", remaining="25.00"),
        _spend("Groceries", "47.00", planned="7.00", budgeted="40.00", remaining="-7.00"),
        _spend("Household", "10.00"),
        _spend("Software", "0.00", planned="3.34"),
        _spend("Tools", "20.00"),
        _spend("Utilities", "410.00", planned="450.00", budgeted="500.00", remaining="90.00"),
        _spend(None, "5.00", planned="100.00"),
    ]

    rows = _month_rows(client, headers, 12, "2026-09")
    assert "August edge" not in {row["payee"] for row in rows}
    assert "October edge" not in {row["payee"] for row in rows}
    posted = [row for row in rows if row["status"] == "cleared"]
    planned = [row for row in rows if row["status"] == "planned"]
    posted_income = _signed_sum(
        row for row in posted if Decimal(row["amount"]) > 0 and "transfer" not in row["payee"].lower()
    )
    planned_income = _signed_sum(
        row for row in planned if Decimal(row["amount"]) > 0 and "transfer" not in row["payee"].lower()
    )
    assert Decimal(body["income"]) == posted_income
    assert Decimal(body["planned_income"]) == planned_income
    assert sum(Decimal(row["spent"]) for row in body["spend_by_category"]) == -_signed_sum(
        row for row in posted if Decimal(row["amount"]) < 0
    )
    assert sum(Decimal(row["planned"]) for row in body["spend_by_category"]) == -_signed_sum(
        row for row in planned if Decimal(row["amount"]) < 0
    )

    empty = client.get(
        "/api/mcp/accounts/12/month-summary",
        headers=headers,
        params={"month": "2026-07"},
    )
    assert empty.status_code == 200, empty.text
    assert empty.json() == {
        "account_id": 12,
        "account_name": "Personal Checking",
        "account_type": "checking",
        "month": "2026-07",
        "income": "0.00",
        "planned_income": "0.00",
        "ready_to_assign": "0.00",
        "from_last_month": "0.00",
        "to_next_month": "0.00",
        "ready_to_assign_parts": {
            "from_last_month": "0.00",
            "cleared_income": "0.00",
            "planned_income": "0.00",
            "assigned_and_adjustments": "0.00",
        },
        "ready_to_assign_without_planned_income": "0.00",
        "spend_by_category": [],
    }
    denied = client.get(
        "/api/mcp/accounts/13/month-summary",
        headers=headers,
        params={"month": "2026-09"},
    )
    assert denied.status_code == 403, denied.text

    assert _fingerprint(db) == before
    with db.connect() as conn:
        assert int(conn.execute(text("SELECT COUNT(*) FROM budget_months")).scalar_one()) == months_before
        assert int(conn.execute(text("SELECT COUNT(*) FROM budget_envelopes")).scalar_one()) == envelopes_before
        month = conn.execute(
            text(
                """
                SELECT opened_at, history_imported
                FROM budget_months
                WHERE account_id = 12 AND month = '2026-09-01'
                """
            )
        ).one()
    assert month.opened_at is None
    assert month.history_imported is True

    september_budget = client.get(
        "/api/envelopes",
        headers=headers,
        params={"account_id": 12, "month": "2026-09"},
    )
    assert september_budget.status_code == 200, september_budget.text
    july_budget = client.get(
        "/api/envelopes",
        headers=headers,
        params={"account_id": 12, "month": "2026-07"},
    )
    assert july_budget.status_code == 200, july_budget.text
    for key in ("ready_to_assign", "from_last_month", "to_next_month"):
        assert Decimal(str(body[key])) == Decimal(str(september_budget.json()[key]))
        assert Decimal(str(empty.json()[key])) == Decimal(str(july_budget.json()[key]))


def test_month_summary_category_nets_reversal_and_keeps_envelope_spent(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    """A category outflow of 280.00 and a 120.00 reversal net to 160.00.

    ``spent`` and ``returned`` stay separate. Income still counts the unlinked
    reversal. Envelope spent stays the outflow, so household Ready to assign
    does not treat the refund as both income and a smaller envelope spend.
    """
    _freeze_business_today(monkeypatch, date(2026, 9, 25))
    _seed(db)
    with db.begin() as conn:
        refunds = _category_id(conn, "Refunds & Chargebacks")
        credit = _category_id(conn, "Vendor credit")
        charge = _entry(
            conn,
            account_id=12,
            amount="-280.00",
            occurred_on="2026-09-08",
            payee="FAKE CARD CHARGE",
            status="cleared",
            posted_on="2026-09-08",
        )
        _split_entry(conn, charge, refunds, "280.00")
        reversal = _entry(
            conn,
            account_id=12,
            amount="120.00",
            occurred_on="2026-09-18",
            payee="FAKE CHARGEBACK REVERSAL",
            status="cleared",
            posted_on="2026-09-18",
        )
        _split_entry(conn, reversal, refunds, "120.00")
        only_back = _entry(
            conn,
            account_id=12,
            amount="50.00",
            occurred_on="2026-09-19",
            payee="FAKE VENDOR CREDIT",
            status="cleared",
            posted_on="2026-09-19",
        )
        _split_entry(conn, only_back, credit, "50.00")
        loose = _entry(
            conn,
            account_id=12,
            amount="15.00",
            occurred_on="2026-09-20",
            payee="FAKE UNCATEGORIZED INFLOW",
            status="cleared",
            posted_on="2026-09-20",
        )
        assert loose > 0
        month_id = conn.execute(
            text("SELECT id FROM budget_months WHERE account_id = 12 AND month = '2026-09-01'")
        ).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO budget_envelopes (budget_month_id, category_id, assigned)
                VALUES (:month_id, :category_id, 280.00)
                """
            ),
            {"month_id": month_id, "category_id": refunds},
        )

    headers = _louis(client)
    before = _fingerprint(db)
    summary = client.get(
        "/api/mcp/accounts/12/month-summary",
        headers=headers,
        params={"month": "2026-09"},
    )
    assert summary.status_code == 200, summary.text
    body = summary.json()
    assert _fingerprint(db) == before
    refund_row = next(row for row in body["spend_by_category"] if row["category"] == "Refunds & Chargebacks")
    assert refund_row["spent"] == "280.00"
    assert refund_row["returned"] == "120.00"
    assert refund_row["amount"] == "160.00"
    assert Decimal(refund_row["amount"]) == Decimal(refund_row["spent"]) - Decimal(refund_row["returned"])
    assert refund_row["budgeted"] == "280.00"
    assert refund_row["remaining"] == "0.00"
    credit_row = next(row for row in body["spend_by_category"] if row["category"] == "Vendor credit")
    assert credit_row["spent"] == "0.00"
    assert credit_row["returned"] == "50.00"
    assert credit_row["amount"] == "-50.00"
    uncategorized = next(row for row in body["spend_by_category"] if row["category"] is None)
    assert uncategorized["returned"] == "0.00"
    assert uncategorized["spent"] == "5.00"
    assert "Transfer" not in {row["category"] for row in body["spend_by_category"]}
    assert body["income"] == "2185.00"
    assert body["ready_to_assign"] is not None

    budget = client.get(
        "/api/envelopes",
        headers=headers,
        params={"account_id": 12, "month": "2026-09"},
    )
    assert budget.status_code == 200, budget.text
    envelope = next(
        row for row in budget.json()["envelopes"] if row["category"] == "Refunds & Chargebacks"
    )
    assert envelope["spent"] == "280.00"
    assert Decimal(str(body["ready_to_assign"])) == Decimal(str(budget.json()["ready_to_assign"]))
