#!/usr/bin/env python3
"""Gate end-to-end flow (runs inside the gate runner, never against the lab).

After app.demo_seed has loaded the demo household, this:
  1. walks the read paths a user hits: health, build, accounts, balances,
     transactions, month summary, categories, envelopes, snapshot, ledger,
     scheduled, projection, and an apply dry-run;
  2. adds the "Gate Forecast Checking" fixture through the public API
     (synthetic rows only):
       - statement at last month end
       - cleared purchase today
       - past-due typed-in outflow (today-3)
       - planned typed-in income (today+5)
       - Acme Loan-like scheduled monthly payment (today+10)
       - a large planned outflow that takes the forecast negative (today+12)
       - a later imported Processing hold (today+20), so an unsorted walk
         reports the wrong first-negative date
       - an imported row already posted but dated in the future (today+2)
  3. materializes the schedule (apply, gate data only);
  4. runs the forecast_smoke invariants over every account, plus pinned
     expectations for the fixture.
Prints PASS/FAIL lines. Exit 1 on any FAIL.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from datetime import date, timedelta
from decimal import Decimal

sys.path.insert(0, "/gate")
import forecast_smoke as smoke  # noqa: E402

BASE = os.environ.get("NMR_API_BASE_URL", "http://backend:8000").rstrip("/")
FIXTURE = "Gate Forecast Checking"
FAILS: list[str] = []
PASSED: set[str] = set()


def call(method: str, path: str, token: str | None = None, body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            raw = resp.read().decode()
            return resp.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode()[:300]


def check(name: str, ok: bool, why: str = "") -> bool:
    if ok:
        if name not in PASSED:
            print(f"PASS {name}")
        PASSED.add(name)
    else:
        print(f"FAIL {name} {why}".rstrip())
        FAILS.append(name)
    return ok


def need(name: str, method: str, path: str, token: str | None = None, body: dict | None = None, keys=()):
    status, data = call(method, path, token, body)
    ok = status in (200, 201) and all(isinstance(data, dict) and k in data for k in keys)
    check(name, ok, f"HTTP {status}" if status not in (200, 201) else f"missing {keys}")
    if not ok:
        raise SystemExit(1)
    return data


def login() -> str:
    data = need("auth_login", "POST", "/api/auth/login", body={
        "username": os.environ.get("DEFAULT_ADMIN_USERNAME", "admin"),
        "password": os.environ["DEFAULT_ADMIN_PASSWORD"],
    }, keys=("access_token",))
    return data["access_token"]


def read_paths(tok: str) -> None:
    need("health", "GET", "/health")
    need("ops_build", "GET", "/api/ops/build", tok)
    accounts = need("accounts_list", "GET", "/api/accounts", tok, keys=("accounts",))["accounts"]
    check("accounts_seeded", len(accounts) >= 3, f"{len(accounts)} accounts")
    need("accounts_balances", "GET", "/api/accounts/balances", tok)
    need("categories", "GET", "/api/categories", tok)
    need("snapshot", "GET", "/api/snapshot", tok)
    for a in accounts:
        aid = a["id"]
        month = need("projection_window", "GET", f"/api/projection?account_id={aid}", tok, keys=("from",))["from"][:7]
        need("envelopes", "GET", f"/api/envelopes?account_id={aid}&month={month}", tok)
        need("account_transactions", "GET", f"/api/accounts/{aid}/transactions", tok)
        need("account_month_summary", "GET", f"/api/accounts/{aid}/month-summary?month={month}", tok)
        need("account_balance", "GET", f"/api/accounts/{aid}/balance", tok, keys=("available", "projected"))
        need("ledger_list", "GET", f"/api/ledger?account_id={aid}&limit=100", tok, keys=("entries",))
        need("scheduled_list", "GET", f"/api/scheduled?account_id={aid}", tok, keys=("scheduled",))
        need("projection", "GET", f"/api/projection?account_id={aid}", tok,
             keys=("points", "upcoming", "processing", "overdue", "summary"))
        need("projection_apply_dry_run", "POST", "/api/projection/apply", tok,
             body={"account_id": aid, "dry_run": True})


def fixture(tok: str) -> dict:
    accounts = need("accounts_list", "GET", "/api/accounts", tok, keys=("accounts",))["accounts"]
    existing = next((a for a in accounts if a["name"] == FIXTURE), None)
    if existing:
        aid = existing["id"]
    else:
        aid = need("fixture_account", "POST", "/api/accounts", tok, body={"name": FIXTURE, "type": "checking"},
                   keys=("id",))["id"]
    today = smoke.d(need("fixture_today", "GET", f"/api/projection?account_id={aid}", tok, keys=("from",))["from"])
    last_month_end = today.replace(day=1) - timedelta(days=1)
    iso = lambda n: (today + timedelta(days=n)).isoformat()  # noqa: E731
    need("fixture_statement", "POST", "/api/statements", tok, body={
        "account_id": aid, "period_end": last_month_end.isoformat(), "ending_balance": "1000.00",
        "import_key": "gate-statement-1"})
    need("fixture_import_cleared", "POST", "/api/ledger/batch", tok, body={
        "account_id": aid, "import_key": "gate-import-cleared-1", "default_status": "cleared", "entries": [
            {"client_id": "grocer", "payee": "Gate Grocer", "amount": "-50.00", "occurred_on": iso(0),
             "posted_on": iso(0), "splits": [{"category": "Groceries", "amount": "50.00"}]},
            {"client_id": "future-posted", "payee": "Gate Future Posted Fee", "amount": "-15.00",
             "occurred_on": iso(2), "posted_on": iso(0), "splits": [{"category": "Household", "amount": "15.00"}]},
        ]})
    need("fixture_import_processing", "POST", "/api/ledger/batch", tok, body={
        "account_id": aid, "import_key": "gate-import-processing-1", "default_status": "planned", "entries": [
            {"client_id": "hold", "payee": "Gate Card Hold", "amount": "-40.00", "occurred_on": iso(20),
             "splits": [{"category": "Household", "amount": "40.00"}]},
        ]})
    for payee, amount, n, cat in (
        ("Gate Electric (past due)", "-120.00", -3, "Utilities"),
        ("Gate Client Payment (planned income)", "900.00", 5, "Income"),
        ("Gate Rent (big outflow)", "-2500.00", 12, "Housing"),
    ):
        need(f"fixture_manual_{cat.lower()}", "POST", "/api/ledger", tok, body={
            "account_id": aid, "amount": amount, "occurred_on": iso(n), "payee": payee, "status": "planned",
            "splits": [{"category": cat, "amount": amount.lstrip("-")}]})
    need("fixture_scheduled_resurgent", "POST", "/api/scheduled", tok, body={
        "account_id": aid, "payee": "Acme Loan", "amount": "-75.00", "cadence": "monthly",
        "next_date": iso(10), "category": "Debt"})
    preview = need(
        "fixture_apply_preview",
        "POST",
        "/api/projection/apply",
        tok,
        body={"account_id": aid, "dry_run": True},
    )
    need(
        "fixture_apply",
        "POST",
        "/api/projection/apply",
        tok,
        body={"account_id": aid, "dry_run": False, "preview_token": preview["preview_token"]},
    )
    return {"id": aid, "today": today}


def pinned(tok: str, fx: dict) -> None:
    aid, today = fx["id"], fx["today"]
    iso = lambda n: (today + timedelta(days=n)).isoformat()  # noqa: E731
    proj = need("fixture_projection", "GET", f"/api/projection?account_id={aid}", tok, keys=("points",))
    pts = {p["date"]: Decimal(p["projected"]) for p in proj["points"]}
    up = proj["upcoming"] + proj["processing"]
    check("fixture_planned_income_moves_forecast", pts[iso(5)] - pts[iso(4)] == Decimal("900.00"),
          "day+5 change is not the planned income")
    check("fixture_resurgent_listed", any("acme loan" in r["payee"].lower() and r["date"] == iso(10) for r in up),
          "Acme Loan not in upcoming on its date")
    check("fixture_past_due_listed", any("Gate Electric" in r["payee"] for r in proj["overdue"]),
          "past-due row not in overdue")
    fn = (proj["summary"] or {}).get("first_negative") or {}
    check("fixture_first_negative_is_day12", fn.get("date") == iso(12), f"got {fn.get('date')}")


def main() -> int:
    tok = login()
    read_paths(tok)
    fx = fixture(tok)
    pinned(tok, fx)
    status, data = call("POST", "/api/agent/auth", body={"agent_secret": os.environ["NMR_AGENT_SECRET"]})
    check("agent_auth", status == 200, f"HTTP {status}")
    res = smoke.run(smoke.Api(BASE, data["access_token"]), ["Acme Loan"], require_known_on=[FIXTURE])
    smoke.print_lines(res)
    if not res.ok:
        FAILS.append("forecast_smoke")
        for name, c in res.checks.items():
            for f in c["failures"]:
                print(f"  detail {name}: {json.dumps(f, sort_keys=True)}")
    print(f"{'PASS' if not FAILS else 'FAIL'} gate_flow ({len(FAILS)} failure(s))")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
