"""Idempotent demo household for testers and VM look-sign / smoke sessions.

Login is the bootstrap admin from env (`.env` / compose). The seed
adds Personal Checking, Reserve Savings, Wallet, envelopes, ledger (cleared +
processing + planned), scheduled templates, debts, and a viewer so Manage
Users is not empty.

    cd backend
    python -m app.demo_seed

Pass ``--balanced-rta`` (or ``NMR_DEMO_BALANCED_RTA=1``) to sweep leftover
Ready to assign into Savings so Home / Budget open at $0 celebration.

Pass ``--demo-profile paycheck-to-paycheck`` for a tight family household.
The default profile is unchanged.
"""

from __future__ import annotations

import argparse
import os
import secrets
import sys
from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
from dotenv import load_dotenv

from app.domain.balance import business_today

DEMO_CHECKING = "Personal Checking"
DEMO_SAVINGS = "Reserve Savings"
DEMO_CASH = "Wallet"
P2P_CHECKING = "Household Checking"
P2P_SAVINGS = "Household Savings"
P2P_PROFILE = "paycheck-to-paycheck"
DEFAULT_PROFILE = "default"
DEMO_VIEWER_USERNAME = "lola"
DEMO_VIEWER_EMAIL = "lola@example.com"


def demo_viewer_password() -> str:
    """Viewer password from the environment, or a generated one for this process.

    The value is not a committed literal, so a public export does not ship it.
    """
    raw = (os.environ.get("NMR_DEMO_VIEWER_PASSWORD") or "").strip()
    if raw:
        return raw
    generated = secrets.token_urlsafe(18)
    os.environ["NMR_DEMO_VIEWER_PASSWORD"] = generated
    return generated

CLEARED_IMPORT_KEY = "demo-household-cleared-v1"
PROCESSING_IMPORT_KEY = "demo-household-processing-v1"
RUNWAY_HISTORY_IMPORT_KEY = "demo-household-runway-history-v1"
RUNWAY_FILL_IMPORT_KEY = "demo-household-runway-fill-v1"
CHECKING_STATEMENT_KEY = "demo-household-checking-statement-v1"
SAVINGS_STATEMENT_KEY = "demo-household-savings-statement-v1"
CASH_STATEMENT_KEY = "demo-household-cash-statement-v1"


def _require(response: Any, action: str) -> Any:
    status = getattr(response, "status_code", None)
    if status is None or status >= 400:
        detail = getattr(response, "text", response)
        raise RuntimeError(f"{action} failed ({status}): {detail}")
    return response.json()


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _month_day(today: date, day: int) -> date:
    last = monthrange(today.year, today.month)[1]
    return today.replace(day=min(max(day, 1), last, today.day))


def _next_on_or_after(today: date, day: int) -> date:
    last = monthrange(today.year, today.month)[1]
    candidate = today.replace(day=min(day, last))
    if candidate > today:
        return candidate
    if today.month == 12:
        nxt = date(today.year + 1, 1, 1)
    else:
        nxt = date(today.year, today.month + 1, 1)
    return nxt.replace(day=min(day, monthrange(nxt.year, nxt.month)[1]))


def _first_of_next_month(today: date) -> date:
    if today.month == 12:
        return date(today.year + 1, 1, 1)
    return date(today.year, today.month + 1, 1)


def _account_by_name(accounts: list[dict[str, Any]], name: str) -> dict[str, Any] | None:
    return next((row for row in accounts if row["name"] == name), None)


def _login(client: Any, username: str, password: str) -> dict[str, str]:
    body = _require(
        client.post("/api/auth/login", json={"username": username, "password": password}),
        "login",
    )
    return _headers(body["access_token"])


def _get_or_create_account(client: Any, headers: dict[str, str], name: str, account_type: str) -> int:
    listed = _require(client.get("/api/accounts", headers=headers), "list accounts")["accounts"]
    existing = _account_by_name(listed, name)
    if existing:
        return int(existing["id"])
    created = _require(
        client.post("/api/accounts", headers=headers, json={"name": name, "type": account_type}),
        f"create {name}",
    )
    return int(created["id"])


def _record_statement(
    client: Any,
    headers: dict[str, str],
    account_id: int,
    period_end: date,
    ending_balance: str,
    import_key: str,
) -> None:
    _require(
        client.post(
            "/api/statements",
            headers=headers,
            json={
                "account_id": account_id,
                "period_end": period_end.isoformat(),
                "ending_balance": ending_balance,
                "import_key": import_key,
            },
        ),
        f"statement {import_key}",
    )


def _batch(
    client: Any,
    headers: dict[str, str],
    account_id: int,
    import_key: str,
    default_status: str,
    entries: list[dict[str, Any]],
) -> None:
    _require(
        client.post(
            "/api/ledger/batch",
            headers=headers,
            json={
                "account_id": account_id,
                "import_key": import_key,
                "default_status": default_status,
                "entries": entries,
            },
        ),
        f"ledger batch {import_key}",
    )


def _runway_history(today: date) -> list[dict[str, Any]]:
    """Cleared groceries and fuel on or before the statement. Available stays put.

    Eight weekly trips give the runway a trailing average without touching
    this month's envelopes or Ready to assign.
    """
    period_end = today.replace(day=1) - timedelta(days=1)
    lookback = today - timedelta(days=89)
    dates: list[date] = []
    cursor = period_end - timedelta(days=3)
    while cursor >= lookback and len(dates) < 8:
        dates.append(cursor)
        cursor -= timedelta(days=7)
    rows: list[dict[str, Any]] = []
    for index, occurred in enumerate(dates):
        iso = occurred.isoformat()
        rows.append(
            {
                "client_id": f"runway-groceries-{index}",
                "payee": "Corner Market",
                "amount": "-150.00",
                "occurred_on": iso,
                "posted_on": iso,
                "splits": [{"category": "Groceries", "amount": "150.00"}],
            }
        )
        rows.append(
            {
                "client_id": f"runway-fuel-{index}",
                "payee": "Fuel Stop",
                "amount": "-40.00",
                "occurred_on": iso,
                "posted_on": iso,
                "splits": [{"category": "Vehicle", "amount": "40.00"}],
            }
        )
    return rows


def _tighten_runway_pattern(client: Any, headers: dict[str, str], account_id: int, today: date) -> None:
    """Spend assigned envelopes down and hold Ready to assign for the next rent.

    Suggestions only live in the runway response. This adjusts the synthetic
    household so those cards apply. It does not run during a read.
    """
    month = today.strftime("%Y-%m")
    budget = _require(
        client.get(
            "/api/envelopes",
            headers=headers,
            params={"account_id": account_id, "month": month},
        ),
        "envelopes for runway pattern",
    )
    scheduled = _require(
        client.get("/api/scheduled", headers=headers, params={"account_id": account_id}),
        "scheduled for runway pattern",
    )["scheduled"]
    rent = next((row for row in scheduled if row["payee"] == "Rent" and _money(row["amount"]) < 0), None)
    rent_amount = abs(_money(rent["amount"])) if rent else Decimal("0.00")
    entries: list[dict[str, Any]] = []
    iso = today.isoformat()
    for row in budget.get("envelopes") or []:
        category = str(row["category"])
        if category in {"Transfer", "Income"}:
            continue
        assigned = _money(row["assigned"])
        remaining = _money(row["remaining"])
        if assigned <= 0:
            continue
        cap = (assigned * Decimal("0.10")).quantize(Decimal("0.01"))
        if remaining > cap:
            spend = (remaining - cap).quantize(Decimal("0.01"))
            entries.append(
                {
                    "client_id": f"runway-fill-{category.lower().replace(' ', '-')}",
                    "payee": "Pattern fill",
                    "amount": f"-{spend:.2f}",
                    "occurred_on": iso,
                    "posted_on": iso,
                    "splits": [{"category": category, "amount": f"{spend:.2f}"}],
                }
            )
    ready = _money(budget["ready_to_assign"])
    carried = _money(budget.get("from_last_month") or "0")
    held = (rent_amount - Decimal("50.00")).quantize(Decimal("0.01"))
    # Ready to assign includes the opening cash. Spending that would empty
    # checking. Only this month's surplus, above one rent, is spent down.
    surplus = (ready - carried).quantize(Decimal("0.01"))
    if rent_amount > 0 and surplus > held and held > CASH_FLOOR_HOLD:
        extra = (surplus - held).quantize(Decimal("0.01"))
        entries.append(
            {
                "client_id": "runway-fill-rta-rent",
                "payee": "Pattern pantry",
                "amount": f"-{extra:.2f}",
                "occurred_on": iso,
                "posted_on": iso,
                "splits": [{"category": "Groceries", "amount": f"{extra:.2f}"}],
            }
        )
    if entries:
        _batch(client, headers, account_id, RUNWAY_FILL_IMPORT_KEY, "cleared", entries)


CASH_FLOOR_HOLD = Decimal("50.00")


def _money(value: Any) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.01"))


def _demo_balanced_rta_requested(flag: bool) -> bool:
    if flag:
        return True
    return os.environ.get("NMR_DEMO_BALANCED_RTA", "").strip().lower() in {"1", "true", "yes"}


def _sweep_ready_to_assign(
    client: Any,
    headers: dict[str, str],
    account_id: int,
    month: str,
    category: str = "Savings",
) -> None:
    budget = _require(
        client.get(
            "/api/envelopes",
            headers=headers,
            params={"account_id": account_id, "month": month},
        ),
        "envelopes for rta sweep",
    )
    remaining = _money(budget["ready_to_assign"])
    if remaining <= 0:
        return
    current = Decimal("0.00")
    for row in budget.get("envelopes") or []:
        if row["category"] == category:
            current = _money(row["assigned"])
            break
    assigned = (current + remaining).quantize(Decimal("0.01"))
    _put_envelope(client, headers, account_id, month, category, f"{assigned:.2f}")


def _put_envelope(
    client: Any,
    headers: dict[str, str],
    account_id: int,
    month: str,
    category: str,
    assigned: str,
) -> None:
    _require(
        client.put(
            "/api/envelopes",
            headers=headers,
            json={
                "account_id": account_id,
                "month": month,
                "category": category,
                "assigned": assigned,
            },
        ),
        f"assign {category}",
    )


def _ensure_scheduled(
    client: Any,
    headers: dict[str, str],
    account_id: int,
    payload: dict[str, Any],
) -> None:
    listed = _require(
        client.get("/api/scheduled", headers=headers, params={"account_id": account_id}),
        "list scheduled",
    )["scheduled"]
    existing = next((row for row in listed if row["payee"] == payload["payee"]), None)
    if existing is None:
        _require(client.post("/api/scheduled", headers=headers, json=payload), f"schedule {payload['payee']}")
        return
    if payload.get("cadence") and existing.get("cadence") != payload["cadence"]:
        patch: dict[str, Any] = {"cadence": payload["cadence"]}
        if payload.get("next_date"):
            patch["next_date"] = payload["next_date"]
        if payload.get("day_of_month") is not None:
            patch["day_of_month"] = payload["day_of_month"]
        _require(
            client.patch(f"/api/scheduled/{existing['id']}", headers=headers, json=patch),
            f"heal {payload['payee']} cadence",
        )


def _ensure_debt(client: Any, headers: dict[str, str], payload: dict[str, Any]) -> int:
    listed = _require(client.get("/api/debts?view=all", headers=headers), "list debts")["debts"]
    existing = next((row for row in listed if row["name"] == payload["name"]), None)
    if existing:
        return int(existing["id"])
    created = _require(client.post("/api/debts", headers=headers, json=payload), f"debt {payload['name']}")
    return int(created["id"])


def _ensure_viewer(client: Any, headers: dict[str, str], account_ids: list[int]) -> None:
    listed = _require(client.get("/api/admin/users", headers=headers), "list users")["users"]
    existing = next((row for row in listed if row["username"] == DEMO_VIEWER_USERNAME), None)
    if existing:
        _require(
            client.patch(
                f"/api/admin/users/{existing['id']}",
                headers=headers,
                json={"account_ids": account_ids},
            ),
            "grant viewer household accounts",
        )
        return
    created = client.post(
        "/api/admin/users",
        headers=headers,
        json={
            "username": DEMO_VIEWER_USERNAME,
            "email": DEMO_VIEWER_EMAIL,
            "password": demo_viewer_password(),
            "role": "viewer",
            "account_ids": account_ids,
        },
    )
    if created.status_code == 409:
        return
    _require(created, "create viewer")


def seed_demo_household(
    client: Any,
    *,
    username: str | None = None,
    password: str | None = None,
    balanced_rta: bool = False,
    profile: str | None = None,
) -> dict[str, Any]:
    chosen = (profile or os.environ.get("NMR_DEMO_PROFILE") or DEFAULT_PROFILE).strip() or DEFAULT_PROFILE
    if chosen in {P2P_PROFILE, "paycheck"}:
        return _seed_paycheck_to_paycheck(
            client,
            username=username,
            password=password,
            balanced_rta=balanced_rta,
        )
    if chosen not in {DEFAULT_PROFILE, "household"}:
        raise RuntimeError(
            "unknown demo profile: "
            f"{chosen}. Use default or {P2P_PROFILE}."
        )
    result = _seed_default_household(
        client,
        username=username,
        password=password,
        balanced_rta=balanced_rta,
    )
    result["profile"] = DEFAULT_PROFILE
    return result


def _seed_default_household(
    client: Any,
    *,
    username: str | None = None,
    password: str | None = None,
    balanced_rta: bool = False,
) -> dict[str, Any]:
    username = username or os.environ.get("DEFAULT_ADMIN_USERNAME") or "admin"
    password = password or os.environ.get("DEFAULT_ADMIN_PASSWORD")
    if not password:
        raise RuntimeError("DEFAULT_ADMIN_PASSWORD is required")

    headers = _login(client, username, password)
    listed = _require(client.get("/api/accounts", headers=headers), "list accounts")["accounts"]
    already = _account_by_name(listed, DEMO_CHECKING) is not None

    today = business_today()
    month = today.strftime("%Y-%m")
    period_end = today.replace(day=1) - timedelta(days=1)

    checking_id = _get_or_create_account(client, headers, DEMO_CHECKING, "checking")
    savings_id = _get_or_create_account(client, headers, DEMO_SAVINGS, "savings")
    cash_id = _get_or_create_account(client, headers, DEMO_CASH, "cash")

    _record_statement(client, headers, checking_id, period_end, "4250.00", CHECKING_STATEMENT_KEY)
    _record_statement(client, headers, savings_id, period_end, "8400.00", SAVINGS_STATEMENT_KEY)
    _record_statement(client, headers, cash_id, period_end, "180.00", CASH_STATEMENT_KEY)

    day = _month_day
    cleared = [
        {
            "client_id": "rent",
            "payee": "Rent",
            "amount": "-1650.00",
            "occurred_on": day(today, 1).isoformat(),
            "posted_on": day(today, 1).isoformat(),
            "splits": [{"category": "Housing", "amount": "1650.00"}],
        },
        {
            "client_id": "publix",
            "payee": "Corner Market",
            "amount": "-142.18",
            "occurred_on": day(today, 2).isoformat(),
            "posted_on": day(today, 2).isoformat(),
            "splits": [{"category": "Groceries", "amount": "142.18"}],
        },
        {
            "client_id": "whole-foods",
            "payee": "Green Grocer",
            "amount": "-67.40",
            "occurred_on": day(today, 3).isoformat(),
            "posted_on": day(today, 3).isoformat(),
            "splits": [{"category": "Groceries", "amount": "67.40"}],
        },
        {
            "client_id": "costco",
            "payee": "Warehouse Club",
            "amount": "-214.88",
            "occurred_on": day(today, 4).isoformat(),
            "posted_on": day(today, 4).isoformat(),
            "splits": [{"category": "Groceries", "amount": "214.88"}],
        },
        {
            "client_id": "shell",
            "payee": "Corner Fuel",
            "amount": "-48.20",
            "occurred_on": day(today, 3).isoformat(),
            "posted_on": day(today, 3).isoformat(),
            "splits": [{"category": "Vehicle", "amount": "48.20"}],
        },
        {
            "client_id": "tesla",
            "payee": "Charge Point",
            "amount": "-12.40",
            "occurred_on": day(today, 5).isoformat(),
            "posted_on": day(today, 5).isoformat(),
            "splits": [{"category": "Vehicle", "amount": "12.40"}],
        },
        {
            "client_id": "netflix",
            "payee": "Stream Box",
            "amount": "-15.49",
            "occurred_on": day(today, 1).isoformat(),
            "posted_on": day(today, 1).isoformat(),
            "splits": [{"category": "Entertainment", "amount": "15.49"}],
        },
        {
            "client_id": "duke",
            "payee": "City Power",
            "amount": "-118.00",
            "occurred_on": day(today, 2).isoformat(),
            "posted_on": day(today, 2).isoformat(),
            "splits": [{"category": "Utilities", "amount": "118.00"}],
        },
        {
            "client_id": "chipotle",
            "payee": "Bowl Counter",
            "amount": "-18.65",
            "occurred_on": day(today, 3).isoformat(),
            "posted_on": day(today, 3).isoformat(),
            "splits": [{"category": "Dining", "amount": "18.65"}],
        },
        {
            "client_id": "starbucks",
            "payee": "Morning Cafe",
            "amount": "-6.45",
            "occurred_on": day(today, 5).isoformat(),
            "posted_on": day(today, 5).isoformat(),
            "splits": [{"category": "Dining", "amount": "6.45"}],
        },
    ]
    _batch(client, headers, checking_id, CLEARED_IMPORT_KEY, "cleared", cleared)
    _batch(
        client,
        headers,
        checking_id,
        RUNWAY_HISTORY_IMPORT_KEY,
        "cleared",
        _runway_history(today),
    )

    processing = [
        {
            "client_id": "amazon",
            "payee": "Parcel Shop",
            "amount": "-54.22",
            "occurred_on": today.isoformat(),
            "splits": [{"category": "Household", "amount": "54.22"}],
        },
        {
            "client_id": "cvs",
            "payee": "Corner Pharmacy",
            "amount": "-23.11",
            "occurred_on": (today - timedelta(days=1) if today.day > 1 else today).isoformat(),
            "splits": [{"category": "Health", "amount": "23.11"}],
        },
    ]
    _batch(client, headers, checking_id, PROCESSING_IMPORT_KEY, "planned", processing)

    existing_ledger = _require(
        client.get(
            "/api/ledger",
            headers=headers,
            params={
                "account_id": checking_id,
                "date_from": today.replace(day=1).isoformat(),
                "date_to": (today + timedelta(days=40)).isoformat(),
                "limit": 100,
            },
        ),
        "list ledger",
    )["entries"]
    payees = {row["payee"] for row in existing_ledger}

    if "Transfer to Reserve Savings" not in payees:
        _require(
            client.post(
                "/api/ledger",
                headers=headers,
                json={
                    "account_id": checking_id,
                    "amount": "-200.00",
                    "occurred_on": day(today, 4).isoformat(),
                    "posted_on": day(today, 4).isoformat(),
                    "payee": "Transfer to Reserve Savings",
                    "status": "cleared",
                    "transfer_account_id": savings_id,
                    "splits": [{"category": "Transfer", "amount": "200.00"}],
                },
            ),
            "transfer to savings",
        )

    if today.day >= 3 and "City Wireless" not in payees:
        _require(
            client.post(
                "/api/ledger",
                headers=headers,
                json={
                    "account_id": checking_id,
                    "amount": "-89.00",
                    "occurred_on": day(today, 2).isoformat(),
                    "payee": "City Wireless",
                    "status": "planned",
                    "splits": [{"category": "Utilities", "amount": "89.00"}],
                },
            ),
            "overdue verizon",
        )

    if "Car insurance" not in payees:
        _require(
            client.post(
                "/api/ledger",
                headers=headers,
                json={
                    "account_id": checking_id,
                    "amount": "-128.00",
                    "occurred_on": _next_on_or_after(today, 12).isoformat(),
                    "payee": "Car insurance",
                    "status": "planned",
                    "splits": [{"category": "Vehicle", "amount": "128.00"}],
                },
            ),
            "planned car insurance",
        )

    assignments = {
        "Groceries": "350.00",
        "Housing": "1650.00",
        "Vehicle": "200.00",
        "Dining": "80.00",
        "Entertainment": "16.00",
        "Utilities": "250.00",
        "Household": "80.00",
        "Health": "50.00",
        "Debt": "150.00",
    }
    for category, assigned in assignments.items():
        _put_envelope(client, headers, checking_id, month, category, assigned)

    _ensure_viewer(client, headers, [checking_id, savings_id, cash_id])

    chase_id = _ensure_debt(
        client,
        headers,
        {
            "name": "Harbor Card",
            "type": "credit_card",
            "current_balance": "4215.00",
            "apr": "21.99",
            "minimum_payment": "95.00",
            "due_day": 15,
            "funding_account_id": checking_id,
            "notes": "Demo card",
        },
    )
    _ensure_debt(
        client,
        headers,
        {
            "name": "Car loan",
            "type": "loan",
            "current_balance": "12800.00",
            "apr": "6.49",
            "minimum_payment": "310.00",
            "due_day": 8,
            "funding_account_id": checking_id,
        },
    )
    _ensure_debt(
        client,
        headers,
        {
            "name": "Student loan",
            "type": "student",
            "current_balance": "6400.00",
            "apr": "4.50",
            "minimum_payment": "85.00",
            "due_day": 22,
            "funding_account_id": checking_id,
        },
    )

    refreshed = _require(
        client.get(
            "/api/ledger",
            headers=headers,
            params={
                "account_id": checking_id,
                "date_from": today.replace(day=1).isoformat(),
                "date_to": today.isoformat(),
                "limit": 100,
            },
        ),
        "list ledger for debt attach",
    )["entries"]
    if not any(row.get("payee") == "Harbor Card" for row in refreshed):
        created = _require(
            client.post(
                "/api/ledger",
                headers=headers,
                json={
                    "account_id": checking_id,
                    "amount": "-95.00",
                    "occurred_on": day(today, 1).isoformat(),
                    "posted_on": day(today, 1).isoformat(),
                    "payee": "Harbor Card",
                    "status": "cleared",
                    "splits": [{"category": "Debt", "amount": "95.00"}],
                },
            ),
            "chase payment row",
        )
        _require(
            client.patch(
                f"/api/ledger/{created['entry']['id']}",
                headers=headers,
                json={"debt_id": chase_id},
            ),
            "attach chase payment to debt",
        )

    _ensure_scheduled(
        client,
        headers,
        checking_id,
        {
            "account_id": checking_id,
            "payee": "Rent",
            "amount": "-1650.00",
            "cadence": "monthly",
            "next_date": _first_of_next_month(today).isoformat(),
            "category": "Housing",
        },
    )
    _ensure_scheduled(
        client,
        headers,
        checking_id,
        {
            "account_id": checking_id,
            "payee": "Stream Box",
            "amount": "-15.49",
            "cadence": "monthly",
            "next_date": _first_of_next_month(today).isoformat(),
            "category": "Entertainment",
        },
    )
    _ensure_scheduled(
        client,
        headers,
        checking_id,
        {
            "account_id": checking_id,
            "payee": "Property tax",
            "amount": "-4200.00",
            "cadence": "monthly",
            "next_date": _first_of_next_month(today).isoformat(),
            "category": "Taxes",
        },
    )
    _ensure_scheduled(
        client,
        headers,
        checking_id,
        {
            "account_id": checking_id,
            "payee": "Paycheck",
            "amount": "3200.00",
            # NMR-407: 15th of the month, not every_2_weeks. A 14-day step from
            # Oct 15 minted Oct 29 and doubled October Ready to assign.
            "cadence": "monthly",
            "next_date": _next_on_or_after(today, 15).isoformat(),
            "category": "Income",
        },
    )
    _ensure_scheduled(
        client,
        headers,
        checking_id,
        {
            "account_id": checking_id,
            "payee": "Savings sweep",
            "amount": "-200.00",
            "cadence": "monthly",
            "next_date": _next_on_or_after(today, 4).isoformat(),
            "category": "Transfer",
            "transfer_account_id": savings_id,
        },
    )
    listed_scheduled = _require(
        client.get("/api/scheduled", headers=headers, params={"account_id": checking_id}),
        "list scheduled after create",
    )["scheduled"]
    if not any(row["payee"] == "Gym" for row in listed_scheduled):
        gym = _require(
            client.post(
                "/api/scheduled",
                headers=headers,
                json={
                    "account_id": checking_id,
                    "payee": "Gym",
                    "amount": "-45.00",
                    "cadence": "monthly",
                    "next_date": _next_on_or_after(today, 20).isoformat(),
                    "category": "Health",
                },
            ),
            "schedule gym",
        )
        _require(
            client.patch(f"/api/scheduled/{gym['id']}", headers=headers, json={"active": False}),
            "pause gym",
        )

    if _demo_balanced_rta_requested(balanced_rta):
        _sweep_ready_to_assign(client, headers, checking_id, month)

    # Rent and Stream Box are due on the 1st, which is outside the default
    # 30-day horizon when today is the 1st. Preview, then write the capped window.
    apply_to = (today + timedelta(days=90)).isoformat()
    preview = _require(
        client.post(
            "/api/projection/apply",
            headers=headers,
            json={"account_id": checking_id, "dry_run": True, "to": apply_to},
        ),
        "preview scheduled",
    )
    _require(
        client.post(
            "/api/projection/apply",
            headers=headers,
            json={
                "account_id": checking_id,
                "dry_run": False,
                "to": apply_to,
                "preview_token": preview["preview_token"],
            },
        ),
        "materialize scheduled through the apply window",
    )

    _tighten_runway_pattern(client, headers, checking_id, today)

    return {
        "created": not already,
        "checking_id": checking_id,
        "savings_id": savings_id,
        "cash_id": cash_id,
        "headers": headers,
        "username": username,
    }


def _seed_paycheck_to_paycheck(
    client: Any,
    *,
    username: str | None = None,
    password: str | None = None,
    balanced_rta: bool = False,
) -> dict[str, Any]:
    username = username or os.environ.get("DEFAULT_ADMIN_USERNAME") or "admin"
    password = password or os.environ.get("DEFAULT_ADMIN_PASSWORD")
    if not password:
        raise RuntimeError("DEFAULT_ADMIN_PASSWORD is required")

    headers = _login(client, username, password)
    listed = _require(client.get("/api/accounts", headers=headers), "list accounts")["accounts"]
    already = _account_by_name(listed, P2P_CHECKING) is not None

    today = business_today()
    month = today.strftime("%Y-%m")
    period_end = today.replace(day=1) - timedelta(days=1)

    checking_id = _get_or_create_account(client, headers, P2P_CHECKING, "checking")
    savings_id = _get_or_create_account(client, headers, P2P_SAVINGS, "savings")

    _record_statement(
        client, headers, checking_id, period_end, "640.00", "demo-p2p-checking-statement-v1"
    )
    _record_statement(
        client, headers, savings_id, period_end, "180.00", "demo-p2p-savings-statement-v1"
    )

    day = _month_day
    cleared = [
        {
            "client_id": "p2p-rent",
            "payee": "Rent",
            "amount": "-1450.00",
            "occurred_on": day(today, 1).isoformat(),
            "posted_on": day(today, 1).isoformat(),
            "splits": [{"category": "Housing", "amount": "1450.00"}],
        },
        {
            "client_id": "p2p-groc",
            "payee": "Corner Market",
            "amount": "-86.40",
            "occurred_on": day(today, 2).isoformat(),
            "posted_on": day(today, 2).isoformat(),
            "splits": [{"category": "Groceries", "amount": "86.40"}],
        },
        {
            "client_id": "p2p-fuel",
            "payee": "Corner Fuel",
            "amount": "-38.10",
            "occurred_on": day(today, 3).isoformat(),
            "posted_on": day(today, 3).isoformat(),
            "splits": [{"category": "Vehicle", "amount": "38.10"}],
        },
        {
            "client_id": "p2p-kids",
            "payee": "After School Club",
            "amount": "-45.00",
            "occurred_on": day(today, 4).isoformat(),
            "posted_on": day(today, 4).isoformat(),
            "splits": [{"category": "Kids", "amount": "45.00"}],
        },
    ]
    # Rent is larger than the opening statement on purpose: the household is
    # waiting on the next paycheck. Record a matching paycheck credit first so
    # available stays positive and tight.
    paycheck_day = day(today, 1)
    _batch(
        client,
        headers,
        checking_id,
        "demo-p2p-cleared-v1",
        "cleared",
        [
            {
                "client_id": "p2p-pay",
                "payee": "Paycheck",
                "amount": "1680.00",
                "occurred_on": paycheck_day.isoformat(),
                "posted_on": paycheck_day.isoformat(),
                "splits": [{"category": "Income", "amount": "1680.00"}],
            },
            *cleared,
        ],
    )
    _batch(
        client,
        headers,
        checking_id,
        "demo-p2p-processing-v1",
        "planned",
        [
            {
                "client_id": "p2p-rx",
                "payee": "Corner Pharmacy",
                "amount": "-18.22",
                "occurred_on": today.isoformat(),
                "splits": [{"category": "Health", "amount": "18.22"}],
            }
        ],
    )

    assignments = {
        "Housing": "1450.00",
        "Groceries": "280.00",
        "Vehicle": "90.00",
        "Kids": "120.00",
        "Utilities": "160.00",
        "Health": "40.00",
        "Debt": "210.00",
    }
    for category, assigned in assignments.items():
        _put_envelope(client, headers, checking_id, month, category, assigned)

    _ensure_debt(
        client,
        headers,
        {
            "name": "Family Card",
            "type": "credit_card",
            "current_balance": "1860.00",
            "apr": "24.99",
            "minimum_payment": "55.00",
            "due_day": 12,
            "funding_account_id": checking_id,
            "notes": "Demo family card",
        },
    )
    _ensure_debt(
        client,
        headers,
        {
            "name": "Clinic bill",
            "type": "medical",
            "current_balance": "740.00",
            "apr": "0.00",
            "minimum_payment": "40.00",
            "due_day": 20,
            "funding_account_id": checking_id,
        },
    )

    _ensure_scheduled(
        client,
        headers,
        checking_id,
        {
            "account_id": checking_id,
            "payee": "Rent",
            "amount": "-1450.00",
            "cadence": "monthly",
            "next_date": _first_of_next_month(today).isoformat(),
            "category": "Housing",
        },
    )
    _ensure_scheduled(
        client,
        headers,
        checking_id,
        {
            "account_id": checking_id,
            "payee": "Paycheck",
            "amount": "1680.00",
            "cadence": "monthly",
            "next_date": _next_on_or_after(today, 15).isoformat(),
            "category": "Income",
        },
    )
    _ensure_scheduled(
        client,
        headers,
        checking_id,
        {
            "account_id": checking_id,
            "payee": "City Power",
            "amount": "-92.00",
            "cadence": "monthly",
            "next_date": _next_on_or_after(today, 8).isoformat(),
            "category": "Utilities",
        },
    )
    _ensure_scheduled(
        client,
        headers,
        checking_id,
        {
            "account_id": checking_id,
            "payee": "School lunch",
            "amount": "-60.00",
            "cadence": "monthly",
            "next_date": _next_on_or_after(today, 6).isoformat(),
            "category": "Kids",
        },
    )

    if _demo_balanced_rta_requested(balanced_rta):
        _sweep_ready_to_assign(client, headers, checking_id, month)

    return {
        "created": not already,
        "checking_id": checking_id,
        "savings_id": savings_id,
        "cash_id": None,
        "headers": headers,
        "username": username,
        "profile": P2P_PROFILE,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Seed the NMR-V2 demo household via the HTTP API.")
    parser.add_argument(
        "--base-url",
        default=os.environ.get("NMR_API_BASE_URL", "http://127.0.0.1:8010"),
        help="Running API (compose maps this to :8010)",
    )
    parser.add_argument(
        "--balanced-rta",
        action="store_true",
        help="Sweep leftover Ready to assign into Savings so Home / Budget open at $0",
    )
    parser.add_argument(
        "--demo-profile",
        "--profile",
        dest="profile",
        default=os.environ.get("NMR_DEMO_PROFILE", DEFAULT_PROFILE),
        help="Demo preset: default or paycheck-to-paycheck",
    )
    args = parser.parse_args(argv)
    root = Path(__file__).resolve().parents[2]
    load_dotenv(root / ".env")
    with httpx.Client(base_url=args.base_url, timeout=60.0) as client:
        result = seed_demo_household(
            client, balanced_rta=args.balanced_rta, profile=args.profile
        )
    state = "created" if result["created"] else "already present"
    checking_name = P2P_CHECKING if result.get("profile") == P2P_PROFILE else DEMO_CHECKING
    print(
        f"Demo household {state}: {checking_name} #{result['checking_id']} "
        f"(login {result['username']} / $DEFAULT_ADMIN_PASSWORD)"
    )
    print(f"Viewer login: {DEMO_VIEWER_USERNAME} / {demo_viewer_password()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
