"""Seed the long-lived privacy vault (scope "louis") from NMR through the backend API.

Reads payees (ledger + scheduled), vendors (category-rule match text, debt names),
account names and the agent user's name, and teaches them to the vault so the gate
tokenizes them everywhere from the first call. Nothing is sent to any model and no
value is printed: the output is token counts by kind.

Run with the same environment as the gated launcher (bin/seed-louis-vault).
"""

from __future__ import annotations

import calendar
import json
import os
import sys
from datetime import date, timedelta
from typing import Any

import privacy_gate
from server import _agent_client


def _months(back: int, today: date) -> list[tuple[date, date]]:
    out = []
    y, m = today.year, today.month
    for _ in range(back):
        out.append((date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])))
        y, m = (y, m - 1) if m > 1 else (y - 1, 12)
    return out


def _windows(start: date, end: date, days: int) -> list[tuple[date, date]]:
    out, cur = [], start
    while cur <= end:
        nxt = min(cur + timedelta(days=days - 1), end)
        out.append((cur, nxt))
        cur = nxt + timedelta(days=1)
    return out


def ledger_pages(client: Any, account_id: int, months_back: int, today: date) -> list[dict[str, Any]]:
    """All ledger rows for an account, month by month (the API caps a call at 100 rows;
    a capped month is re-read week by week, then day by day)."""
    pages = []
    for start, end in _months(months_back, today):
        stack = [(start, end, 31)]
        while stack:
            a, b, span = stack.pop()
            body = client.list_transactions({"account_id": account_id, "date_from": a.isoformat(),
                                             "date_to": b.isoformat(), "limit": 100})
            pages.append(body)
            if body.get("capped") and span > 1:
                step = 7 if span > 7 else 1
                stack.extend((x, y, step) for x, y in _windows(a, b, step))
    return pages


def collect(client: Any, months_back: int = 36, today: date | None = None) -> list[tuple[str, Any]]:
    today = today or date.today()
    payloads: list[tuple[str, Any]] = []
    accounts = client.list_accounts()
    payloads.append(("accounts", {"accounts": accounts}))
    for account in accounts:
        for page in ledger_pages(client, int(account["id"]), months_back, today):
            payloads.append(("ledger", page))
    payloads.append(("scheduled", client.list_scheduled(None)))
    payloads.append(("category_rules", client.list_category_rules(None)))
    payloads.append(("categories", client.list_categories()))
    response = client._http.get("/api/debts", headers=client._headers)
    if response.status_code == 200:
        payloads.append(("debts", response.json()))
    payloads.append(("me", {"user": client.me()}))
    return payloads


def main() -> int:
    if not privacy_gate.enabled():
        print("privacy gate is off for this owner session; nothing seeded", file=sys.stderr)
        return 2
    months = int(os.environ.get("NMR_SEED_MONTHS", "36"))
    client = _agent_client()
    previous = privacy_gate.bind_client(client)
    try:
        counts = privacy_gate.seed(collect(client, months_back=months))
        seeded = privacy_gate.vault_scope()
    finally:
        privacy_gate.bind_client(previous)
    print(json.dumps({"scope": seeded, "vault_tokens_by_kind": counts}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
