"""Demo household seed is idempotent and covers Home / Ledger / Budget / Debts / export."""

from calendar import monthrange
from datetime import date, timedelta
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine

from app.demo_seed import (
    DEMO_CHECKING,
    DEMO_SAVINGS,
    DEMO_VIEWER_USERNAME,
    demo_viewer_password,
    main as demo_seed_main,
    seed_demo_household,
)
from app.domain.balance import business_today


def test_demo_seed_builds_rich_household_and_is_idempotent(client: TestClient, db: Engine) -> None:
    first = seed_demo_household(client)
    second = seed_demo_household(client)

    assert first["checking_id"] == second["checking_id"]
    assert first["savings_id"] == second["savings_id"]
    assert first["created"] is True
    assert second["created"] is False

    headers = first["headers"]
    today = business_today()
    month = today.strftime("%Y-%m")

    accounts = client.get("/api/accounts", headers=headers).json()["accounts"]
    names = {row["name"] for row in accounts}
    assert {DEMO_CHECKING, DEMO_SAVINGS, "Wallet"} <= names

    snapshot = client.get(
        f"/api/accounts/{first['checking_id']}/balance",
        headers=headers,
    )
    assert snapshot.status_code == 200, snapshot.text
    available = float(snapshot.json()["available"])
    assert available > 0

    ledger = client.get(
        "/api/ledger",
        headers=headers,
        params={
            "account_id": first["checking_id"],
            "date_from": today.replace(day=1).isoformat(),
            "date_to": today.isoformat(),
            "limit": 100,
        },
    )
    assert ledger.status_code == 200, ledger.text
    entries = ledger.json()["entries"]
    payees = {row["payee"] for row in entries}
    assert "Corner Market" in payees
    assert "Parcel Shop" in payees
    statuses = {row["status"] for row in entries}
    assert "cleared" in statuses
    assert "planned" in statuses
    assert any(row.get("linked_entry_id") for row in entries)

    projection = client.get(
        "/api/projection",
        headers=headers,
        params={"account_id": first["checking_id"], "to": (today + timedelta(days=21)).isoformat()},
    )
    assert projection.status_code == 200, projection.text
    body = projection.json()
    assert body["processing"], "Home Processing needs import-batch planned rows"
    assert body["upcoming"]
    upcoming_payees = {row["payee"] for row in body["upcoming"]}
    assert "Gym" not in upcoming_payees

    month_ledger = client.get(
        "/api/ledger",
        headers=headers,
        params={
            "account_id": first["checking_id"],
            "date_from": today.replace(day=1).isoformat(),
            "date_to": (today + timedelta(days=40)).isoformat(),
            "limit": 100,
        },
    )
    assert month_ledger.status_code == 200, month_ledger.text
    month_entries = month_ledger.json()["entries"]
    assert not any(row["payee"] == "Gym" and row["status"] == "planned" for row in month_entries)
    for payee in ("Student loan", "Car loan", "Harbor Card"):
        rows = [row for row in month_entries if row["payee"] == payee]
        for row in rows:
            categories = {split["category"] for split in row.get("splits") or []}
            suggestion = (row.get("suggestion") or {}).get("category")
            assert "Housing" not in categories, payee
            assert suggestion != "Housing", payee

    budget = client.get(
        "/api/envelopes",
        headers=headers,
        params={"account_id": first["checking_id"], "month": month},
    )
    assert budget.status_code == 200, budget.text
    assert float(budget.json()["ready_to_assign"]) > 0
    envelopes = {row["category"]: row for row in budget.json()["envelopes"]}
    assert float(envelopes["Groceries"]["remaining"]) < 0
    assert 0 < float(envelopes["Entertainment"]["remaining"]) <= float(envelopes["Entertainment"]["assigned"]) * 0.1
    transfer = envelopes.get("Transfer")
    if transfer is not None:
        activity = transfer["activity"]
        assert any(item["payee"] == "Transfer to Reserve Savings" for item in activity)
        planned_sweep = sum(
            abs(float(item["amount"]))
            for item in activity
            if item["payee"] == "Savings sweep" and item["status"] == "planned"
        )
        assert float(transfer["spent"]) == 200 + planned_sweep

    scheduled = client.get(
        "/api/scheduled",
        headers=headers,
        params={"account_id": first["checking_id"]},
    )
    assert scheduled.status_code == 200, scheduled.text
    templates = scheduled.json()["scheduled"]
    payees = {row["payee"] for row in templates}
    assert {"Rent", "Stream Box", "Paycheck"} <= payees
    paycheck = next(row for row in templates if row["payee"] == "Paycheck")
    assert paycheck["cadence"] == "monthly"
    assert paycheck["next_date"].endswith("-15") or paycheck["day_of_month"] == 15
    rent = next(row for row in templates if row["payee"] == "Rent")
    netflix = next(row for row in templates if row["payee"] == "Stream Box")
    gym = next(row for row in templates if row["payee"] == "Gym")
    next_first = date(today.year + (today.month == 12), 1 if today.month == 12 else today.month + 1, 1)
    following = date(
        next_first.year + (next_first.month == 12),
        1 if next_first.month == 12 else next_first.month + 1,
        1,
    )
    rent_dates = {row["occurred_on"] for row in rent["occurrences"]}
    netflix_dates = {row["occurred_on"] for row in netflix["occurrences"]}
    # The scheduled list is the near horizon (the next 1st can be 31 days out).
    # The following due date is on the cash-flow chart, not that short list.
    assert next_first.isoformat() in rent_dates
    assert next_first.isoformat() in netflix_dates
    assert gym["active"] is False
    assert gym["occurrences"] == []
    year = client.get(
        "/api/projection",
        headers=headers,
        params={
            "account_id": first["checking_id"],
            "from": today.isoformat(),
            "to": (today + timedelta(days=365)).isoformat(),
        },
    )
    assert year.status_code == 200, year.text
    chart_dates: dict[str, set[str]] = {}
    for row in year.json()["upcoming"]:
        chart_dates.setdefault(row["payee"], set()).add(row["date"])
    assert next_first.isoformat() in chart_dates.get("Rent", set())
    assert following.isoformat() in chart_dates.get("Rent", set())
    assert "Gym" not in chart_dates

    debts = client.get("/api/debts?view=active", headers=headers)
    assert debts.status_code == 200, debts.text
    debt_names = {row["name"] for row in debts.json()["debts"]}
    assert {"Harbor Card", "Car loan"} <= debt_names

    runway = client.get(
        "/api/runway",
        headers=headers,
        params={"account_id": first["checking_id"], "horizon_days": 90},
    )
    assert runway.status_code == 200, runway.text
    runway_body = runway.json()
    assert any(row["label"] == "SHORT" for row in runway_body["periods"])
    assert runway_body["first_below_floor"] is not None
    assert any(row["category"] == "Groceries" for row in runway_body["variable_spend"])
    alert_ids = {row["id"] for row in runway_body["alerts"]}
    assert "shortfall_month" in alert_ids
    days_left = monthrange(today.year, today.month)[1] - today.day
    if days_left > 0:
        assert "essentials_underfunded" in alert_ids
    if today.day < 15 and days_left > 0:
        assert "envelopes_spent" in alert_ids
        # Cash carried in is the statement balance, so Ready to assign stays
        # above one rent. The held-for-rent card only applies at or under rent.
        assert "rta_held_for_rent" not in alert_ids

    exported = client.post(
        "/api/export",
        headers=headers,
        json={"account_ids": [first["checking_id"]], "format": "json"},
    )
    assert exported.status_code == 200, exported.text
    document = exported.json()
    assert document["checksum"]
    assert document["signature"]

    viewer = client.post(
        "/api/auth/login",
        json={"username": DEMO_VIEWER_USERNAME, "password": demo_viewer_password()},
    )
    assert viewer.status_code == 200, viewer.text
    viewer_headers = {"Authorization": f"Bearer {viewer.json()['access_token']}"}
    viewer_debts = client.get("/api/debts?view=active", headers=viewer_headers)
    assert viewer_debts.status_code == 200, viewer_debts.text
    assert {row["name"] for row in viewer_debts.json()["debts"]} == debt_names


def test_demo_seed_heals_paycheck_every_two_weeks_to_monthly(
    client: TestClient, db: Engine
) -> None:
    first = seed_demo_household(client)
    headers = first["headers"]
    scheduled = client.get(
        "/api/scheduled",
        headers=headers,
        params={"account_id": first["checking_id"]},
    )
    paycheck = next(row for row in scheduled.json()["scheduled"] if row["payee"] == "Paycheck")
    patched = client.patch(
        f"/api/scheduled/{paycheck['id']}",
        headers=headers,
        json={"cadence": "every_2_weeks", "next_date": paycheck["next_date"]},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["cadence"] == "every_2_weeks"
    seed_demo_household(client)
    healed = client.get(
        "/api/scheduled",
        headers=headers,
        params={"account_id": first["checking_id"]},
    )
    again = next(row for row in healed.json()["scheduled"] if row["payee"] == "Paycheck")
    assert again["cadence"] == "monthly"


def test_demo_invite_grants_and_later_patch_show_household_books(client: TestClient, db: Engine) -> None:
    seeded = seed_demo_household(client)
    headers = seeded["headers"]
    household = client.get("/api/accounts", headers=headers).json()["accounts"]
    account_ids = [row["id"] for row in household]
    household_names = {row["name"] for row in household}

    invited = client.post(
        "/api/admin/users",
        headers=headers,
        json={
            "username": "tenantb",
            "email": "tenantb@example.com",
            "password": "TenantPassword123!",
            "role": "editor",
            "account_ids": account_ids,
        },
    )
    assert invited.status_code == 200, invited.text
    assert invited.json()["account_ids"] == account_ids

    tenant = client.post(
        "/api/auth/login",
        json={"username": "tenantb", "password": "TenantPassword123!"},
    )
    assert tenant.status_code == 200, tenant.text
    tenant_headers = {"Authorization": f"Bearer {tenant.json()['access_token']}"}
    tenant_accounts = client.get("/api/accounts", headers=tenant_headers).json()["accounts"]
    assert {row["name"] for row in tenant_accounts} == household_names
    tenant_debts = client.get("/api/debts", headers=tenant_headers)
    assert tenant_debts.status_code == 200, tenant_debts.text
    assert tenant_debts.json()["debts"], "granted editor should see seeded debts"

    lola = client.post(
        "/api/auth/login",
        json={"username": DEMO_VIEWER_USERNAME, "password": demo_viewer_password()},
    )
    assert lola.status_code == 200, lola.text
    lola_headers = {"Authorization": f"Bearer {lola.json()['access_token']}"}
    lola_names = {row["name"] for row in client.get("/api/accounts", headers=lola_headers).json()["accounts"]}
    assert lola_names == household_names

    omitted = client.post(
        "/api/admin/users",
        headers=headers,
        json={
            "username": "late",
            "email": "late@example.com",
            "password": "TenantPassword123!",
            "role": "editor",
        },
    )
    assert omitted.status_code == 200, omitted.text
    assert omitted.json()["account_ids"] == []
    late_id = omitted.json()["id"]
    late_login = client.post(
        "/api/auth/login",
        json={"username": "late", "password": "TenantPassword123!"},
    )
    late_headers = {"Authorization": f"Bearer {late_login.json()['access_token']}"}
    assert client.get("/api/accounts", headers=late_headers).json()["accounts"] == []

    granted = client.patch(
        f"/api/admin/users/{late_id}",
        headers=headers,
        json={"account_ids": account_ids},
    )
    assert granted.status_code == 200, granted.text
    assert granted.json()["account_ids"] == account_ids
    late_accounts = client.get("/api/accounts", headers=late_headers).json()["accounts"]
    assert {row["name"] for row in late_accounts} == household_names
    late_debts = client.get("/api/debts", headers=late_headers)
    assert late_debts.status_code == 200, late_debts.text
    assert late_debts.json()["debts"]

    me = client.get("/api/auth/me", headers=headers).json()
    deactivate = client.patch(
        f"/api/admin/users/{me['id']}",
        headers=headers,
        json={"is_active": False},
    )
    assert deactivate.status_code == 409
    assert deactivate.json()["detail"] == "Cannot demote or deactivate the last super_admin"
    still = client.get(f"/api/admin/users/{me['id']}", headers=headers)
    assert still.json()["is_active"] is True
    assert still.json()["role"] == "super_admin"


def test_demo_seed_balanced_rta_sweeps_remaining_into_savings(client: TestClient, db: Engine) -> None:
    first = seed_demo_household(client, balanced_rta=True)
    second = seed_demo_household(client, balanced_rta=True)
    month = business_today().strftime("%Y-%m")

    budget = client.get(
        "/api/envelopes",
        headers=first["headers"],
        params={"account_id": first["checking_id"], "month": month},
    )
    assert budget.status_code == 200, budget.text
    assert budget.json()["ready_to_assign"] == "0.00"
    envelopes = {row["category"]: row for row in budget.json()["envelopes"]}
    assert float(envelopes["Savings"]["assigned"]) > 0
    assert float(envelopes["Groceries"]["remaining"]) < 0

    again = client.get(
        "/api/envelopes",
        headers=second["headers"],
        params={"account_id": second["checking_id"], "month": month},
    )
    assert again.status_code == 200, again.text
    assert again.json()["ready_to_assign"] == "0.00"


def test_demo_seed_paycheck_to_paycheck_preset_is_tight_family_and_idempotent(
    client: TestClient, db: Engine
) -> None:
    first = seed_demo_household(client, profile="paycheck-to-paycheck")
    second = seed_demo_household(client, profile="paycheck-to-paycheck")

    assert first["created"] is True
    assert second["created"] is False
    assert first["checking_id"] == second["checking_id"]
    assert first["profile"] == "paycheck-to-paycheck"

    headers = first["headers"]
    accounts = client.get("/api/accounts", headers=headers).json()["accounts"]
    names = {row["name"] for row in accounts}
    assert "Household Checking" in names
    assert "Personal Checking" not in names

    snapshot = client.get(
        f"/api/accounts/{first['checking_id']}/balance",
        headers=headers,
    )
    assert snapshot.status_code == 200, snapshot.text
    available = float(snapshot.json()["available"])
    assert 0 < available < 900

    debts = client.get("/api/debts?view=active", headers=headers)
    assert debts.status_code == 200, debts.text
    debt_names = {row["name"] for row in debts.json()["debts"]}
    assert len(debt_names) >= 2

    scheduled = client.get(
        "/api/scheduled",
        headers=headers,
        params={"account_id": first["checking_id"]},
    )
    assert scheduled.status_code == 200, scheduled.text
    payees = {row["payee"] for row in scheduled.json()["scheduled"]}
    assert "Paycheck" in payees
    assert "Rent" in payees
    kids = client.get("/api/envelopes", headers=headers, params={
        "account_id": first["checking_id"],
        "month": business_today().strftime("%Y-%m"),
    })
    assert kids.status_code == 200, kids.text
    categories = {row["category"] for row in kids.json()["envelopes"]}
    assert "Kids" in categories or "Childcare" in categories


def test_demo_seed_default_profile_keeps_personal_checking(client: TestClient, db: Engine) -> None:
    seeded = seed_demo_household(client)
    accounts = client.get("/api/accounts", headers=seeded["headers"]).json()["accounts"]
    names = {row["name"] for row in accounts}
    assert DEMO_CHECKING in names
    assert seeded.get("profile", "default") == "default"


def test_viewer_password_is_not_stored_in_source(monkeypatch) -> None:
    monkeypatch.delenv("NMR_DEMO_VIEWER_PASSWORD", raising=False)
    password = demo_viewer_password()
    source = Path(__file__).resolve().parents[1].joinpath("app", "demo_seed.py").read_text(encoding="utf-8")
    assert "DEMO_VIEWER_PASSWORD =" not in source
    assert password not in source
    assert len(password) >= 16
    assert demo_viewer_password() == password


def test_demo_seed_cli_lists_paycheck_to_paycheck_profile() -> None:
    source = Path(__file__).resolve().parents[1].joinpath("app", "demo_seed.py").read_text(encoding="utf-8")
    assert "--demo-profile" in source or "--profile" in source
    assert "paycheck-to-paycheck" in source
    assert callable(demo_seed_main)
