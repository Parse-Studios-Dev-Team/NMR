"""Month package for the outside accountant.

The package wraps the signed export. Category nets, the bank tie-out, refunds,
owner draws, and 1099 candidates are checked against ledger rows. 1099 is not
read back out of the export. Sending queues one outbox row and does not email.
"""

from __future__ import annotations

import json
import socket
from datetime import date
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.auth.owner_write import OWNER_WRITE_REFUSAL
from client import NmrHttpClient
from server import tool_definitions
from tools import send_package_to_accountant

MONTH = "2026-10"
PERIOD_END = date(2026, 10, 31)
OPENING = Decimal("10000.00")
DESIGNER = "FAKE FREELANCE DESIGNER"
DESIGNER_PAID = Decimal("1704.44")
REFUNDS_NET = Decimal("340.00")
OWNER_DRAWS = Decimal("1900.00")
FAKE_CPA = {"name": "FAKE CPA", "email": "fake-cpa@example.com"}

# October activity only. January designer pay and the prior-year / next-month
# rows are inserted separately so year-to-date 1099 is not the export window.
OCTOBER_ROWS: list[dict[str, str]] = [
    {"amount": "5000.00", "occurred_on": "2026-10-02", "payee": "FAKE CUSTOMER DEPOSIT", "category": "Sales"},
    {"amount": "-1000.00", "occurred_on": "2026-10-05", "payee": DESIGNER, "category": "Contract Labor (1099)"},
    {"amount": "-450.00", "occurred_on": "2026-10-06", "payee": "FAKE PART TIME HELP", "category": "Contract Labor (1099)"},
    {"amount": "-800.00", "occurred_on": "2026-10-07", "payee": "STRIPE", "category": "Merchant Fees"},
    {"amount": "-300.00", "occurred_on": "2026-10-08", "payee": "FAKE TRANSFER TO SAVINGS", "category": "Transfer"},
    {"amount": "-500.00", "occurred_on": "2026-10-09", "payee": "FAKE CUSTOMER REFUND", "category": "Refunds & Chargebacks"},
    {"amount": "160.00", "occurred_on": "2026-10-10", "payee": "FAKE CHARGEBACK REVERSAL", "category": "Refunds & Chargebacks"},
    {"amount": "-400.00", "occurred_on": "2026-10-11", "payee": "FAKE OWNER DRAW", "category": "Owner Draw"},
    {"amount": "-700.00", "occurred_on": "2026-10-12", "payee": "FAKE OWNER DRAW", "category": "Owner Draw"},
    {"amount": "-800.00", "occurred_on": "2026-10-13", "payee": "FAKE OWNER DRAW", "category": "Owner Draw"},
    {"amount": "-600.00", "occurred_on": "2026-10-14", "payee": "FAKE BOOTH RENTAL", "category": "Rent"},
    {"amount": "-15.55", "occurred_on": "2026-10-15", "payee": "FAKE UNKNOWN VENDOR"},
]


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _agent_client(client: TestClient) -> NmrHttpClient:
    token = client.post(
        "/api/agent/auth",
        json={"agent_secret": "test-agent-shared-secret-32chars"},
    ).json()["access_token"]
    return NmrHttpClient(http=client, token=token)


def _money(value: object) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.01"))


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
        conn.execute(
            text(
                """
                INSERT INTO user_accounts (user_id, account_id)
                SELECT id, :account_id FROM users
                WHERE username IN ('admin', 'automation')
                """
            ),
            {"account_id": account_id},
        )
    return int(account_id)


def _post_row(client: TestClient, headers: dict[str, str], account_id: int, row: dict[str, str]) -> None:
    body: dict[str, object] = {
        "account_id": account_id,
        "amount": row["amount"],
        "occurred_on": row["occurred_on"],
        "posted_on": row["occurred_on"],
        "payee": row["payee"],
        "status": "cleared",
    }
    category = row.get("category")
    if category:
        body["splits"] = [{"category": category, "amount": str(abs(_money(row["amount"])))}]
    response = client.post("/api/ledger", headers=headers, json=body)
    assert response.status_code == 200, response.text


def _record_statement(
    client: TestClient, headers: dict[str, str], account_id: int, period_end: str, ending: str
) -> None:
    response = client.post(
        "/api/statements",
        headers=headers,
        json={"account_id": account_id, "period_end": period_end, "ending_balance": ending},
    )
    assert response.status_code == 200, response.text


def _seed_print_shop(client: TestClient, db: Engine) -> tuple[int, int]:
    """Fake print shop. Account 2 holds an extra designer payment that must not leak."""
    headers = _admin_headers(client)
    shop = _seed_account(db, "FAKE PRINT SHOP")
    other = _seed_account(db, "FAKE OTHER SHOP")
    _record_statement(client, headers, shop, "2026-09-30", str(OPENING))
    for row in OCTOBER_ROWS:
        _post_row(client, headers, shop, row)
    _post_row(
        client,
        headers,
        shop,
        {
            "amount": "-704.44",
            "occurred_on": "2026-01-15",
            "payee": DESIGNER,
            "category": "Contract Labor (1099)",
        },
    )
    _post_row(
        client,
        headers,
        shop,
        {
            "amount": "-50.00",
            "occurred_on": "2025-12-01",
            "payee": DESIGNER,
            "category": "Contract Labor (1099)",
        },
    )
    _post_row(
        client,
        headers,
        shop,
        {
            "amount": "-10.00",
            "occurred_on": "2026-11-02",
            "payee": DESIGNER,
            "category": "Contract Labor (1099)",
        },
    )
    _post_row(
        client,
        headers,
        other,
        {
            "amount": "-1000.00",
            "occurred_on": "2026-10-05",
            "payee": DESIGNER,
            "category": "Contract Labor (1099)",
        },
    )
    october_net = sum((_money(row["amount"]) for row in OCTOBER_ROWS), Decimal("0.00"))
    ending = OPENING + october_net
    _record_statement(client, headers, shop, PERIOD_END.isoformat(), str(ending))
    return shop, other


def _ledger_sum(db: Engine, sql: str, **params: object) -> Decimal:
    with db.connect() as conn:
        total = conn.execute(text(sql), params).scalar_one()
    return _money(total)


def _designer_paid_from_ledger(db: Engine, account_id: int) -> Decimal:
    return _ledger_sum(
        db,
        """
        SELECT COALESCE(SUM(-amount), 0)
        FROM ledger_entries
        WHERE account_id = :account_id
          AND status = 'cleared'
          AND payee = :payee
          AND amount < 0
          AND occurred_on >= :start
          AND occurred_on <= :end
        """,
        account_id=account_id,
        payee=DESIGNER,
        start=date(2026, 1, 1),
        end=PERIOD_END,
    )


def _package(client: TestClient, account_id: int) -> dict:
    headers = _admin_headers(client)
    response = client.post(
        "/api/export/month-package",
        headers=headers,
        json={"account_id": account_id, "month": MONTH},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_month_package_totals_tie_out_to_ledger_and_statement(client: TestClient, db: Engine) -> None:
    shop, _other = _seed_print_shop(client, db)
    package = _package(client, shop)
    headers = _admin_headers(client)

    october_net = _ledger_sum(
        db,
        """
        SELECT COALESCE(SUM(amount), 0)
        FROM ledger_entries
        WHERE account_id = :account_id
          AND status = 'cleared'
          AND occurred_on >= :start
          AND occurred_on <= :end
        """,
        account_id=shop,
        start=date(2026, 10, 1),
        end=PERIOD_END,
    )
    income = _ledger_sum(
        db,
        """
        SELECT COALESCE(SUM(amount), 0)
        FROM ledger_entries
        WHERE account_id = :account_id
          AND status = 'cleared'
          AND amount > 0
          AND linked_entry_id IS NULL
          AND occurred_on >= :start
          AND occurred_on <= :end
        """,
        account_id=shop,
        start=date(2026, 10, 1),
        end=PERIOD_END,
    )
    summary = client.get(
        f"/api/accounts/{shop}/month-summary",
        headers=headers,
        params={"month": MONTH},
    )
    assert summary.status_code == 200, summary.text
    summary_body = summary.json()

    from app.domain.export import verify_signed_export

    signed = package["signed_export"]
    assert signed["schema"] == "nmr.export.v1"
    assert verify_signed_export(signed)
    assert signed["month"] == MONTH
    assert signed["account_ids"] == [shop]

    tie = package["bank_tie_out"]
    books = _money(tie["books"])
    ending = _money(tie["statement_ending_balance"])
    assert books == OPENING + october_net
    assert ending == books
    assert _money(tie["gap"]) == Decimal("0.00")
    assert tie["ties"] is True
    assert tie["period_end"] == PERIOD_END.isoformat()

    income_lines = package["income_by_category"]
    assert sum((_money(row["amount"]) for row in income_lines), Decimal("0.00")) == income
    assert income == _money(summary_body["income"])
    sales = next(row for row in income_lines if row["category"] == "Sales")
    assert _money(sales["amount"]) == Decimal("5000.00")

    summary_by_name = {row["category"]: row for row in summary_body["spend_by_category"]}
    assert "Sales" not in {row["category"] for row in package["expense_by_category"]}
    for row in package["expense_by_category"]:
        assert _money(row["amount"]) == _money(row["spent"]) - _money(row["returned"])
        summary_row = summary_by_name[row["category"]]
        assert _money(row["amount"]) == _money(summary_row["amount"])

    refunds_line = next(row for row in package["expense_by_category"] if row["category"] == "Refunds & Chargebacks")
    refunds = package["refunds_and_chargebacks"]
    assert _money(refunds["spent"]) == Decimal("500.00")
    assert _money(refunds["returned"]) == Decimal("160.00")
    assert _money(refunds["net"]) == REFUNDS_NET
    assert _money(refunds["net"]) == _money(refunds["spent"]) - _money(refunds["returned"])
    assert _money(refunds["net"]) == _money(refunds_line["amount"])

    draws = package["owner_draws"]
    draw_line = next(row for row in package["expense_by_category"] if row["category"] == "Owner Draw")
    assert _money(draws["total"]) == OWNER_DRAWS
    assert _money(draw_line["amount"]) == OWNER_DRAWS
    assert sum((abs(_money(row["amount"])) for row in draws["rows"]), Decimal("0.00")) == OWNER_DRAWS

    uncategorized = package["uncategorized"]
    assert uncategorized["count"] == len(uncategorized["rows"]) == 1
    assert uncategorized["rows"][0]["payee"] == "FAKE UNKNOWN VENDOR"
    assert _money(uncategorized["rows"][0]["amount"]) == Decimal("-15.55")


def test_1099_candidates_come_from_ledger_rows_not_the_export(client: TestClient, db: Engine) -> None:
    shop, _other = _seed_print_shop(client, db)
    paid = _designer_paid_from_ledger(db, shop)
    assert paid == DESIGNER_PAID

    package = _package(client, shop)
    signed_text = json.dumps(package["signed_export"])
    assert "1704.44" not in signed_text
    assert "candidates_1099" not in package["signed_export"]

    vendors = {row["payee"]: row for row in package["candidates_1099"]["vendors"]}
    designer = vendors[DESIGNER]
    assert _money(designer["paid"]) == paid
    row_paid = sum((abs(_money(row["amount"])) for row in designer["rows"]), Decimal("0.00"))
    assert row_paid == paid
    occurred = {row["occurred_on"] for row in designer["rows"]}
    assert occurred == {"2026-01-15", "2026-10-05"}
    assert "FAKE PART TIME HELP" not in vendors
    assert "STRIPE" not in vendors
    assert "FAKE TRANSFER TO SAVINGS" not in vendors
    assert "FAKE OWNER DRAW" not in vendors
    assert "FAKE BOOTH RENTAL" not in vendors

    followup = client.get(
        f"/api/accounts/{shop}/cpa-followup",
        headers=_admin_headers(client),
        params={"question_type": "1099_vendors", "period": MONTH},
    )
    assert followup.status_code == 200, followup.text
    body = followup.json()
    assert body["question_type"] == "1099_vendors"
    follow_vendors = {row["payee"]: row for row in body["vendors"]}
    assert _money(follow_vendors[DESIGNER]["paid"]) == paid
    assert {row["occurred_on"] for row in follow_vendors[DESIGNER]["rows"]} == occurred
    assert "FAKE PART TIME HELP" not in follow_vendors
    supporting = [row for row in body["rows"] if row["payee"] == DESIGNER]
    assert sum((abs(_money(row["amount"])) for row in supporting), Decimal("0.00")) == paid


def test_refunds_net_340_and_owner_draws_1900(client: TestClient, db: Engine) -> None:
    shop, _other = _seed_print_shop(client, db)
    headers = _admin_headers(client)

    refunds = client.get(
        f"/api/accounts/{shop}/cpa-followup",
        headers=headers,
        params={"question_type": "refunds_net", "period": MONTH},
    )
    assert refunds.status_code == 200, refunds.text
    refund_body = refunds.json()
    assert _money(refund_body["total"]) == REFUNDS_NET
    assert _money(refund_body["net"]) == REFUNDS_NET
    assert _money(refund_body["spent"]) == Decimal("500.00")
    assert _money(refund_body["returned"]) == Decimal("160.00")
    assert {row["payee"] for row in refund_body["rows"]} == {
        "FAKE CUSTOMER REFUND",
        "FAKE CHARGEBACK REVERSAL",
    }

    draws = client.get(
        f"/api/accounts/{shop}/cpa-followup",
        headers=headers,
        params={"question_type": "owner_draws", "period": MONTH},
    )
    assert draws.status_code == 200, draws.text
    draw_body = draws.json()
    assert _money(draw_body["total"]) == OWNER_DRAWS
    assert len(draw_body["rows"]) == 3
    assert sum((abs(_money(row["amount"])) for row in draw_body["rows"]), Decimal("0.00")) == OWNER_DRAWS

    unknown = client.get(
        f"/api/accounts/{shop}/cpa-followup",
        headers=headers,
        params={"question_type": "weather", "period": MONTH},
    )
    assert unknown.status_code == 400

    from tools import answer_cpa_followup, export_month_package

    mcp = _agent_client(client)
    mcp_refunds = answer_cpa_followup(
        mcp, {"account_id": shop, "question_type": "refunds_net", "period": MONTH}
    )
    mcp_draws = answer_cpa_followup(
        mcp, {"account_id": shop, "question_type": "owner_draws", "period": MONTH}
    )
    assert _money(mcp_refunds["total"]) == REFUNDS_NET
    assert _money(mcp_draws["total"]) == OWNER_DRAWS
    mcp_package = export_month_package(mcp, {"account_id": shop, "month": MONTH})
    assert _money(mcp_package["refunds_and_chargebacks"]["net"]) == REFUNDS_NET
    assert _money(mcp_package["owner_draws"]["total"]) == OWNER_DRAWS


def test_send_package_queues_one_outbox_row_and_sends_nothing(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    shop, _other = _seed_print_shop(client, db)
    headers = _admin_headers(client)

    missing = client.post(
        "/api/export/month-package/send",
        headers=headers,
        json={"account_id": shop, "month": MONTH},
    )
    assert missing.status_code == 409, missing.text
    with db.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM accountant_outbox")).scalar_one() == 0

    saved = client.put(
        f"/api/accounts/{shop}/accountant-contact",
        headers=headers,
        json=FAKE_CPA,
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["name"] == FAKE_CPA["name"]
    assert saved.json()["email"] == FAKE_CPA["email"]
    loaded = client.get(f"/api/accounts/{shop}/accountant-contact", headers=headers)
    assert loaded.status_code == 200, loaded.text
    assert loaded.json()["email"] == "fake-cpa@example.com"

    def _refuse_network(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("month package tried to open a network connection")

    monkeypatch.setattr(socket, "create_connection", _refuse_network)

    queued = client.post(
        "/api/export/month-package/send",
        headers=headers,
        json={"account_id": shop, "month": MONTH},
    )
    assert queued.status_code == 200, queued.text
    body = queued.json()
    assert body["status"] == "queued"
    assert body["emailed"] is False
    assert body["recipient_email"] == FAKE_CPA["email"]
    assert "does not send" in body["note"].lower() or "does not email" in body["note"].lower()

    with db.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT account_id, month, recipient_name, recipient_email, status, sent_at
                FROM accountant_outbox
                """
            )
        ).mappings().all()
    assert len(rows) == 1
    assert rows[0]["account_id"] == shop
    assert rows[0]["month"] == MONTH
    assert rows[0]["recipient_name"] == FAKE_CPA["name"]
    assert rows[0]["recipient_email"] == FAKE_CPA["email"]
    assert rows[0]["status"] == "queued"
    assert rows[0]["sent_at"] is None

    with pytest.raises(httpx.HTTPStatusError) as caught:
        send_package_to_accountant(_agent_client(client), {"account_id": shop, "month": MONTH})
    assert caught.value.response.status_code == 403
    assert caught.value.response.json() == OWNER_WRITE_REFUSAL
    with db.connect() as conn:
        count = conn.execute(text("SELECT COUNT(*) FROM accountant_outbox")).scalar_one()
    assert count == 1

    source = "\n".join(
        path.read_text(encoding="utf-8")
        for path in (
            Path(__file__).resolve().parents[1] / "app" / "domain" / "month_package.py",
            Path(__file__).resolve().parents[1] / "app" / "routers" / "month_package.py",
            Path(__file__).resolve().parents[2] / "mcp-server" / "src" / "tools.py",
        )
    ).lower()
    for needle in ("smtplib", "sendgrid", "mailgun", "boto3"):
        assert needle not in source


def test_month_package_mcp_schemas_are_complete() -> None:
    tools = {tool.name: tool for tool in tool_definitions()}
    expected = {
        "export_month_package": {"account_id", "month"},
        "send_package_to_accountant": {"account_id", "month"},
        "answer_cpa_followup": {"account_id", "question_type", "period"},
    }
    for name, required in expected.items():
        tool = tools[name]
        schema = tool.inputSchema
        assert schema["type"] == "object"
        assert schema.get("additionalProperties") is not True
        properties = schema["properties"]
        assert set(properties) >= required
        assert set(schema["required"]) >= required
        for key in required:
            assert properties[key]["type"]
            assert properties[key].get("description") or key in {"account_id"}
        assert properties["account_id"]["type"] == "integer"
    question = tools["answer_cpa_followup"].inputSchema["properties"]["question_type"]
    assert set(question["enum"]) == {"1099_vendors", "refunds_net", "owner_draws"}


def test_owner_draw_personal_counts_and_operating_payees_are_not_1099(
    client: TestClient, db: Engine
) -> None:
    headers = _admin_headers(client)
    shop = _seed_account(db, "FAKE DRAW SHOP")
    rows = [
        {"amount": "-400.00", "occurred_on": "2026-10-11", "payee": "FAKE ATM", "category": "Owner Draw / Personal"},
        {"amount": "-1500.00", "occurred_on": "2026-10-12", "payee": "FAKE TRANSFER TO OWNER", "category": "Owner Draw / Personal"},
        {"amount": "-2400.00", "occurred_on": "2026-10-15", "payee": "FAKEPAY PAYROLL", "category": "Payroll"},
        {"amount": "-700.00", "occurred_on": "2026-10-20", "payee": "FL DEPT REVENUE SALES TAX", "category": "Sales Tax"},
        {"amount": "-600.00", "occurred_on": "2026-10-14", "payee": "FAKE BOOTH RENTAL", "category": "Rent"},
        {"amount": "-300.00", "occurred_on": "2026-10-18", "payee": "VENMO TO FAKE SPOUSE", "category": "Owner Draw / Personal"},
        {"amount": "-900.00", "occurred_on": "2026-10-16", "payee": "ZELLE TO FAKE DESIGNER", "category": "Contract Labor (1099)"},
        {"amount": "-650.00", "occurred_on": "2026-10-17", "payee": "CHECK 1042 FAKE CONTRACTOR"},
    ]
    for row in rows:
        _post_row(client, headers, shop, row)
    package = _package(client, shop)
    assert _money(package["owner_draws"]["total"]) == Decimal("2200.00")
    vendors = {row["payee"] for row in package["candidates_1099"]["vendors"]}
    assert vendors == {"ZELLE TO FAKE DESIGNER", "CHECK 1042 FAKE CONTRACTOR"}
    followup = client.get(
        f"/api/accounts/{shop}/cpa-followup",
        headers=headers,
        params={"question_type": "owner_draws", "period": MONTH},
    )
    assert followup.status_code == 200, followup.text
    assert _money(followup.json()["total"]) == Decimal("2200.00")
