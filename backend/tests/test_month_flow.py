"""NMR-390 / NMR-415: month income vs expenses on the envelopes snapshot.

Income is cash in for the selected account: pay plus destination-account
inbound transfers (amount > 0). Ready to assign still uses `_month_income`,
which excludes linked transfer inflows (NMR-381). Expenses are envelope
spent excluding Transfer — same non-spend convention as Where-it-went /
leftover. Net = income − expenses. Outbound transfers are not income.

Status labels: cleared / planned / mixed from posted vs planned rows.
Debt-tagged planned spend stays out of expenses until cleared.

NMR-461: From last month + Income − Expenses + labeled adjustments
= To next month. Adjustments name transfers, uncategorized rows,
planned debt, planned rows that are not in a closed month's cash,
and a statement plug. Ready to assign is a separate formula.
"""

from datetime import date
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine

from app.domain.balance import available, projected
from tests.test_budget_month_lifecycle import _freeze_business_today
from tests.test_envelopes import _admin_headers, _assign, _envelopes, _income, _seed_account
from tests.test_housing_rollover import _income_amount
from tests.test_transfer_rta import _seed_account as _seed_named_account
from tests.test_transfer_rta import _transfer


def _spend(
    client: TestClient,
    headers: dict[str, str],
    account_id: int,
    *,
    amount: str,
    occurred_on: str,
    payee: str,
    category: str,
    status: str = "cleared",
    debt_id: int | None = None,
) -> None:
    payload = {
        "account_id": account_id,
        "amount": f"-{amount}",
        "occurred_on": occurred_on,
        "payee": payee,
        "status": status,
        "splits": [{"category": category, "amount": amount}],
    }
    if debt_id is not None:
        payload["debt_id"] = debt_id
    created = client.post("/api/ledger", headers=headers, json=payload)
    assert created.status_code == 200, created.text


def test_month_budget_reports_income_expenses_and_net(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income(client, headers, account_id, "2026-09-01")
    _assign(client, headers, account_id, "2026-09", "800.00")
    _spend(
        client,
        headers,
        account_id,
        amount="500.00",
        occurred_on="2026-09-08",
        payee="Costco",
        category="Groceries",
    )
    _spend(
        client,
        headers,
        account_id,
        amount="200.00",
        occurred_on="2026-09-12",
        payee="Dinner",
        category="Dining",
        status="planned",
    )
    body = _envelopes(client, headers, account_id, "2026-09")
    assert Decimal(str(body["month_income"])) == Decimal("3000.00")
    assert Decimal(str(body["month_expenses"])) == Decimal("700.00")
    assert Decimal(str(body["month_net"])) == Decimal("2300.00")
    assert body["income_status"] == "cleared"
    assert body["expense_status"] == "mixed"


def test_month_flow_excludes_linked_transfers_and_other_months(
    client: TestClient, db: Engine
) -> None:
    checking = _seed_named_account(db, "Checking")
    savings = _seed_named_account(db, "Savings", "savings")
    headers = _admin_headers(client)
    _income(client, headers, checking, "2026-08-01")
    _income(client, headers, checking, "2026-09-01")
    _assign(client, headers, checking, "2026-09", "400.00")
    _spend(
        client,
        headers,
        checking,
        amount="125.00",
        occurred_on="2026-09-10",
        payee="Publix",
        category="Groceries",
    )
    _transfer(
        client,
        headers,
        checking,
        savings,
        "250.00",
        "2026-09-15",
        dest_name="Savings",
    )
    september = _envelopes(client, headers, checking, "2026-09")
    assert Decimal(str(september["month_income"])) == Decimal("3000.00")
    assert Decimal(str(september["month_expenses"])) == Decimal("125.00")
    assert Decimal(str(september["month_net"])) == Decimal("2875.00")
    transfer = next(row for row in september["envelopes"] if row["category"] == "Transfer")
    assert Decimal(str(transfer["spent"])) == Decimal("250.00")
    august = _envelopes(client, headers, checking, "2026-08")
    assert Decimal(str(august["month_income"])) == Decimal("3000.00")
    assert Decimal(str(august["month_expenses"])) == Decimal("0.00")
    assert Decimal(str(august["month_net"])) == Decimal("3000.00")
    assert august["income_status"] == "cleared"
    assert august["expense_status"] == "cleared"
    savings_september = _envelopes(client, headers, savings, "2026-09")
    assert Decimal(str(savings_september["month_income"])) == Decimal("250.00")
    assert Decimal(str(savings_september["month_expenses"])) == Decimal("0.00")
    assert Decimal(str(savings_september["month_net"])) == Decimal("250.00")
    assert Decimal(str(savings_september["ready_to_assign"])) == Decimal("0.00")


def test_month_flow_includes_destination_inbound_transfer(client: TestClient, db: Engine) -> None:
    """CEO hit: Personal Savings inbound +150 must show in Month Flow, not RTA."""
    checking = _seed_named_account(db, "Personal Checking")
    savings = _seed_named_account(db, "Personal Savings", "savings")
    headers = _admin_headers(client)
    _transfer(
        client,
        headers,
        checking,
        savings,
        "150.00",
        "2026-09-18",
        dest_name="Personal Savings",
    )
    _spend(
        client,
        headers,
        savings,
        amount="8.00",
        occurred_on="2026-09-15",
        payee="Monthly Maintenance Fee",
        category="Bank Fees",
    )
    savings_flow = _envelopes(client, headers, savings, "2026-09")
    assert Decimal(str(savings_flow["month_income"])) == Decimal("150.00")
    assert Decimal(str(savings_flow["month_expenses"])) == Decimal("8.00")
    assert Decimal(str(savings_flow["month_net"])) == Decimal("142.00")
    assert savings_flow["income_status"] == "cleared"
    assert savings_flow["expense_status"] == "cleared"
    assert Decimal(str(savings_flow["ready_to_assign"])) == Decimal("-8.00")
    checking_flow = _envelopes(client, headers, checking, "2026-09")
    assert Decimal(str(checking_flow["month_income"])) == Decimal("0.00")
    assert Decimal(str(checking_flow["month_expenses"])) == Decimal("0.00")
    assert Decimal(str(checking_flow["month_net"])) == Decimal("0.00")
    assert Decimal(str(checking_flow["ready_to_assign"])) == Decimal("0.00")


def test_month_flow_planned_income_and_debt_planned_spend(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    planned = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "1800.00",
            "occurred_on": "2026-09-20",
            "payee": "Payroll",
            "status": "planned",
        },
    )
    assert planned.status_code == 200, planned.text
    _assign(client, headers, account_id, "2026-09", "95.00", category="Debt")
    created = client.post(
        "/api/debts",
        headers=headers,
        json={
            "name": "Chase Sapphire",
            "type": "credit_card",
            "current_balance": "100.00",
            "apr": "22.90",
            "minimum_payment": "25.00",
            "due_day": 18,
            "funding_account_id": account_id,
        },
    )
    assert created.status_code == 200, created.text
    _spend(
        client,
        headers,
        account_id,
        amount="40.00",
        occurred_on="2026-09-18",
        payee="Chase Sapphire",
        category="Debt",
        status="planned",
        debt_id=created.json()["id"],
    )
    _spend(
        client,
        headers,
        account_id,
        amount="22.00",
        occurred_on="2026-09-19",
        payee="Pharmacy",
        category="Health",
        status="planned",
    )
    body = _envelopes(client, headers, account_id, "2026-09")
    assert Decimal(str(body["month_income"])) == Decimal("1800.00")
    assert Decimal(str(body["month_expenses"])) == Decimal("22.00")
    assert Decimal(str(body["month_net"])) == Decimal("1778.00")
    assert body["income_status"] == "planned"
    assert body["expense_status"] == "planned"


def _income_payees(body: dict) -> list[str]:
    return [row["payee"] for row in body["income_activity"]]


def test_month_budget_lists_income_activity_rows(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _income(client, headers, account_id, "2026-09-01")
    planned = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "1800.00",
            "occurred_on": "2026-09-20",
            "payee": "Payroll",
            "status": "planned",
        },
    )
    assert planned.status_code == 200, planned.text
    _spend(
        client,
        headers,
        account_id,
        amount="40.00",
        occurred_on="2026-09-08",
        payee="Costco",
        category="Groceries",
    )
    body = _envelopes(client, headers, account_id, "2026-09")
    assert Decimal(str(body["month_income"])) == Decimal("4800.00")
    payees = _income_payees(body)
    assert payees == ["Paycheck", "Payroll"]
    assert Decimal(str(body["income_activity"][0]["amount"])) == Decimal("3000.00")
    assert body["income_activity"][0]["occurred_on"] == "2026-09-01"
    assert body["income_activity"][0]["status"] == "cleared"
    assert body["income_activity"][1]["status"] == "planned"
    assert Decimal(str(body["income_activity"][1]["amount"])) == Decimal("1800.00")
    assert sum(Decimal(str(row["amount"])) for row in body["income_activity"]) == Decimal(
        str(body["month_income"])
    )
    assert "Costco" not in payees


def test_income_activity_includes_inbound_transfer_not_outbound(
    client: TestClient, db: Engine
) -> None:
    checking = _seed_named_account(db, "Checking")
    savings = _seed_named_account(db, "Savings", "savings")
    headers = _admin_headers(client)
    _income(client, headers, checking, "2026-09-01")
    _transfer(
        client,
        headers,
        checking,
        savings,
        "250.00",
        "2026-09-15",
        dest_name="Savings",
    )
    checking_body = _envelopes(client, headers, checking, "2026-09")
    assert Decimal(str(checking_body["month_income"])) == Decimal("3000.00")
    assert _income_payees(checking_body) == ["Paycheck"]
    assert all(Decimal(str(row["amount"])) > 0 for row in checking_body["income_activity"])
    savings_body = _envelopes(client, headers, savings, "2026-09")
    assert Decimal(str(savings_body["month_income"])) == Decimal("250.00")
    assert len(savings_body["income_activity"]) == 1
    inbound = savings_body["income_activity"][0]
    assert Decimal(str(inbound["amount"])) == Decimal("250.00")
    assert inbound["status"] == "cleared"
    assert Decimal(str(savings_body["from_last_month"])) == Decimal("0.00")


def _adjustments(body: dict) -> dict[str, dict]:
    return {row["key"]: row for row in body["flow_adjustments"]}


def _signed_adjustment(row: dict) -> Decimal:
    amount = Decimal(str(row["amount"]))
    return amount if row["direction"] == "in" else -amount


def assert_month_flow_reconciles(body: dict) -> None:
    """From last month + income − expenses + labeled adjustments = to next month."""
    total = (
        Decimal(str(body["from_last_month"]))
        + Decimal(str(body["month_income"]))
        - Decimal(str(body["month_expenses"]))
    )
    for row in body["flow_adjustments"]:
        total += _signed_adjustment(row)
    assert total == Decimal(str(body["to_next_month"]))


def _uncategorized(
    client: TestClient,
    headers: dict[str, str],
    account_id: int,
    *,
    amount: str,
    occurred_on: str,
    payee: str,
    status: str = "cleared",
) -> None:
    created = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": amount,
            "occurred_on": occurred_on,
            "payee": payee,
            "status": status,
        },
    )
    assert created.status_code == 200, created.text


def _planned_income(
    client: TestClient,
    headers: dict[str, str],
    account_id: int,
    *,
    amount: str,
    occurred_on: str,
    payee: str,
) -> None:
    created = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": amount,
            "occurred_on": occurred_on,
            "payee": payee,
            "status": "planned",
        },
    )
    assert created.status_code == 200, created.text


def _record_statement(
    client: TestClient,
    headers: dict[str, str],
    account_id: int,
    *,
    period_end: str,
    ending_balance: str,
    import_key: str,
) -> None:
    recorded = client.post(
        "/api/statements",
        headers=headers,
        json={
            "account_id": account_id,
            "period_end": period_end,
            "ending_balance": ending_balance,
            "import_key": import_key,
        },
    )
    assert recorded.status_code == 200, recorded.text


def test_closed_month_flow_reconciles_transfers_uncategorized_and_statement(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    """Closed cash walk hits the month-end statement, with the gap labeled.

    July ends at 1,500. August books 1,000 income, 200 cleared spend,
    40 planned spend, a 300 transfer out, and 17.23 uncategorized.
    The unposted dinner is not inside the Aug 31 statement, so available
    is 1,860. The statement still plugs 82.77 against the cleared ledger.
    """
    _freeze_business_today(monkeypatch, date(2026, 9, 24))
    account_id = _seed_account(db)
    savings = _seed_named_account(db, "Savings", "savings")
    headers = _admin_headers(client)
    _income_amount(client, headers, account_id, "2026-07-02", "2000.00")
    _spend(
        client,
        headers,
        account_id,
        amount="500.00",
        occurred_on="2026-07-18",
        payee="July Groceries",
        category="Groceries",
    )
    _income_amount(client, headers, account_id, "2026-08-01", "1000.00")
    _spend(
        client,
        headers,
        account_id,
        amount="200.00",
        occurred_on="2026-08-08",
        payee="Costco",
        category="Groceries",
    )
    _spend(
        client,
        headers,
        account_id,
        amount="40.00",
        occurred_on="2026-08-20",
        payee="Dinner",
        category="Dining",
        status="planned",
    )
    _transfer(
        client,
        headers,
        account_id,
        savings,
        "300.00",
        "2026-08-12",
        dest_name="Savings",
    )
    _uncategorized(
        client,
        headers,
        account_id,
        amount="-17.23",
        occurred_on="2026-08-14",
        payee="Mystery",
    )
    _record_statement(
        client,
        headers,
        account_id,
        period_end="2026-08-31",
        ending_balance="1900.00",
        import_key="checking-2026-08-stmt",
    )

    august = _envelopes(client, headers, account_id, "2026-08")
    september = _envelopes(client, headers, account_id, "2026-09")
    with db.connect() as conn:
        july_cash = available(conn, account_id, date(2026, 7, 31), today=date(2026, 9, 24))
        august_cash = available(conn, account_id, date(2026, 8, 31), today=date(2026, 9, 24))

    assert july_cash == Decimal("1500.00")
    assert august_cash == Decimal("1860.00")
    assert Decimal(str(august["from_last_month"])) == july_cash
    assert Decimal(str(august["to_next_month"])) == august_cash
    assert Decimal(str(september["from_last_month"])) == Decimal(str(august["to_next_month"]))
    assert Decimal(str(august["month_income"])) == Decimal("1000.00")
    assert Decimal(str(august["income_cleared"])) == Decimal("1000.00")
    assert Decimal(str(august["income_planned"])) == Decimal("0.00")
    assert Decimal(str(august["month_expenses"])) == Decimal("240.00")
    assert Decimal(str(august["expense_cleared"])) == Decimal("200.00")
    assert Decimal(str(august["expense_planned"])) == Decimal("40.00")
    assert Decimal(str(august["month_net"])) == Decimal("760.00")
    assert august["expense_status"] == "mixed"

    rows = _adjustments(august)
    assert rows["transfers"]["label"] == "Transfers"
    assert rows["transfers"]["direction"] == "out"
    assert rows["transfers"]["chip"] == "Cleared"
    assert Decimal(str(rows["transfers"]["amount"])) == Decimal("300.00")
    assert rows["uncategorized"]["label"] == "Uncategorized"
    assert rows["uncategorized"]["direction"] == "out"
    assert rows["uncategorized"]["chip"] == "Cleared"
    assert Decimal(str(rows["uncategorized"]["amount"])) == Decimal("17.23")
    assert "planned_not_cleared" not in rows
    assert rows["statement"]["label"] == "Statement adjustment"
    assert rows["statement"]["direction"] == "out"
    assert rows["statement"]["chip"] == "Cash"
    assert Decimal(str(rows["statement"]["amount"])) == Decimal("82.77")
    assert "planned_debt" not in rows
    assert_month_flow_reconciles(august)
    assert Decimal(str(august["ready_to_assign"])) == Decimal("2300.00")
    assert Decimal(str(august["ready_to_assign"])) != Decimal(str(august["to_next_month"]))


def test_live_month_flow_reconciles_cleared_planned_transfers_and_uncategorized(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    """Live month keeps cleared and planned in the walk because projected does.

    Prior cash is 1,000. September adds cleared and planned income, cleared
    and planned expenses, a transfer, uncategorized rows, and planned debt.
    Planned debt stays out of Expenses and out of Ready to assign.
    """
    today = date(2026, 9, 24)
    _freeze_business_today(monkeypatch, today)
    checking = _seed_named_account(db, "Personal Checking")
    savings = _seed_named_account(db, "Personal Savings", "savings")
    headers = _admin_headers(client)
    _income_amount(client, headers, checking, "2026-08-01", "1000.00")
    _income_amount(client, headers, checking, "2026-09-01", "500.00", payee="Paycheck")
    _planned_income(
        client,
        headers,
        checking,
        amount="125.00",
        occurred_on="2026-09-28",
        payee="Payroll",
    )
    _spend(
        client,
        headers,
        checking,
        amount="80.00",
        occurred_on="2026-09-05",
        payee="Costco",
        category="Groceries",
    )
    _spend(
        client,
        headers,
        checking,
        amount="30.00",
        occurred_on="2026-09-20",
        payee="Market",
        category="Groceries",
        status="planned",
    )
    created = client.post(
        "/api/debts",
        headers=headers,
        json={
            "name": "Chase Sapphire",
            "type": "credit_card",
            "current_balance": "100.00",
            "apr": "22.90",
            "minimum_payment": "25.00",
            "due_day": 18,
            "funding_account_id": checking,
        },
    )
    assert created.status_code == 200, created.text
    _spend(
        client,
        headers,
        checking,
        amount="45.00",
        occurred_on="2026-09-18",
        payee="Chase Sapphire",
        category="Debt",
        status="planned",
        debt_id=created.json()["id"],
    )
    _transfer(
        client,
        headers,
        checking,
        savings,
        "60.00",
        "2026-09-10",
        dest_name="Personal Savings",
    )
    _uncategorized(
        client,
        headers,
        checking,
        amount="-10.00",
        occurred_on="2026-09-12",
        payee="Unknown",
    )
    _uncategorized(
        client,
        headers,
        checking,
        amount="-7.00",
        occurred_on="2026-09-22",
        payee="Unknown later",
        status="planned",
    )

    august = _envelopes(client, headers, checking, "2026-08")
    september = _envelopes(client, headers, checking, "2026-09")
    with db.connect() as conn:
        september_cash = projected(conn, checking, date(2026, 9, 30), today=today)

    assert Decimal(str(august["to_next_month"])) == Decimal("1000.00")
    assert Decimal(str(september["from_last_month"])) == Decimal(str(august["to_next_month"]))
    assert september_cash == Decimal("1393.00")
    assert Decimal(str(september["to_next_month"])) == september_cash
    assert Decimal(str(september["month_income"])) == Decimal("625.00")
    assert Decimal(str(september["income_cleared"])) == Decimal("500.00")
    assert Decimal(str(september["income_planned"])) == Decimal("125.00")
    assert Decimal(str(september["month_expenses"])) == Decimal("110.00")
    assert Decimal(str(september["expense_cleared"])) == Decimal("80.00")
    assert Decimal(str(september["expense_planned"])) == Decimal("30.00")
    assert september["income_status"] == "mixed"
    assert september["expense_status"] == "mixed"
    assert Decimal(str(september["month_net"])) == Decimal("515.00")

    rows = _adjustments(september)
    assert rows["transfers"]["label"] == "Transfers"
    assert rows["transfers"]["direction"] == "out"
    assert Decimal(str(rows["transfers"]["amount"])) == Decimal("60.00")
    assert rows["uncategorized"]["label"] == "Uncategorized"
    assert rows["uncategorized"]["direction"] == "out"
    assert rows["uncategorized"]["chip"] == "Cleared and planned"
    assert Decimal(str(rows["uncategorized"]["amount"])) == Decimal("17.00")
    assert rows["planned_debt"]["label"] == "Planned debt"
    assert rows["planned_debt"]["direction"] == "out"
    assert rows["planned_debt"]["chip"] == "Planned"
    assert Decimal(str(rows["planned_debt"]["amount"])) == Decimal("45.00")
    # The planned 125 income is dated after today, so ending cash already
    # counts it. Nothing to back out.
    assert "planned_not_cleared" not in rows
    assert "statement" not in rows
    assert_month_flow_reconciles(september)
    assert Decimal(str(september["ready_to_assign"])) == Decimal("1545.00")
    assert Decimal(str(september["ready_to_assign"])) != Decimal(str(september["to_next_month"]))

    savings_flow = _envelopes(client, headers, savings, "2026-09")
    assert Decimal(str(savings_flow["month_income"])) == Decimal("60.00")
    assert Decimal(str(savings_flow["ready_to_assign"])) == Decimal("0.00")
    assert Decimal(str(savings_flow["from_last_month"])) == Decimal("0.00")
    assert Decimal(str(savings_flow["to_next_month"])) == Decimal("60.00")
    assert savings_flow["flow_adjustments"] == []
    assert_month_flow_reconciles(savings_flow)
