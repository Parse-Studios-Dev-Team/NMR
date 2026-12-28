"""NMR-462: month summary cash matches the Budget page and writes nothing."""

from __future__ import annotations

import base64
import json
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from client import NmrHttpClient
from test_activity_read import _fingerprint, _hides_business, _louis, _seed
from test_budget_month_lifecycle import _freeze_business_today
from test_envelopes import _admin_headers, _seed_account
from tools import read_month_summary

_CASH_KEYS = ("ready_to_assign", "from_last_month", "to_next_month")
_TODAY = date(2026, 9, 25)


def _counts(db: Engine) -> dict[str, int]:
    with db.connect() as conn:
        return {
            table: int(conn.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar_one())
            for table in ("budget_months", "budget_envelopes", "ledger_entries")
        }


def _agent_token(headers: dict[str, str]) -> bool:
    token = headers["Authorization"].removeprefix("Bearer ")
    parts = token.split(".")
    if len(parts) != 3:
        return False
    padded = parts[1] + ("=" * (-len(parts[1]) % 4))
    try:
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
    except (ValueError, json.JSONDecodeError):
        return False
    return bool(isinstance(payload, dict) and payload.get("agt"))


def _month_summary(
    client: TestClient, headers: dict[str, str], account_id: int, month: str
) -> dict:
    prefix = "/api/mcp" if _agent_token(headers) else "/api"
    response = client.get(
        f"{prefix}/accounts/{account_id}/month-summary",
        headers=headers,
        params={"month": month},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _budget(client: TestClient, headers: dict[str, str], account_id: int, month: str) -> dict:
    response = client.get(
        "/api/envelopes",
        headers=headers,
        params={"account_id": account_id, "month": month},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _assert_cash_matches(summary: dict, budget: dict) -> None:
    for key in _CASH_KEYS:
        assert Decimal(str(summary[key])) == Decimal(str(budget[key]))


def test_month_summary_cash_matches_budget_page_and_writes_nothing(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Louis's read matches the Budget page and does not open or edit a month.

    The legacy September row has envelopes and no imprints. GET /api/envelopes
    would backfill those imprints and unflag history_imported. This read must
    not, and the three cash figures must still match that page.
    """
    _freeze_business_today(monkeypatch, _TODAY)
    _seed(db)
    headers = _louis(client)
    token = headers["Authorization"].removeprefix("Bearer ")
    mcp = NmrHttpClient(http=client, token=token)
    before = _fingerprint(db)
    before_counts = _counts(db)

    checking = _month_summary(client, headers, 12, "2026-09")
    savings = _month_summary(client, headers, 11, "2026-09")
    tool = read_month_summary(mcp, {"account_id": 12, "month": "2026-09"})
    hidden = client.get(
        "/api/mcp/accounts/13/month-summary",
        headers=headers,
        params={"month": "2026-09"},
    )
    hidden_tool = read_month_summary(mcp, {"account_id": 13, "month": "2026-09"})

    assert hidden.status_code == 403, hidden.text
    assert hidden_tool == {"status": 403, "code": "ACCESS_DENIED", "detail": "Access denied"}
    _hides_business(checking)
    _hides_business(savings)
    _hides_business(tool)
    assert _fingerprint(db) == before
    assert _counts(db) == before_counts
    with db.connect() as conn:
        month = conn.execute(
            text(
                """
                SELECT opened_at, history_imported
                FROM budget_months
                WHERE account_id = 12 AND month = '2026-09-01'
                """
            )
        ).one()
        imprints = conn.execute(text("SELECT COUNT(*) FROM budget_envelope_imprints")).scalar_one()
    assert month.opened_at is None
    assert month.history_imported is True
    assert int(imprints) == 0

    checking_budget = _budget(client, headers, 12, "2026-09")
    savings_budget = _budget(client, headers, 11, "2026-09")
    _assert_cash_matches(checking, checking_budget)
    _assert_cash_matches(tool, checking_budget)
    _assert_cash_matches(savings, savings_budget)
    assert Decimal(str(checking["ready_to_assign"])) == Decimal("1930.00")
    assert Decimal(str(checking["from_last_month"])) == Decimal("0.00")
    assert Decimal(str(checking["to_next_month"])) == Decimal("1850.00")
    assert Decimal(str(checking["to_next_month"])) != Decimal(str(checking["ready_to_assign"]))
    assert Decimal(str(savings["ready_to_assign"])) == Decimal("100.00")
    assert Decimal(str(savings["from_last_month"])) == Decimal("0.00")
    assert Decimal(str(savings["to_next_month"])) == Decimal("100.00")

    again = _month_summary(client, headers, 12, "2026-09")
    _assert_cash_matches(again, checking_budget)


def test_consecutive_months_to_next_month_equals_next_from_last_month(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _freeze_business_today(monkeypatch, _TODAY)
    _seed(db)
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, posted_on, payee, status, source
                ) VALUES (
                    12, 500.00, '2026-08-15', '2026-08-15', 'August paycheck', 'cleared', 'manual'
                )
                """
            )
        )
    headers = _louis(client)
    before = _fingerprint(db)
    before_counts = _counts(db)

    august = _month_summary(client, headers, 12, "2026-08")
    september = _month_summary(client, headers, 12, "2026-09")
    october = _month_summary(client, headers, 12, "2026-10")

    assert _fingerprint(db) == before
    assert _counts(db) == before_counts
    assert Decimal(str(august["to_next_month"])) != Decimal("0")
    assert Decimal(str(august["to_next_month"])) == Decimal(str(september["from_last_month"]))
    assert Decimal(str(september["to_next_month"])) == Decimal(str(october["from_last_month"]))
    assert Decimal(str(september["to_next_month"])) != Decimal(str(august["to_next_month"]))

    for month, summary in (("2026-08", august), ("2026-09", september), ("2026-10", october)):
        _assert_cash_matches(summary, _budget(client, headers, 12, month))


def test_locked_imported_live_month_ready_to_assign_matches_budget_without_writing(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Unflagging the live imported month is a Budget page write.

    Ready to assign still includes that month's frozen release.
    """
    _freeze_business_today(monkeypatch, _TODAY)
    account_id = _seed_account(db)
    opened_at = datetime(2026, 9, 1, tzinfo=timezone.utc)
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO budget_months (
                    account_id, month, opened_at, locked_at, history_imported, released_to_leftover
                ) VALUES (
                    :account_id, '2026-09-01', :opened_at, :opened_at, true, 80.00
                )
                """
            ),
            {"account_id": account_id, "opened_at": opened_at},
        )
    headers = _admin_headers(client)
    before = _fingerprint(db)
    summary = _month_summary(client, headers, account_id, "2026-09")
    assert _fingerprint(db) == before
    assert _counts(db)["budget_months"] == 1
    budget = _budget(client, headers, account_id, "2026-09")
    _assert_cash_matches(summary, budget)
    assert Decimal(str(summary["ready_to_assign"])) == Decimal("80.00")
    assert Decimal(str(summary["from_last_month"])) == Decimal("0.00")
    assert Decimal(str(summary["to_next_month"])) == Decimal("0.00")
