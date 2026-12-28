"""NMR-514: posted imports must leave Processing, and stale Processing must not inflate available.

Figures are synthetic. They mirror the reported amounts only.
"""

import importlib.util
import os
import subprocess
import sys
from datetime import timedelta
from decimal import Decimal
from importlib.machinery import SourceFileLoader
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.domain.balance import business_today, projected

RECONCILE_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "reconcile-processing.py"


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _seed_account(engine: Engine, ending: str = "1000.00") -> int:
    period_end = business_today() - timedelta(days=40)
    with engine.begin() as conn:
        account_id = conn.execute(
            text(
                """
                INSERT INTO accounts (name, type, active)
                VALUES ('Demo Checking', 'checking', true)
                RETURNING id
                """
            )
        ).scalar_one()
        admin_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        conn.execute(
            text("INSERT INTO user_accounts (user_id, account_id) VALUES (:user_id, :account_id)"),
            {"user_id": admin_id, "account_id": account_id},
        )
        conn.execute(
            text(
                """
                INSERT INTO statements (account_id, period_end, ending_balance)
                VALUES (:account_id, :period_end, :ending_balance)
                """
            ),
            {"account_id": account_id, "period_end": period_end, "ending_balance": ending},
        )
    return int(account_id)


def _insert_manual(engine: Engine, account_id: int, amount: str, occurred_on, payee: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source
                )
                VALUES (
                    :account_id, :amount, :occurred_on, :payee, 'planned', 'manual'
                )
                """
            ),
            {
                "account_id": account_id,
                "amount": amount,
                "occurred_on": occurred_on,
                "payee": payee,
            },
        )


def _insert_processing(
    engine: Engine,
    account_id: int,
    amount: str,
    occurred_on,
    client_id: str,
    *,
    entry_id: int | None = None,
) -> int:
    with engine.begin() as conn:
        row_id = conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    id, account_id, amount, occurred_on, payee, status, source, import_key, client_id
                )
                VALUES (
                    COALESCE(:entry_id, nextval('ledger_entries_id_seq')),
                    :account_id, :amount, :occurred_on, 'DEMO DEPOSIT',
                    'planned', 'import', 'demo-checking-sync', :client_id
                )
                RETURNING id
                """
            ),
            {
                "entry_id": entry_id,
                "account_id": account_id,
                "amount": amount,
                "occurred_on": occurred_on,
                "client_id": client_id,
            },
        ).scalar_one()
        conn.execute(
            text(
                """
                SELECT setval(
                    'ledger_entries_id_seq',
                    GREATEST((SELECT MAX(id) FROM ledger_entries), 1)
                )
                """
            )
        )
    return int(row_id)


def _available(client: TestClient, headers: dict[str, str], account_id: int) -> Decimal:
    response = client.get(
        f"/api/accounts/{account_id}/balance",
        headers=headers,
        params={"as_of": business_today().isoformat()},
    )
    assert response.status_code == 200, response.text
    return Decimal(str(response.json()["available"]))


def _projected(client: TestClient, headers: dict[str, str], account_id: int) -> Decimal:
    response = client.get(
        f"/api/accounts/{account_id}/balance",
        headers=headers,
        params={"as_of": business_today().isoformat()},
    )
    assert response.status_code == 200, response.text
    return Decimal(str(response.json()["projected"]))


def _entries(client: TestClient, headers: dict[str, str], account_id: int) -> list[dict]:
    response = client.get("/api/ledger", headers=headers, params={"account_id": account_id, "limit": 100})
    assert response.status_code == 200, response.text
    return list(response.json()["entries"])


def _promote_count(engine: Engine, entry_id: int) -> int:
    with engine.connect() as conn:
        return int(
            conn.execute(
                text(
                    """
                    SELECT COUNT(*) FROM audit_log
                    WHERE entity_id = :entry_id AND action = 'promote_processing'
                    """
                ),
                {"entry_id": entry_id},
            ).scalar_one()
        )


def test_repeat_import_promotes_processing_row(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    today = business_today().isoformat()
    pending = {
        "account_id": account_id,
        "import_key": "demo-checking-sync",
        "default_status": "planned",
        "entries": [
            {
                "client_id": "demo-deposit-800",
                "payee": "DEMO DEPOSIT",
                "amount": "800.00",
                "occurred_on": today,
            }
        ],
    }
    first = client.post("/api/ledger/batch", headers=headers, json=pending)
    assert first.status_code == 200, first.text
    entry_id = first.json()["created"][0]["id"]
    assert _available(client, headers, account_id) == Decimal("1800.00")

    replay = client.post("/api/ledger/batch", headers=headers, json=pending)
    assert replay.status_code == 200, replay.text
    assert replay.json()["created"] == []
    assert _promote_count(db, entry_id) == 0
    still = _entries(client, headers, account_id)
    assert len(still) == 1
    assert still[0]["status"] == "planned"
    assert still[0]["posted_on"] is None

    posted = {
        "account_id": account_id,
        "import_key": "demo-checking-sync",
        "default_status": "cleared",
        "entries": [
            {
                "client_id": "demo-deposit-800",
                "payee": "DEMO DEPOSIT",
                "amount": "750.00",
                "occurred_on": today,
                "posted_on": today,
            }
        ],
    }
    second = client.post("/api/ledger/batch", headers=headers, json=posted)
    assert second.status_code == 200, second.text
    assert second.json()["created"] == []
    assert [row["id"] for row in second.json()["updated"]] == [entry_id]

    rows = _entries(client, headers, account_id)
    assert len(rows) == 1
    assert rows[0]["id"] == entry_id
    assert rows[0]["status"] == "cleared"
    assert rows[0]["posted_on"] == today
    assert Decimal(rows[0]["amount"]) == Decimal("750.00")
    assert rows[0]["stale"] is False
    assert _available(client, headers, account_id) == Decimal("1750.00")
    assert _promote_count(db, entry_id) == 1

    third = client.post("/api/ledger/batch", headers=headers, json=posted)
    assert third.status_code == 200, third.text
    assert third.json()["created"] == []
    assert third.json()["updated"] == []
    assert len(_entries(client, headers, account_id)) == 1
    assert _promote_count(db, entry_id) == 1


def test_repeat_import_with_cleared_status_sets_posted_on(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    today = business_today().isoformat()
    first = client.post(
        "/api/ledger/batch",
        headers=headers,
        json={
            "account_id": account_id,
            "import_key": "demo-checking-sync",
            "default_status": "planned",
            "entries": [
                {
                    "client_id": "demo-cleared-status",
                    "payee": "DEMO CARD",
                    "amount": "-18.00",
                    "occurred_on": today,
                }
            ],
        },
    )
    assert first.status_code == 200, first.text
    entry_id = first.json()["created"][0]["id"]

    second = client.post(
        "/api/ledger/batch",
        headers=headers,
        json={
            "account_id": account_id,
            "import_key": "demo-checking-sync",
            "default_status": "cleared",
            "entries": [
                {
                    "client_id": "demo-cleared-status",
                    "payee": "DEMO CARD",
                    "amount": "-18.00",
                    "occurred_on": today,
                }
            ],
        },
    )
    assert second.status_code == 200, second.text
    assert second.json()["created"] == []
    rows = _entries(client, headers, account_id)
    assert len(rows) == 1
    assert rows[0]["id"] == entry_id
    assert rows[0]["status"] == "cleared"
    assert rows[0]["posted_on"] == today
    assert _promote_count(db, entry_id) == 1


def test_pending_transaction_id_clears_processing_row(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    today = business_today().isoformat()
    pending = client.post(
        "/api/ledger/batch",
        headers=headers,
        json={
            "account_id": account_id,
            "import_key": "demo-checking-pending",
            "default_status": "planned",
            "entries": [
                {
                    "client_id": "pending-demo-200",
                    "payee": "DEMO PAYROLL",
                    "amount": "200.00",
                    "occurred_on": today,
                }
            ],
        },
    )
    assert pending.status_code == 200, pending.text
    entry_id = pending.json()["created"][0]["id"]
    assert _available(client, headers, account_id) == Decimal("1200.00")

    posted = {
        "account_id": account_id,
        "import_key": "demo-checking-posted",
        "default_status": "cleared",
        "entries": [
            {
                "client_id": "posted-demo-200",
                "payee": "DEMO PAYROLL",
                "amount": "200.00",
                "occurred_on": today,
                "posted_on": today,
                "pending_transaction_id": "pending-demo-200",
            }
        ],
    }
    linked = client.post("/api/ledger/batch", headers=headers, json=posted)
    assert linked.status_code == 200, linked.text
    assert linked.json()["created"] == []
    assert [row["id"] for row in linked.json()["updated"]] == [entry_id]

    rows = _entries(client, headers, account_id)
    assert len(rows) == 1
    assert rows[0]["id"] == entry_id
    assert rows[0]["status"] == "cleared"
    assert rows[0]["posted_on"] == today
    assert Decimal(rows[0]["amount"]) == Decimal("200.00")
    assert _available(client, headers, account_id) == Decimal("1200.00")
    assert _promote_count(db, entry_id) == 1

    again = client.post("/api/ledger/batch", headers=headers, json=posted)
    assert again.status_code == 200, again.text
    assert again.json()["created"] == []
    assert len(_entries(client, headers, account_id)) == 1
    assert _promote_count(db, entry_id) == 1


def test_removed_pending_drops_out_of_available(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    today = business_today().isoformat()
    created = client.post(
        "/api/ledger/batch",
        headers=headers,
        json={
            "account_id": account_id,
            "import_key": "demo-checking-pending",
            "default_status": "planned",
            "entries": [
                {
                    "client_id": "pending-demo-drop",
                    "payee": "DEMO HOLD",
                    "amount": "200.00",
                    "occurred_on": today,
                }
            ],
        },
    )
    assert created.status_code == 200, created.text
    cleared = client.post(
        "/api/ledger/batch",
        headers=headers,
        json={
            "account_id": account_id,
            "import_key": "demo-checking-posted",
            "default_status": "cleared",
            "entries": [
                {
                    "client_id": "posted-demo-wawa",
                    "payee": "DEMO WAWA",
                    "amount": "-10.00",
                    "occurred_on": today,
                    "posted_on": today,
                }
            ],
        },
    )
    assert cleared.status_code == 200, cleared.text
    assert _available(client, headers, account_id) == Decimal("1190.00")

    removed = client.post(
        "/api/ledger/batch",
        headers=headers,
        json={
            "account_id": account_id,
            "import_key": "demo-checking-removed",
            "entries": [],
            "removed_pending_ids": ["pending-demo-drop", "posted-demo-wawa"],
        },
    )
    assert removed.status_code == 200, removed.text
    rows = _entries(client, headers, account_id)
    assert [row["payee"] for row in rows] == ["DEMO WAWA"]
    assert rows[0]["status"] == "cleared"
    assert _available(client, headers, account_id) == Decimal("990.00")


def test_stale_inflows_are_left_out_of_available_and_flagged(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    monkeypatch.delenv("STALE_PROCESSING_DAYS", raising=False)
    account_id = _seed_account(db, ending="500.00")
    headers = _admin_headers(client)
    today = business_today()
    _insert_processing(db, account_id, "50.00", today - timedelta(days=8), "stale-demo")
    _insert_processing(db, account_id, "20.00", today - timedelta(days=7), "boundary-demo")
    _insert_processing(db, account_id, "5.00", today, "fresh-demo")

    assert _available(client, headers, account_id) == Decimal("525.00")
    assert _projected(client, headers, account_id) == Decimal("525.00")

    by_amount = {Decimal(row["amount"]): row for row in _entries(client, headers, account_id)}
    assert by_amount[Decimal("50.00")]["stale"] is True
    assert by_amount[Decimal("50.00")]["status"] == "planned"
    assert by_amount[Decimal("20.00")]["stale"] is False
    assert by_amount[Decimal("5.00")]["stale"] is False

    projection = client.get("/api/projection", headers=headers, params={"account_id": account_id})
    assert projection.status_code == 200, projection.text
    processing = {Decimal(row["amount"]): row for row in projection.json()["processing"]}
    assert processing[Decimal("50.00")]["stale"] is True
    assert processing[Decimal("5.00")]["stale"] is False


def test_stale_charges_stay_in_available(client: TestClient, db: Engine, monkeypatch) -> None:
    """Stale outflows still reduce available. Leaving them out would inflate it."""
    monkeypatch.delenv("STALE_PROCESSING_DAYS", raising=False)
    account_id = _seed_account(db, ending="500.00")
    headers = _admin_headers(client)
    today = business_today()
    _insert_processing(db, account_id, "-50.00", today - timedelta(days=8), "stale-charge")
    _insert_processing(db, account_id, "-30.00", today - timedelta(days=12), "older-charge")
    _insert_processing(db, account_id, "80.00", today - timedelta(days=9), "stale-deposit")
    _insert_processing(db, account_id, "-5.00", today, "fresh-charge")

    assert _available(client, headers, account_id) == Decimal("415.00")
    assert _projected(client, headers, account_id) == Decimal("415.00")

    by_amount = {Decimal(row["amount"]): row for row in _entries(client, headers, account_id)}
    assert by_amount[Decimal("-50.00")]["stale"] is True
    assert by_amount[Decimal("-30.00")]["stale"] is True
    assert by_amount[Decimal("80.00")]["stale"] is True
    assert by_amount[Decimal("-5.00")]["stale"] is False

    projection = client.get("/api/projection", headers=headers, params={"account_id": account_id})
    assert projection.status_code == 200, projection.text
    processing = {Decimal(row["amount"]): row for row in projection.json()["processing"]}
    assert processing[Decimal("-50.00")]["stale"] is True
    assert processing[Decimal("80.00")]["stale"] is True


def test_unposted_charges_count_and_inflows_count_only_while_fresh_processing(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    """Every unposted outflow through today counts, imported or typed in.

    A due manual inflow counts in available. A stale imported inflow stays
    out until it posts. The forecast counts planned rows from tomorrow on.
    Past stale inflows stay out of both. Stale stays a flag.
    """
    monkeypatch.delenv("STALE_PROCESSING_DAYS", raising=False)
    account_id = _seed_account(db, ending="1000.00")
    headers = _admin_headers(client)
    today = business_today()
    tomorrow = today + timedelta(days=1)
    _insert_manual(db, account_id, "-40.00", today - timedelta(days=1), "Past charge")
    _insert_manual(db, account_id, "-25.00", today, "Today charge")
    _insert_manual(db, account_id, "500.00", today, "Manual deposit")
    _insert_manual(db, account_id, "80.00", tomorrow, "Tomorrow paycheck")
    _insert_manual(db, account_id, "-10.00", tomorrow, "Tomorrow bill")
    _insert_processing(db, account_id, "15.00", today, "fresh-deposit")
    _insert_processing(db, account_id, "60.00", today - timedelta(days=9), "stale-deposit")
    _insert_processing(db, account_id, "-8.00", today - timedelta(days=9), "stale-charge")
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source, import_key
                )
                VALUES (
                    :account_id, -3.00, :occurred_on, 'V1 charge', 'planned', 'import',
                    'v1-demo-charge'
                )
                """
            ),
            {"account_id": account_id, "occurred_on": today},
        )

    # 1000 - 40 - 25 - 8 - 3 + 15 + 500 due manual deposit. Tomorrow's 80
    # and the stale imported 60 stay out of available.
    assert _available(client, headers, account_id) == Decimal("1439.00")
    assert _projected(client, headers, account_id) == Decimal("1439.00")

    with db.connect() as conn:
        assert projected(conn, account_id, tomorrow, today=today) == Decimal("1509.00")

    by_amount = {Decimal(row["amount"]): row for row in _entries(client, headers, account_id)}
    assert by_amount[Decimal("-8.00")]["stale"] is True
    assert by_amount[Decimal("60.00")]["stale"] is True
    assert by_amount[Decimal("15.00")]["stale"] is False


def test_stale_processing_days_setting_changes_the_window(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    monkeypatch.setenv("STALE_PROCESSING_DAYS", "3")
    account_id = _seed_account(db, ending="500.00")
    headers = _admin_headers(client)
    today = business_today()
    _insert_processing(db, account_id, "40.00", today - timedelta(days=4), "older-than-setting")
    _insert_processing(db, account_id, "7.00", today - timedelta(days=3), "inside-setting")

    assert _available(client, headers, account_id) == Decimal("507.00")
    by_amount = {Decimal(row["amount"]): row for row in _entries(client, headers, account_id)}
    assert by_amount[Decimal("40.00")]["stale"] is True
    assert by_amount[Decimal("7.00")]["stale"] is False


def test_stuck_deposits_do_not_inflate_available(
    client: TestClient, db: Engine,
) -> None:
    """Two deposits stuck in Processing do not inflate available.

    The statement ending is 1000.00. Adding the stuck +800.00 and +200.00
    would inflate available to 2000.00. They are older than the default
    7-day window, so available stays 1000.00.
    """
    account_id = _seed_account(db, ending="1000.00")
    headers = _admin_headers(client)
    today = business_today()
    _insert_processing(db, account_id, "800.00", today - timedelta(days=20), "demo-deposit-800")
    _insert_processing(db, account_id, "200.00", today - timedelta(days=12), "demo-deposit-200")

    assert _available(client, headers, account_id) == Decimal("1000.00")
    assert _projected(client, headers, account_id) == Decimal("1000.00")
    assert Decimal("1000.00") + Decimal("800.00") + Decimal("200.00") == Decimal("2000.00")
    flagged = _entries(client, headers, account_id)
    assert len(flagged) == 2
    assert all(row["stale"] is True for row in flagged)
    assert {Decimal(row["amount"]) for row in flagged} == {Decimal("800.00"), Decimal("200.00")}


def test_reconcile_is_dry_run_until_apply_and_skips_protected_ids(
    client: TestClient, db: Engine
) -> None:
    from app.domain.processing_reconcile import PROTECTED_PROCESSING_IDS, reconcile_processing

    assert PROTECTED_PROCESSING_IDS == frozenset({15751, 4711, 4712, 4629, 15837, 15838})
    account_id = _seed_account(db, ending="1000.00")
    today = business_today()
    stale_id = _insert_processing(db, account_id, "800.00", today - timedelta(days=10), "demo-stale")
    fresh_id = _insert_processing(db, account_id, "-4.00", today - timedelta(days=1), "demo-fresh")
    protected_id = _insert_processing(
        db, account_id, "200.00", today - timedelta(days=15), "demo-protected", entry_id=15751
    )
    assert protected_id == 15751

    with db.begin() as conn:
        dry = reconcile_processing(conn, account_id, apply=False, today=today)
    assert dry["dry_run"] is True
    assert dry["applied"] == []
    by_id = {row["id"]: row for row in dry["rows"]}
    assert by_id[stale_id]["age_days"] == 10
    assert by_id[stale_id]["current_status"] == "processing"
    assert by_id[stale_id]["proposed_status"] == "stale"
    assert by_id[stale_id]["action"] == "flag_stale"
    assert by_id[fresh_id]["age_days"] == 1
    assert by_id[fresh_id]["proposed_status"] == "processing"
    assert by_id[fresh_id]["action"] == "none"
    assert by_id[protected_id]["protected"] is True
    assert by_id[protected_id]["action"] == "skip"
    assert by_id[protected_id]["proposed_status"] == "unchanged"
    assert protected_id in dry["skipped_protected"]
    assert _audit_actions(db, "flag_stale_processing") == []
    assert _ledger_status(db, stale_id) == ("planned", None)
    assert _ledger_status(db, protected_id) == ("planned", None)

    with db.begin() as conn:
        applied = reconcile_processing(conn, account_id, apply=True, today=today)
    assert applied["dry_run"] is False
    assert applied["applied"] == [stale_id]
    assert protected_id not in applied["applied"]
    assert protected_id in applied["skipped_protected"]
    assert _audit_actions(db, "flag_stale_processing") == [stale_id]
    assert _ledger_status(db, stale_id) == ("planned", None)
    assert _ledger_status(db, protected_id) == ("planned", None)
    assert _ledger_amount(db, stale_id) == Decimal("800.00")
    assert _ledger_amount(db, protected_id) == Decimal("200.00")


def _audit_actions(engine: Engine, action: str) -> list[int]:
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT entity_id FROM audit_log WHERE action = :action ORDER BY entity_id"),
            {"action": action},
        ).scalars().all()
    return [int(row) for row in rows]


def _ledger_status(engine: Engine, entry_id: int) -> tuple[str, str | None]:
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT status, posted_on FROM ledger_entries WHERE id = :id"),
            {"id": entry_id},
        ).one()
    posted = row[1].isoformat() if row[1] is not None else None
    return (str(row[0]), posted)


def test_reconcile_script_is_dry_run_and_refuses_apply_in_ci() -> None:
    loader = SourceFileLoader("reconcile_processing_script", str(RECONCILE_SCRIPT))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)

    dry = module.parse_args(["--account-id", "12"])
    assert dry.apply is False
    assert dry.account_id == 12
    confirmed = module.parse_args(["--account-id", "12", "--apply"])
    assert confirmed.apply is True

    env = os.environ.copy()
    env["CI"] = "true"
    completed = subprocess.run(
        [sys.executable, str(RECONCILE_SCRIPT), "--account-id", "12", "--apply"],
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )
    assert completed.returncode != 0
    assert "CI" in completed.stderr


def _ledger_amount(engine: Engine, entry_id: int) -> Decimal:
    with engine.connect() as conn:
        amount = conn.execute(
            text("SELECT amount FROM ledger_entries WHERE id = :id"),
            {"id": entry_id},
        ).scalar_one()
    return Decimal(str(amount))
