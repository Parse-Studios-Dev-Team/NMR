#!/usr/bin/env python3
"""NMR forecast smoke (lab). Read-only checks of the forecast invariants.

Live (daily launchd job, com.parse.lab.forecast-smoke):

    python3 scripts/forecast_smoke.py                    # lab backend on 8010

Gate (demo data on the throwaway backend, see scripts/gate.sh):

    python3 forecast_smoke.py --base-url http://backend:8000 --agent-secret-env NMR_AGENT_SECRET

Read-only contract: the only POST is /api/agent/auth, which mints a token and
changes no data. Every other call is a GET. It never calls apply, ledger,
scheduled or statement writes.

Stdout is PASS/FAIL lines only. No account numbers, names, ids or amounts:
accounts show as stable aliases (A + 6 hex of a hash). Details for a failure
(dates, cent differences, payees) go to the JSON report only, and a lab
report masks payees as aliases too (P + 6 hex); only gate reports, which hold
demo data, keep payee names.

Invariants (docs/testing/forecast-invariants.md has the long form):

  planned_income_counted   a planned inflow dated after today and not posted
                           by today moves the forecast on its date, typed-in
                           or imported.
  available_formula        available(today) = statement ending
                           + cleared rows whose post date (posted_on, or
                           occurred_on when posted_on is empty) is after
                           period_end through today
                           + unposted rows that count today
                           (outflows on or before today; a credit with processing
                           true at any age, or a fresh imported Processing
                           credit). A debit already posted counts even when
                           occurred_on is later. points[today] = available +
                           today's rows only the forecast counts (a credit that
                           is not processing, rows posting later).
  daily_points_match_rows  each future day's change in the daily points equals
                           the planned rows dated that day.
  walk_running_balance     in the date-sorted upcoming/Processing walk, each
                           day closes at the previous close plus that day's
                           planned rows, starting from points[today].
  first_negative_earliest  summary.first_negative is the earliest negative
                           across the date-sorted walk and the daily points,
                           and agrees with the first negative daily point.
  scheduled_not_dropped    every active scheduled payment due in the window
                           shows in the forecast, matched by payee and due
                           date (+/- 3 days), never by amount.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

ZERO = Decimal("0.00")
DEFAULT_BASE = "http://127.0.0.1:8010"
DEFAULT_KNOWN_PAYEES = ["Acme Loan"]
SCHEDULE_TOLERANCE_DAYS = 3
STALE_PROCESSING_DAYS = int(os.environ.get("STALE_PROCESSING_DAYS") or 7)


# ---------------------------------------------------------------- HTTP (GET only)

class Api:
    def __init__(self, base_url: str, token: str, timeout: float = 30.0) -> None:
        self.base = base_url.rstrip("/")
        self.token = token
        self.timeout = timeout

    def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        query = ""
        if params:
            query = "?" + urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
        req = urllib.request.Request(
            self.base + path + query,
            headers={"Authorization": f"Bearer {self.token}", "Accept": "application/json"},
            method="GET",
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            return json.loads(resp.read().decode())


def agent_token(base_url: str, secret: str, timeout: float = 30.0) -> str:
    """POST /api/agent/auth: token mint only, no data write."""
    body = json.dumps({"agent_secret": secret}).encode()
    req = urllib.request.Request(
        base_url.rstrip("/") + "/api/agent/auth",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode())["access_token"]


def keychain_agent_secret() -> str:
    out = subprocess.run(
        ["security", "find-generic-password", "-s", "nmr-agent-secret", "-a", "nmr", "-w"],
        capture_output=True,
        text=True,
        check=False,
    )
    if out.returncode != 0 or not out.stdout.strip():
        raise RuntimeError("keychain item nmr-agent-secret/nmr not readable")
    return out.stdout.strip()


# ---------------------------------------------------------------- row rules

def d(value: Any) -> date:
    return date.fromisoformat(str(value)[:10])


def money(value: Any) -> Decimal:
    return Decimal(str(value or "0"))


def is_processing(row: dict[str, Any]) -> bool:
    if row.get("status") != "planned" or row.get("posted_on"):
        return False
    if row.get("processing") is True:
        return True
    key = str(row.get("import_key") or "")
    return row.get("source") == "import" and bool(key) and not key.startswith("v1-")


def unposted(row: dict[str, Any]) -> bool:
    return row.get("status") == "planned" and not row.get("posted_on")


def counts_today(row: dict[str, Any], today: date) -> bool:
    """Documented rule for rows on or before today (balance.py docstring).

    Outflows count. A credit with processing true counts at any age. An
    imported Processing credit with the flag off counts only inside the stale
    window. A planned credit that is not processing stays out.
    """
    if not unposted(row) or d(row["occurred_on"]) > today:
        return False
    amount = money(row["amount"])
    if amount < 0:
        return True
    if amount <= 0 or not is_processing(row):
        return False
    if row.get("processing") is True:
        return True
    return d(row["occurred_on"]) >= today - timedelta(days=STALE_PROCESSING_DAYS)


def posted_by(row: dict[str, Any], today: date) -> bool:
    return bool(row.get("posted_on")) and d(row["posted_on"]) <= today


def counts_future(row: dict[str, Any], today: date) -> bool:
    """Rows after today: every planned row not posted by today counts, any
    source, either sign, planned income included (balance.forecast_counts)."""
    return row.get("status") == "planned" and not posted_by(row, today) and d(row["occurred_on"]) > today


def counts_today_forecast_only(row: dict[str, Any], today: date) -> bool:
    """Rows dated today that the forecast adds but available(today) leaves
    out: a credit that is not processing, or a row whose posted_on is later."""
    if row.get("status") != "planned" or d(row["occurred_on"]) != today or posted_by(row, today):
        return False
    if row.get("posted_on"):
        return True
    return money(row["amount"]) > 0 and not counts_today(row, today)


def alias(account_id: Any) -> str:
    return "A" + hashlib.sha256(f"nmr-smoke:{account_id}".encode()).hexdigest()[:6]


def norm_payee(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(value or "").lower()).strip()


def payee_matches(template: dict[str, Any], row_payee: Any) -> bool:
    row = norm_payee(row_payee)
    for name in (template.get("payee"), template.get("bank_payee_alias")):
        want = norm_payee(name)
        if not want or not row:
            continue
        if want in row or row in want:
            return True
        first = want.split()[0]
        if len(first) >= 4 and first in row.split():
            return True
    return False


# ---------------------------------------------------------------- data

def cleared_on(row: dict[str, Any]) -> date:
    """Bank date of a cleared row: posted_on, otherwise occurred_on."""
    posted = row.get("posted_on")
    return d(posted) if posted else d(row["occurred_on"])


def ledger_rows(
    api: Api,
    account_id: int,
    start: date,
    end: date,
    status: str,
    date_on: str | None = None,
) -> tuple[list[dict], bool]:
    """All rows in [start, end]; splits windows while the 100-row cap bites.

    ``date_on="effective"`` asks the ledger to filter on
    COALESCE(posted_on, occurred_on). The default list still filters on
    occurred_on, which drops a row posted inside the window and dated later.
    """
    if start > end:
        return [], True
    params: dict[str, Any] = {
        "account_id": account_id,
        "date_from": start.isoformat(),
        "date_to": end.isoformat(),
        "status": status,
        "limit": 100,
    }
    if date_on:
        params["date_on"] = date_on
    data = api.get("/api/ledger", params)
    if not data.get("capped"):
        return list(data.get("entries") or []), True
    if start == end:
        return list(data.get("entries") or []), False
    mid = start + (end - start) // 2
    left, ok_left = ledger_rows(api, account_id, start, mid, status, date_on)
    right, ok_right = ledger_rows(api, account_id, mid + timedelta(days=1), end, status, date_on)
    return left + right, ok_left and ok_right


# ---------------------------------------------------------------- checks

class Result:
    def __init__(self) -> None:
        self.checks: dict[str, dict[str, Any]] = {}

    def record(self, name: str, acct: str, ok: bool, detail: dict[str, Any] | None = None, why: str = "") -> None:
        entry = self.checks.setdefault(name, {"accounts": 0, "failures": []})
        entry["accounts"] += 1
        if not ok:
            entry["failures"].append({"account": acct, "why": why, **(detail or {})})

    def note(self, name: str) -> None:
        self.checks.setdefault(name, {"accounts": 0, "failures": []})

    @property
    def ok(self) -> bool:
        return all(not c["failures"] for c in self.checks.values())


def check_account(api: Api, account: dict[str, Any], res: Result, known_payees: list[str],
                  require_known: bool) -> None:
    aid = int(account["id"])
    acct = alias(aid)
    proj = api.get("/api/projection", {"account_id": aid})
    today = d(proj["from"])
    end = d(proj["to"])
    bal = api.get(f"/api/accounts/{aid}/balance", {"as_of": today.isoformat()})
    points = {p["date"]: money(p["projected"]) for p in proj.get("points") or []}
    available = money(bal["available"])

    planned, planned_ok = ledger_rows(api, aid, date(2000, 1, 1), end, "planned")
    period_end = d(bal["period_end"]) if bal.get("period_end") else None
    cleared_from = period_end + timedelta(days=1) if period_end else date(2000, 1, 1)
    # A statement walks cleared rows on the post date, same as available().
    # With no statement, available() still sums occurred_on.
    cleared_date_on = "effective" if period_end else None
    cleared, cleared_ok = ledger_rows(api, aid, cleared_from, today, "cleared", cleared_date_on)
    complete = planned_ok and cleared_ok

    # available_formula
    def in_cleared_window(row: dict[str, Any]) -> bool:
        when = cleared_on(row) if period_end else d(row["occurred_on"])
        return cleared_from <= when <= today

    expected = (
        money(bal["ending_balance"])
        + sum((money(r["amount"]) for r in cleared if in_cleared_window(r)), ZERO)
        + sum((money(r["amount"]) for r in planned if counts_today(r, today)), ZERO)
    )
    today_extra = sum((money(r["amount"]) for r in planned if counts_today_forecast_only(r, today)), ZERO)
    today_point = points.get(today.isoformat())
    problems = []
    if not complete:
        problems.append("ledger window still capped at one day")
    if expected != available:
        problems.append("available != formula")
    if today_point is not None and today_point != available + today_extra:
        problems.append("points[today] != available + today's forecast-only rows")
    res.record("available_formula", acct, not problems,
               {"diff": str(available - expected),
                "points_today_diff": str((today_point if today_point is not None else available + today_extra)
                                         - available - today_extra)},
               "; ".join(problems))

    # daily_points_match_rows and planned_income_counted
    future = [r for r in planned if counts_future(r, today) and d(r["occurred_on"]) <= end]
    by_day: dict[str, Decimal] = {}
    for r in future:
        by_day[d(r["occurred_on"]).isoformat()] = by_day.get(d(r["occurred_on"]).isoformat(), ZERO) + money(r["amount"])
    bad_days = []
    cursor = today + timedelta(days=1)
    while cursor <= end:
        key, prev = cursor.isoformat(), (cursor - timedelta(days=1)).isoformat()
        if key in points and prev in points:
            delta = points[key] - points[prev]
            if delta != by_day.get(key, ZERO):
                bad_days.append({"date": key, "diff": str(delta - by_day.get(key, ZERO))})
        cursor += timedelta(days=1)
    res.record("daily_points_match_rows", acct, not bad_days, {"days": bad_days[:10]},
               f"{len(bad_days)} day(s) off")

    walk = sorted(
        (list(proj.get("upcoming") or []) + [r for r in proj.get("processing") or [] if d(r["date"]) > today]),
        key=lambda r: r["date"],
    )
    income = [r for r in future if money(r["amount"]) > 0]
    missed = []
    for r in income:
        key = d(r["occurred_on"]).isoformat()
        shown = any(w["date"] == key and money(w["amount"]) == money(r["amount"]) for w in walk)
        day_ok = not any(b["date"] == key for b in bad_days)
        if not (shown and day_ok):
            missed.append({"date": key, "payee": r.get("payee"), "manual": not is_processing(r),
                           "listed": shown, "moves_points": day_ok})
    res.record("planned_income_counted", acct, not missed, {"rows": missed[:10], "inflows": len(income)},
               f"{len(missed)} of {len(income)} planned inflow(s) not counted")

    # walk_running_balance: each day's closing balance in the walk is the
    # previous close plus that day's planned rows. Same-day order is the
    # backend's, so only the close is pinned, not every intermediate row.
    steps = []
    close = today_point if today_point is not None else available + today_extra
    walk_days = sorted({w["date"] for w in walk})
    for key in walk_days:
        if d(key) > today:
            close = close + by_day.get(key, ZERO)
        afters = [money(w["projected"]) for w in walk if w["date"] == key]
        if close not in afters:
            steps.append({"date": key, "diff": str(afters[-1] - close)})
            close = afters[-1]
    res.record("walk_running_balance", acct, not steps, {"steps": steps[:10]}, f"{len(steps)} day(s) off")

    # first_negative_earliest
    negatives = sorted(
        [w["date"] for w in walk if d(w["date"]) >= today and money(w["projected"]) < 0]
        + [k for k, v in points.items() if d(k) >= today and v < 0]
    )
    if available < 0:
        negatives.insert(0, today.isoformat())
    earliest = negatives[0] if negatives else None
    first_point = next((k for k in sorted(points) if d(k) >= today and points[k] < 0), None)
    summary_fn = (proj.get("summary") or {}).get("first_negative")
    summary_date = summary_fn.get("date") if summary_fn else None
    issues = []
    if summary_date != earliest:
        issues.append("summary.first_negative is not the earliest negative")
    if first_point and (not summary_date or summary_date > first_point):
        issues.append("summary disagrees with the first negative daily point")
    if summary_date and not first_point and not any(w["date"] == summary_date for w in walk) and summary_date != today.isoformat():
        issues.append("summary negative date not in walk or points")
    res.record("first_negative_earliest", acct, not issues,
               {"summary": summary_date, "earliest": earliest, "first_daily": first_point}, "; ".join(issues))

    # scheduled_not_dropped
    templates = api.get("/api/scheduled", {"account_id": aid}).get("scheduled") or []
    shown_rows = list(proj.get("upcoming") or []) + list(proj.get("processing") or []) + list(proj.get("overdue") or [])
    dropped = []
    seen_known: set[str] = set()
    for t in templates:
        if not t.get("active") or t.get("archived_at"):
            continue
        due = {o["occurred_on"] for o in t.get("occurrences") or [] if today < d(o["occurred_on"]) <= end}
        if t.get("next_date") and today < d(t["next_date"]) <= end:
            due.add(t["next_date"])
        for k in known_payees:
            if norm_payee(k) in norm_payee(t.get("payee")) or norm_payee(k) in norm_payee(t.get("bank_payee_alias")):
                seen_known.add(k)
        for when in sorted(due):
            hit = any(
                payee_matches(t, row.get("payee"))
                and abs((d(row["date"]) - d(when)).days) <= SCHEDULE_TOLERANCE_DAYS
                for row in shown_rows
            )
            if not hit:
                dropped.append({"payee": t.get("payee"), "due": when, "cadence": t.get("cadence")})
    res.record("scheduled_not_dropped", acct, not dropped, {"dropped": dropped[:10]},
               f"{len(dropped)} scheduled payment(s) missing")
    if require_known:
        missing = [k for k in known_payees if k not in seen_known]
        res.record("known_schedule_present", acct, not missing, {"missing": missing},
                   f"{len(missing)} known scheduled payee(s) without an active template")


def run(api: Api, known_payees: list[str], account_filter: list[str] | None = None,
        require_known_on: list[str] | None = None) -> Result:
    res = Result()
    accounts = api.get("/api/accounts").get("accounts") or []
    for acct in accounts:
        if acct.get("archived_at") or acct.get("archived"):
            continue
        if account_filter and acct.get("name") not in account_filter:
            continue
        check_account(api, acct, res, known_payees,
                      require_known=bool(require_known_on and acct.get("name") in require_known_on))
    return res


def print_lines(res: Result, out=sys.stdout) -> None:
    for name, c in res.checks.items():
        if c["failures"]:
            accts = ",".join(sorted({f["account"] for f in c["failures"]}))
            whys = "; ".join(sorted({f["why"] for f in c["failures"] if f.get("why")}))
            print(f"FAIL {name} accounts={accts} {whys}".rstrip(), file=out)
        else:
            print(f"PASS {name} ({c['accounts']} account(s))", file=out)
    print(f"{'PASS' if res.ok else 'FAIL'} forecast_smoke", file=out)


def masked(value: Any) -> Any:
    """Payee names become stable aliases (P + 6 hex) in lab reports."""
    if isinstance(value, dict):
        return {k: ("P" + hashlib.sha256(f"nmr-smoke-payee:{norm_payee(v)}".encode()).hexdigest()[:6]
                    if k == "payee" and v else masked(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [masked(v) for v in value]
    return value


def write_report(res: Result, out_dir: Path, meta: dict[str, Any]) -> Path:
    """Live lab reports mask payees; gate reports (demo data) keep them."""
    out_dir.mkdir(parents=True, exist_ok=True)
    now = datetime.now().astimezone()
    checks = res.checks if meta.get("target") == "gate" else masked(res.checks)
    report = {"ok": res.ok, "ran_at": now.isoformat(timespec="seconds"), **meta, "checks": checks}
    text = json.dumps(report, indent=2, sort_keys=True)
    hist = out_dir / "history"
    hist.mkdir(exist_ok=True)
    dated = hist / f"forecast-{now:%Y-%m-%d-%H%M%S}.json"
    dated.write_text(text + "\n")
    (out_dir / "forecast-latest.json").write_text(text + "\n")
    return dated


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--base-url", default=os.environ.get("NMR_SMOKE_BASE_URL", DEFAULT_BASE))
    ap.add_argument("--agent-secret-env", help="read the agent secret from this env var instead of the Keychain")
    ap.add_argument("--known-payee", action="append", help="scheduled payee that must not drop (default Acme Loan)")
    ap.add_argument("--out-dir", default=str(Path.home() / "parse-dev" / "smoke"))
    ap.add_argument("--no-report", action="store_true")
    args = ap.parse_args(argv)
    known = args.known_payee or DEFAULT_KNOWN_PAYEES
    meta = {"target": "gate" if args.agent_secret_env else "lab", "base_url": args.base_url}
    try:
        if args.agent_secret_env:
            secret = os.environ.get(args.agent_secret_env) or ""
        else:
            secret = keychain_agent_secret()
        token = agent_token(args.base_url, secret)
        del secret
        res = run(Api(args.base_url, token), known)
    except (urllib.error.URLError, RuntimeError, KeyError, ValueError) as exc:
        reason = type(exc).__name__
        if isinstance(exc, urllib.error.HTTPError):
            reason = f"HTTP {exc.code}"
        print(f"FAIL forecast_smoke could not run ({reason})")
        res = Result()
        res.checks["smoke_ran"] = {"accounts": 0, "failures": [{"account": "-", "why": reason}]}
        if not args.no_report:
            write_report(res, Path(args.out_dir), meta)
        return 2
    print_lines(res)
    if not args.no_report:
        write_report(res, Path(args.out_dir), meta)
    return 0 if res.ok else 1


if __name__ == "__main__":
    sys.exit(main())
