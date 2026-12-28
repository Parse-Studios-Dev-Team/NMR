"""Daily scheduled sweep: a due monthly bill never drops out of the forecast.

Lab forecast smoke, 2026-11-23 and 2026-11-24: ``scheduled_not_dropped``
failed on one account for a monthly bill on the 22nd. The 2026-11-22 planned
row existed; once that date passed, the template's next date became 12-22,
inside the 30-day window, but GET /api/projection is read-only and nothing had
materialized December because nobody opened that account in the app. These
tests rebuild that on synthetic rows and pin that the sweep closes the gap.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from importlib.machinery import SourceFileLoader
import importlib.util
from pathlib import Path
import time

from fastapi.testclient import TestClient
from tests.projection_apply import confirmed_apply
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.auth.password import hash_password
from app.domain import scheduled_sweep
from app.domain.balance import business_today
from app.domain.scheduled import materialize_account
from app.domain.scheduled_sweep import DailySweep, sweep_enabled, sweep_scheduled, sweep_targets
from app.main import app
from tests.test_envelopes import _admin_headers, _seed_account

CREATED = date(2026, 11, 10)
BILL_DAY = date(2026, 11, 22)
ROLLED = date(2026, 11, 23)
NEXT_BILL = "2026-12-22"
PAYEE = "Demo Card Payment"

SMOKE = Path(__file__).resolve().parents[2] / "scripts" / "forecast_smoke.py"


def _smoke():
    loader = SourceFileLoader("forecast_smoke_for_sweep", str(SMOKE))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


class ClientApi:
    """The smoke's GET-only Api, answered by the in-process app."""

    def __init__(self, client: TestClient, headers: dict[str, str]) -> None:
        self.client = client
        self.headers = headers

    def get(self, path, params=None):
        response = self.client.get(path, params=params, headers=self.headers)
        assert response.status_code == 200, (path, response.status_code)
        return response.json()


def _freeze_today(monkeypatch, day: date) -> None:
    for module in (
        "app.domain.balance",
        "app.domain.budget_math",
        "app.domain.scheduled",
        "app.domain.projection",
        "app.domain.scheduled_sweep",
    ):
        monkeypatch.setattr(f"{module}.business_today", lambda day=day: day)


def _planned_dates(engine: Engine, scheduled_id: int) -> list[str]:
    with engine.connect() as conn:
        return list(
            conn.execute(
                text(
                    "SELECT occurred_on::text FROM ledger_entries "
                    "WHERE scheduled_id = :id AND status = 'planned' ORDER BY occurred_on"
                ),
                {"id": scheduled_id},
            ).scalars()
        )


def _monthly_bill(client: TestClient, headers: dict[str, str], account_id: int) -> int:
    created = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": PAYEE,
            "amount": "-85.00",
            "cadence": "monthly",
            "next_date": BILL_DAY.isoformat(),
        },
    )
    assert created.status_code == 200, created.text
    return int(created.json()["id"])


def _scheduled_check(client: TestClient, headers: dict[str, str], account_id: int) -> dict:
    smoke = _smoke()
    res = smoke.Result()
    account = {"id": account_id, "name": "Checking"}
    smoke.check_account(ClientApi(client, headers), account, res, ["Acme Loan"], require_known=False)
    return res.checks["scheduled_not_dropped"]


def _setup_rolled_account(client: TestClient, db: Engine, monkeypatch) -> tuple[dict[str, str], int, int]:
    _freeze_today(monkeypatch, CREATED)
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    scheduled_id = _monthly_bill(client, headers, account_id)
    # Created on 11-10: the 31-day horizon reaches 12-11, so only 11-22 exists.
    assert _planned_dates(db, scheduled_id) == [BILL_DAY.isoformat()]
    _freeze_today(monkeypatch, ROLLED)
    return headers, account_id, scheduled_id


def test_rolled_monthly_bill_is_dropped_until_something_materializes(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    """The lab failure, reproduced. GET stays read-only, so the gap is real."""
    headers, account_id, scheduled_id = _setup_rolled_account(client, db, monkeypatch)

    listed = client.get("/api/scheduled", params={"account_id": account_id}, headers=headers).json()
    assert [t["next_date"] for t in listed["scheduled"]] == [NEXT_BILL]
    check = _scheduled_check(client, headers, account_id)
    assert check["failures"], "smoke should flag the unmaterialized 12-22 bill"
    assert check["failures"][0]["dropped"][0]["due"] == NEXT_BILL
    assert _planned_dates(db, scheduled_id) == [BILL_DAY.isoformat()]


def test_daily_sweep_materializes_the_next_monthly_bill(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    headers, account_id, scheduled_id = _setup_rolled_account(client, db, monkeypatch)

    assert sweep_scheduled(db, today=ROLLED) == {"accounts": 1, "failed": 0}

    assert _planned_dates(db, scheduled_id) == [BILL_DAY.isoformat(), NEXT_BILL]
    projection = client.get("/api/projection", params={"account_id": account_id}, headers=headers).json()
    assert any(row["date"] == NEXT_BILL and row["payee"] == PAYEE for row in projection["upcoming"])
    assert _scheduled_check(client, headers, account_id)["failures"] == []


def test_sweep_is_idempotent(client: TestClient, db: Engine, monkeypatch) -> None:
    _headers, _account_id, scheduled_id = _setup_rolled_account(client, db, monkeypatch)
    sweep_scheduled(db, today=ROLLED)
    sweep_scheduled(db, today=ROLLED)
    assert _planned_dates(db, scheduled_id) == [BILL_DAY.isoformat(), NEXT_BILL]


def test_sweep_skips_inactive_templates_and_accounts_without_an_owner(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _headers, account_id, scheduled_id = _setup_rolled_account(client, db, monkeypatch)
    with db.begin() as conn:
        orphan = conn.execute(
            text("INSERT INTO accounts (name, type, active) VALUES ('Orphan', 'checking', true) RETURNING id")
        ).scalar_one()
        conn.execute(
            text(
                "INSERT INTO scheduled (account_id, payee, amount, cadence, day_of_month, next_date, active) "
                "VALUES (:a, 'Orphan Bill', -10, 'monthly', 22, '2026-11-22', true)"
            ),
            {"a": orphan},
        )
    assert [account for account, _owner in sweep_targets(db)] == [account_id]

    with db.begin() as conn:
        conn.execute(text("UPDATE scheduled SET active = false WHERE id = :id"), {"id": scheduled_id})
    assert sweep_targets(db) == []
    assert sweep_scheduled(db, today=ROLLED) == {"accounts": 0, "failed": 0}
    with db.connect() as conn:
        orphan_rows = conn.execute(
            text("SELECT count(*) FROM ledger_entries WHERE account_id = :a"), {"a": orphan}
        ).scalar_one()
    assert orphan_rows == 0


def test_one_failing_account_does_not_stop_the_rest(db: Engine, monkeypatch) -> None:
    monkeypatch.setattr(scheduled_sweep, "sweep_targets", lambda _engine: [(1, 1), (2, 1)])
    seen: list[int] = []

    def fake_materialize(_db, account_id, **_kwargs):
        seen.append(account_id)
        if account_id == 1:
            raise RuntimeError("boom")

    monkeypatch.setattr(scheduled_sweep, "materialize_account", fake_materialize)
    assert sweep_scheduled(db, today=ROLLED) == {"accounts": 1, "failed": 1}
    assert seen == [1, 2]


def test_daily_sweep_runs_once_per_business_day() -> None:
    days = [ROLLED, ROLLED, date(2026, 11, 24)]
    ran: list[date] = []
    sweeper = DailySweep(lambda: None, poll=60, today=lambda: days[0], sweep=lambda _e, d: ran.append(d))
    assert sweeper.tick() is True
    assert sweeper.tick() is False
    days[0] = date(2026, 11, 24)
    assert sweeper.tick() is True
    assert ran == [ROLLED, date(2026, 11, 24)]


def test_failed_sweep_retries_on_the_next_poll() -> None:
    calls: list[date] = []

    def flaky(_engine, day):
        calls.append(day)
        if len(calls) == 1:
            raise RuntimeError("database not ready")

    sweeper = DailySweep(lambda: None, poll=60, today=lambda: ROLLED, sweep=flaky)
    assert sweeper.tick() is False
    assert sweeper.tick() is True
    assert sweeper.tick() is False
    assert calls == [ROLLED, ROLLED]


def test_sweep_switch(monkeypatch) -> None:
    monkeypatch.setenv("NMR_SCHEDULED_SWEEP", "off")
    assert sweep_enabled() is False
    monkeypatch.delenv("NMR_SCHEDULED_SWEEP")
    assert sweep_enabled() is True
    monkeypatch.setenv("NMR_SCHEDULED_SWEEP", "on")
    assert sweep_enabled() is True


OWNER_PASSWORD = "OwnerPassword123!"
SOURCE_NAME = "Shared Checking"
DEST_NAME = "Private Savings"
TRANSFER_PAYEE = "Monthly savings transfer"


def _insert_owner(engine: Engine, username: str) -> int:
    with engine.begin() as conn:
        return int(
            conn.execute(
                text(
                    """
                    INSERT INTO users (username, email, password_hash, role, is_active)
                    VALUES (:username, :email, :password_hash, 'owner', true)
                    RETURNING id
                    """
                ),
                {
                    "username": username,
                    "email": f"{username}@example.com",
                    "password_hash": hash_password(OWNER_PASSWORD),
                },
            ).scalar_one()
        )


def _login(client: TestClient, username: str) -> dict[str, str]:
    response = client.post(
        "/api/auth/login",
        json={"username": username, "password": OWNER_PASSWORD},
    )
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _insert_account(engine: Engine, name: str, account_type: str) -> int:
    with engine.begin() as conn:
        return int(
            conn.execute(
                text(
                    """
                    INSERT INTO accounts (name, type, active)
                    VALUES (:name, :account_type, true)
                    RETURNING id
                    """
                ),
                {"name": name, "account_type": account_type},
            ).scalar_one()
        )


def _grant(engine: Engine, user_id: int, account_id: int) -> None:
    with engine.begin() as conn:
        conn.execute(
            text("INSERT INTO user_accounts (user_id, account_id) VALUES (:user_id, :account_id)"),
            {"user_id": user_id, "account_id": account_id},
        )


def _setup_shared_transfer(
    client: TestClient, db: Engine, monkeypatch
) -> tuple[int, int, int, int, int, dict[str, str]]:
    """Owners A and B share X. Only B can see Y. Monthly X→Y transfer of 100 on the 22nd.

    A is the lower id, which is who the sweep used to impersonate.
    """
    _freeze_today(monkeypatch, CREATED)
    owner_a = _insert_owner(db, "owner-a")
    owner_b = _insert_owner(db, "owner-b")
    assert owner_a < owner_b
    source = _insert_account(db, SOURCE_NAME, "checking")
    dest = _insert_account(db, DEST_NAME, "savings")
    _grant(db, owner_a, source)
    _grant(db, owner_b, source)
    _grant(db, owner_b, dest)
    headers_b = _login(client, "owner-b")
    created = client.post(
        "/api/scheduled",
        headers=headers_b,
        json={
            "account_id": source,
            "payee": TRANSFER_PAYEE,
            "amount": "-100.00",
            "cadence": "monthly",
            "next_date": BILL_DAY.isoformat(),
            "transfer_account_id": dest,
        },
    )
    assert created.status_code == 200, created.text
    scheduled_id = int(created.json()["id"])
    assert _planned_dates(db, scheduled_id) == [BILL_DAY.isoformat()]
    _freeze_today(monkeypatch, ROLLED)
    return owner_a, owner_b, source, dest, scheduled_id, headers_b


def _december_legs(engine: Engine, scheduled_id: int) -> tuple[dict | None, dict | None]:
    with engine.connect() as conn:
        source = conn.execute(
            text(
                """
                SELECT id, account_id, amount, linked_entry_id
                FROM ledger_entries
                WHERE scheduled_id = :scheduled_id
                  AND occurred_on = :occurred_on
                  AND status = 'planned'
                """
            ),
            {"scheduled_id": scheduled_id, "occurred_on": NEXT_BILL},
        ).mappings().fetchone()
        if source is None or source["linked_entry_id"] is None:
            return (dict(source) if source is not None else None), None
        dest = conn.execute(
            text(
                """
                SELECT id, account_id, amount, linked_entry_id
                FROM ledger_entries
                WHERE id = :entry_id
                """
            ),
            {"entry_id": source["linked_entry_id"]},
        ).mappings().one()
    return dict(source), dict(dest)


def _assert_both_december_legs(engine: Engine, scheduled_id: int, source: int, dest: int) -> None:
    source_row, dest_row = _december_legs(engine, scheduled_id)
    assert source_row is not None
    assert dest_row is not None
    assert source_row["account_id"] == source
    assert dest_row["account_id"] == dest
    assert Decimal(source_row["amount"]) == Decimal("-100.00")
    assert Decimal(dest_row["amount"]) == Decimal("100.00")
    assert dest_row["linked_entry_id"] == source_row["id"]


def _assert_owner_cannot_see_destination(
    client: TestClient, headers: dict[str, str], db: Engine, owner_id: int, source: int, dest: int
) -> None:
    accounts = client.get("/api/accounts", headers=headers)
    assert accounts.status_code == 200, accounts.text
    assert [row["id"] for row in accounts.json()["accounts"]] == [source]
    assert DEST_NAME not in accounts.text

    denied_ledger = client.get("/api/ledger", headers=headers, params={"account_id": dest})
    assert denied_ledger.status_code == 403
    assert DEST_NAME not in denied_ledger.text

    denied_projection = client.get("/api/projection", headers=headers, params={"account_id": dest})
    assert denied_projection.status_code == 403
    assert DEST_NAME not in denied_projection.text

    listed = client.get("/api/ledger", headers=headers, params={"account_id": source})
    assert listed.status_code == 200, listed.text
    assert DEST_NAME not in listed.text
    assert listed.json()["entries"]
    for entry in listed.json()["entries"]:
        assert entry["account_id"] == source
        assert entry["linked_entry_id"] is None
        if entry["payee"] == TRANSFER_PAYEE:
            assert entry["linked"] == {"redacted": True}

    scheduled = client.get("/api/scheduled", headers=headers, params={"account_id": source})
    assert scheduled.status_code == 200, scheduled.text
    assert DEST_NAME not in scheduled.text
    assert [row["transfer_account_id"] for row in scheduled.json()["scheduled"]] == [None]

    with db.connect() as conn:
        granted = list(
            conn.execute(
                text("SELECT account_id FROM user_accounts WHERE user_id = :user_id ORDER BY account_id"),
                {"user_id": owner_id},
            ).scalars()
        )
    assert granted == [source]


def test_sweep_materializes_both_transfer_legs_when_lowest_owner_cannot_see_destination(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    """A (lower id) shares X with B. Only B can see Y. The sweep still writes both legs."""
    owner_a, _owner_b, source, dest, scheduled_id, headers_b = _setup_shared_transfer(
        client, db, monkeypatch
    )
    assert _december_legs(db, scheduled_id) == (None, None)

    assert sweep_scheduled(db, today=ROLLED)["failed"] == 0

    _assert_both_december_legs(db, scheduled_id, source, dest)
    headers_a = _login(client, "owner-a")
    _assert_owner_cannot_see_destination(client, headers_a, db, owner_a, source, dest)
    dest_list = client.get("/api/ledger", headers=headers_b, params={"account_id": dest})
    assert dest_list.status_code == 200, dest_list.text
    assert any(
        row["occurred_on"] == NEXT_BILL and Decimal(row["amount"]) == Decimal("100.00")
        for row in dest_list.json()["entries"]
    )
    sweep_scheduled(db, today=ROLLED)
    with db.connect() as conn:
        dest_rows = conn.execute(
            text(
                """
                SELECT count(*) FROM ledger_entries
                WHERE account_id = :account_id AND occurred_on = :occurred_on AND status = 'planned'
                """
            ),
            {"account_id": dest, "occurred_on": NEXT_BILL},
        ).scalar_one()
    assert dest_rows == 1


def test_owner_who_can_see_destination_apply_fills_the_missing_transfer_leg(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    """The source leg already exists. B applying the forecast still writes the +100 leg."""
    owner_a, _owner_b, source, dest, scheduled_id, headers_b = _setup_shared_transfer(
        client, db, monkeypatch
    )
    with db.begin() as conn:
        materialize_account(conn, source, today=ROLLED, user_id=owner_a)
    source_row, dest_row = _december_legs(db, scheduled_id)
    assert source_row is not None
    assert Decimal(source_row["amount"]) == Decimal("-100.00")
    assert dest_row is None

    applied = confirmed_apply(client, headers_b, {"account_id": source})
    assert applied.status_code == 200, applied.text
    _assert_both_december_legs(db, scheduled_id, source, dest)
    again = confirmed_apply(client, headers_b, {"account_id": source})
    assert again.status_code == 200, again.text
    _assert_both_december_legs(db, scheduled_id, source, dest)
    headers_a = _login(client, "owner-a")
    _assert_owner_cannot_see_destination(client, headers_a, db, owner_a, source, dest)


def test_sweep_targets_skip_an_automation_user_with_the_lowest_id(
    db: Engine,
) -> None:
    """An automation user stays out even when their role would otherwise qualify and their id is lower."""
    with db.begin() as conn:
        automation_id = int(
            conn.execute(text("SELECT id FROM users WHERE is_automation = true")).scalar_one()
        )
        conn.execute(
            text("UPDATE users SET role = 'owner' WHERE id = :user_id"),
            {"user_id": automation_id},
        )
        human_id = int(
            conn.execute(
                text(
                    """
                    INSERT INTO users (username, email, password_hash, role, is_active)
                    VALUES ('human-owner', 'human-owner@example.com', :password_hash, 'owner', true)
                    RETURNING id
                    """
                ),
                {"password_hash": hash_password(OWNER_PASSWORD)},
            ).scalar_one()
        )
        account_id = int(
            conn.execute(
                text(
                    """
                    INSERT INTO accounts (name, type, active)
                    VALUES ('Automation Check', 'checking', true)
                    RETURNING id
                    """
                )
            ).scalar_one()
        )
        conn.execute(
            text(
                """
                INSERT INTO user_accounts (user_id, account_id)
                VALUES (:automation_id, :account_id), (:human_id, :account_id)
                """
            ),
            {"automation_id": automation_id, "human_id": human_id, "account_id": account_id},
        )
        conn.execute(
            text(
                """
                INSERT INTO scheduled (
                    account_id, payee, amount, cadence, day_of_month, next_date, active
                )
                VALUES (:account_id, 'Bill', -10, 'monthly', 22, '2026-11-22', true)
                """
            ),
            {"account_id": account_id},
        )
    assert automation_id < human_id
    owners = [owner for account, owner in sweep_targets(db) if account == account_id]
    assert owners == [human_id]


def test_app_launch_materializes_an_active_template(db: Engine, monkeypatch) -> None:
    """Opening the app runs the sweep. A due template is planned without anyone opening the account."""
    account_id = _seed_account(db)
    today = business_today()
    due = today + timedelta(days=3)
    with db.begin() as conn:
        scheduled_id = int(
            conn.execute(
                text(
                    """
                    INSERT INTO scheduled (
                        account_id, payee, amount, cadence, day_of_month, next_date, active
                    )
                    VALUES (:account_id, 'Launch Bill', -40, 'monthly', :day, :due, true)
                    RETURNING id
                    """
                ),
                {"account_id": account_id, "day": due.day, "due": due},
            ).scalar_one()
        )
    assert _planned_dates(db, scheduled_id) == []
    monkeypatch.setenv("NMR_SCHEDULED_SWEEP", "on")
    monkeypatch.setenv("NMR_SCHEDULED_SWEEP_POLL_SECONDS", "0.05")
    with TestClient(app):
        found: list[str] = []
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            found = _planned_dates(db, scheduled_id)
            if due.isoformat() in found:
                break
            time.sleep(0.05)
        assert found == [due.isoformat()]


NEXT_DAY = date(2026, 11, 24)


def _setup_visible_transfer(
    client: TestClient, db: Engine, monkeypatch
) -> tuple[int, int, int, dict[str, str]]:
    """One owner can see both accounts. Monthly X→Y transfer of 100 on the 22nd."""
    _freeze_today(monkeypatch, CREATED)
    owner = _insert_owner(db, "owner-b")
    source = _insert_account(db, SOURCE_NAME, "checking")
    dest = _insert_account(db, DEST_NAME, "savings")
    _grant(db, owner, source)
    _grant(db, owner, dest)
    headers = _login(client, "owner-b")
    created = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": source,
            "payee": TRANSFER_PAYEE,
            "amount": "-100.00",
            "cadence": "monthly",
            "next_date": BILL_DAY.isoformat(),
            "transfer_account_id": dest,
        },
    )
    assert created.status_code == 200, created.text
    scheduled_id = int(created.json()["id"])
    _freeze_today(monkeypatch, ROLLED)
    assert sweep_scheduled(db, today=ROLLED)["failed"] == 0
    return source, dest, scheduled_id, headers


def _unlink_december_source(
    client: TestClient, db: Engine, headers: dict[str, str], scheduled_id: int
) -> int:
    source_row, dest_row = _december_legs(db, scheduled_id)
    assert source_row is not None and dest_row is not None
    patched = client.patch(
        f"/api/ledger/{source_row['id']}",
        headers=headers,
        json={"transfer_account_id": None},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["entry"]["linked_entry_id"] is None
    kept, gone = _december_legs(db, scheduled_id)
    assert kept is not None and kept["linked_entry_id"] is None
    assert gone is None
    return int(source_row["id"])


def test_user_unlinked_transfer_leg_stays_unlinked_across_sweep_and_home_apply(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    """The owner removed the destination leg. The next sweep and Home apply leave it off."""
    source, dest, scheduled_id, headers = _setup_visible_transfer(client, db, monkeypatch)
    _unlink_december_source(client, db, headers, scheduled_id)

    _freeze_today(monkeypatch, NEXT_DAY)
    assert sweep_scheduled(db, today=NEXT_DAY)["failed"] == 0
    kept, gone = _december_legs(db, scheduled_id)
    assert kept is not None and kept["linked_entry_id"] is None
    assert Decimal(kept["amount"]) == Decimal("-100.00")
    assert gone is None

    applied = confirmed_apply(client, headers, {"account_id": source})
    assert applied.status_code == 200, applied.text
    kept, gone = _december_legs(db, scheduled_id)
    assert kept is not None and kept["linked_entry_id"] is None
    assert gone is None
    with db.connect() as conn:
        dest_rows = conn.execute(
            text(
                """
                SELECT count(*) FROM ledger_entries
                WHERE account_id = :account_id AND occurred_on = :occurred_on
                """
            ),
            {"account_id": dest, "occurred_on": NEXT_BILL},
        ).scalar_one()
    assert dest_rows == 0


def test_unlinked_transfer_amount_change_does_not_rebuild_the_other_leg(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    """After the owner unlinks and changes the source to -80, Y does not come back at +80."""
    source, _dest, scheduled_id, headers = _setup_visible_transfer(client, db, monkeypatch)
    source_id = _unlink_december_source(client, db, headers, scheduled_id)
    resized = client.patch(
        f"/api/ledger/{source_id}",
        headers=headers,
        json={"amount": "-80.00"},
    )
    assert resized.status_code == 200, resized.text
    assert Decimal(resized.json()["entry"]["amount"]) == Decimal("-80.00")
    assert resized.json()["entry"]["linked_entry_id"] is None

    _freeze_today(monkeypatch, NEXT_DAY)
    assert sweep_scheduled(db, today=NEXT_DAY)["failed"] == 0
    applied = confirmed_apply(client, headers, {"account_id": source})
    assert applied.status_code == 200, applied.text
    kept, gone = _december_legs(db, scheduled_id)
    assert kept is not None and kept["linked_entry_id"] is None
    assert Decimal(kept["amount"]) == Decimal("-80.00")
    assert gone is None


def test_unlinking_a_withheld_transfer_leg_stays_unlinked_across_sweep_and_home_apply(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    """A withheld row that B clears stays unlinked. The mark must not survive the unlink."""
    owner_a, _owner_b, source, dest, scheduled_id, headers_b = _setup_shared_transfer(
        client, db, monkeypatch
    )
    with db.begin() as conn:
        materialize_account(conn, source, today=ROLLED, user_id=owner_a)
    source_row, dest_row = _december_legs(db, scheduled_id)
    assert source_row is not None and dest_row is None
    with db.connect() as conn:
        withheld = conn.execute(
            text("SELECT transfer_leg_withheld FROM ledger_entries WHERE id = :entry_id"),
            {"entry_id": source_row["id"]},
        ).scalar_one()
    assert withheld is True

    cleared = client.patch(
        f"/api/ledger/{source_row['id']}",
        headers=headers_b,
        json={"transfer_account_id": None},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["entry"]["linked_entry_id"] is None

    assert sweep_scheduled(db, today=ROLLED)["failed"] == 0
    kept, gone = _december_legs(db, scheduled_id)
    assert kept is not None and kept["linked_entry_id"] is None
    assert gone is None

    applied = confirmed_apply(client, headers_b, {"account_id": source})
    assert applied.status_code == 200, applied.text
    kept, gone = _december_legs(db, scheduled_id)
    assert kept is not None and kept["linked_entry_id"] is None
    assert Decimal(kept["amount"]) == Decimal("-100.00")
    assert gone is None
    with db.connect() as conn:
        inflow = conn.execute(
            text(
                """
                SELECT count(*) FROM ledger_entries
                WHERE account_id = :account_id AND occurred_on = :occurred_on AND amount > 0
                """
            ),
            {"account_id": dest, "occurred_on": NEXT_BILL},
        ).scalar_one()
    assert inflow == 0

