"""NMR-588: match one planned occurrence to the bank item, or skip just that date.

Synthetic payroll only. Matching takes the bank amount and date onto the
occurrence and clears it. The bank row stays (no-delete users cannot lose it)
but no longer counts. Later dates on the same schedule stay. Skip is a status
change, so the daily sweep cannot put that date back, and delete still returns
the NMR-522 conflict.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.domain.scheduled import materialize_account
from app.domain.scheduled_sweep import sweep_scheduled
from tests.test_envelopes import _admin_headers, _seed_account
from tests.test_ledger_write_carveout_nmr576 import _carve, _editor_on

MESSAGE = (
    "This is a scheduled transaction — you can't delete it directly. Delete the schedule first."
)

TODAY = date(2026, 11, 26)
AS_OF = "2027-01-15"
PLANNED = Decimal("1000.00")
ACTUAL = Decimal("1250.00")
PAYEE = "Demo Payroll"
BANK_PAYEE = "DEMO PAYROLL CREDIT"


def _freeze(monkeypatch: pytest.MonkeyPatch, day: date = TODAY) -> None:
    for module in (
        "app.domain.balance",
        "app.domain.budget_math",
        "app.domain.scheduled",
        "app.domain.projection",
        "app.domain.scheduled_sweep",
        "app.routers.accounts",
    ):
        monkeypatch.setattr(f"{module}.business_today", lambda day=day: day)


def _schedule(client: TestClient, headers: dict[str, str], account_id: int) -> dict:
    created = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": PAYEE,
            "amount": str(PLANNED),
            "cadence": "every_2_weeks",
            "next_date": "2026-11-27",
        },
    )
    assert created.status_code == 200, created.text
    return created.json()


def _planned(engine: Engine, scheduled_id: int) -> list[dict]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT id, occurred_on::text AS occurred_on, amount, status, payee
                FROM ledger_entries
                WHERE scheduled_id = :scheduled_id
                ORDER BY occurred_on, id
                """
            ),
            {"scheduled_id": scheduled_id},
        ).mappings().all()
    return [dict(row) for row in rows]


def _row(engine: Engine, entry_id: int) -> dict:
    with engine.connect() as conn:
        row = conn.execute(
            text(
                """
                SELECT id, account_id, amount, occurred_on::text AS occurred_on,
                       status, payee, scheduled_id, superseded_by
                FROM ledger_entries
                WHERE id = :id
                """
            ),
            {"id": entry_id},
        ).mappings().one()
    return dict(row)


def _count(engine: Engine, account_id: int) -> int:
    with engine.connect() as conn:
        return int(
            conn.execute(
                text("SELECT COUNT(*) FROM ledger_entries WHERE account_id = :account_id"),
                {"account_id": account_id},
            ).scalar_one()
        )


def _balance(client: TestClient, headers: dict[str, str], account_id: int) -> dict:
    response = client.get(
        f"/api/accounts/{account_id}/balance",
        headers=headers,
        params={"as_of": AS_OF},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _bank(engine: Engine, account_id: int, *, amount: str = str(ACTUAL)) -> int:
    with engine.begin() as conn:
        return int(
            conn.execute(
                text(
                    """
                    INSERT INTO ledger_entries (
                        account_id, amount, occurred_on, posted_on, payee,
                        status, source, import_key, client_id
                    )
                    VALUES (
                        :account_id, :amount, '2026-11-26', '2026-11-26', :payee,
                        'cleared', 'import', 'demo-payroll-1', 'row-1'
                    )
                    RETURNING id
                    """
                ),
                {"account_id": account_id, "amount": amount, "payee": BANK_PAYEE},
            ).scalar_one()
        )


def _listed_ids(client: TestClient, headers: dict[str, str], account_id: int) -> set[int]:
    listed = client.get(
        "/api/ledger",
        headers=headers,
        params={"account_id": account_id, "limit": 100},
    )
    assert listed.status_code == 200, listed.text
    return {int(item["id"]) for item in listed.json()["entries"]}


def test_match_takes_the_bank_amount_and_date_and_leaves_later_dates(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PROJECTION_HORIZON_DAYS", "43")
    _freeze(monkeypatch)
    headers = _admin_headers(client)
    account_id = _seed_account(db)
    template = _schedule(client, headers, account_id)
    rows = _planned(db, template["id"])
    by_date = {row["occurred_on"]: row for row in rows}
    assert set(by_date) >= {"2026-11-27", "2026-12-11", "2026-12-25", "2027-01-08"}
    occurrence_id = int(by_date["2026-11-27"]["id"])
    bank_id = _bank(db, account_id)
    before = _balance(client, headers, account_id)
    before_count = _count(db, account_id)

    matched = client.post(
        "/api/scheduled/occurrences/match",
        headers=headers,
        json={"entry_id": occurrence_id, "bank_entry_id": bank_id},
    )
    assert matched.status_code == 200, matched.text
    assert matched.json()["verdict"] == "matched"

    occurrence = _row(db, occurrence_id)
    assert Decimal(occurrence["amount"]) == ACTUAL
    assert occurrence["occurred_on"] == "2026-11-26"
    assert occurrence["status"] == "cleared"
    assert occurrence["payee"] == PAYEE
    assert occurrence["scheduled_id"] == template["id"]
    bank = _row(db, bank_id)
    assert bank["status"] == "skipped"
    assert bank["superseded_by"] == occurrence_id
    assert _count(db, account_id) == before_count
    assert bank_id not in _listed_ids(client, headers, account_id)
    assert occurrence_id in _listed_ids(client, headers, account_id)

    after = _balance(client, headers, account_id)
    assert Decimal(after["available"]) == Decimal(before["available"])
    assert Decimal(after["projected"]) == Decimal(before["projected"]) - PLANNED
    later = {
        row["occurred_on"]: Decimal(row["amount"])
        for row in _planned(db, template["id"])
        if row["status"] == "planned"
    }
    assert later == {
        "2026-12-11": PLANNED,
        "2026-12-25": PLANNED,
        "2027-01-08": PLANNED,
    }

    with db.begin() as conn:
        materialize_account(conn, account_id, today=TODAY)
    sweep_scheduled(db, today=TODAY)
    still = {row["occurred_on"] for row in _planned(db, template["id"]) if row["status"] == "planned"}
    assert "2026-11-27" not in still
    assert still == {"2026-12-11", "2026-12-25", "2027-01-08"}

    with db.connect() as conn:
        audit = conn.execute(
            text(
                """
                SELECT user_id, action
                FROM audit_log
                WHERE action = 'occurrence_matched' AND entity_id = :entry_id
                """
            ),
            {"entry_id": occurrence_id},
        ).mappings().one()
        admin_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
    assert audit["action"] == "occurrence_matched"
    assert audit["user_id"] == admin_id


def test_match_does_not_delete_when_ledger_delete_is_denied(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PROJECTION_HORIZON_DAYS", "43")
    _freeze(monkeypatch)
    headers = _admin_headers(client)
    account_id = _seed_account(db)
    template = _schedule(client, headers, account_id)
    with db.begin() as conn:
        conn.execute(text("UPDATE users SET deny_ledger_delete = true WHERE username = 'admin'"))
    occurrence_id = next(row["id"] for row in _planned(db, template["id"]) if row["occurred_on"] == "2026-11-27")
    bank_id = _bank(db, account_id)
    before_count = _count(db, account_id)

    matched = client.post(
        "/api/scheduled/occurrences/match",
        headers=headers,
        json={"entry_id": int(occurrence_id), "bank_entry_id": bank_id},
    )
    assert matched.status_code == 200, matched.text
    assert _count(db, account_id) == before_count
    assert _row(db, bank_id)["id"] == bank_id
    blocked = client.delete(
        f"/api/ledger/{bank_id}",
        headers=headers,
        params={"confirm": "true"},
    )
    assert blocked.status_code == 403, blocked.text
    assert _row(db, bank_id)["id"] == bank_id


def test_match_refuses_a_statement_matched_bank_row(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PROJECTION_HORIZON_DAYS", "43")
    _freeze(monkeypatch)
    headers = _admin_headers(client)
    account_id = _seed_account(db)
    template = _schedule(client, headers, account_id)
    occurrence_id = next(row["id"] for row in _planned(db, template["id"]) if row["occurred_on"] == "2026-11-27")
    bank_id = _bank(db, account_id)
    with db.begin() as conn:
        statement_id = conn.execute(
            text(
                """
                INSERT INTO statements (account_id, period_end, ending_balance)
                VALUES (:account_id, '2026-11-30', 1250.00)
                RETURNING id
                """
            ),
            {"account_id": account_id},
        ).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO statement_lines (statement_id, posted_on, amount, payee_raw, matched_entry_id)
                VALUES (:statement_id, '2026-11-26', 1250.00, :payee, :entry_id)
                """
            ),
            {"statement_id": statement_id, "payee": BANK_PAYEE, "entry_id": bank_id},
        )
    refused = client.post(
        "/api/scheduled/occurrences/match",
        headers=headers,
        json={"entry_id": int(occurrence_id), "bank_entry_id": bank_id},
    )
    assert refused.status_code == 409, refused.text
    assert _row(db, bank_id)["status"] == "cleared"
    assert _row(db, int(occurrence_id))["status"] == "planned"
    assert Decimal(_row(db, int(occurrence_id))["amount"]) == PLANNED


def test_skip_drops_one_date_from_the_forecast_and_survives_the_sweep(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PROJECTION_HORIZON_DAYS", "43")
    _freeze(monkeypatch)
    headers = _admin_headers(client)
    account_id = _seed_account(db)
    template = _schedule(client, headers, account_id)
    rows = _planned(db, template["id"])
    target = next(row for row in rows if row["occurred_on"] == "2026-12-11")
    before = _balance(client, headers, account_id)
    before_count = _count(db, account_id)

    skipped = client.post(
        "/api/scheduled/occurrences/skip",
        headers=headers,
        json={"entry_id": int(target["id"])},
    )
    assert skipped.status_code == 200, skipped.text
    assert skipped.json()["verdict"] == "skipped"
    assert _count(db, account_id) == before_count
    assert _row(db, int(target["id"]))["status"] == "skipped"
    assert Decimal(_row(db, int(target["id"]))["amount"]) == PLANNED

    after = _balance(client, headers, account_id)
    assert Decimal(after["projected"]) == Decimal(before["projected"]) - PLANNED
    still = {row["occurred_on"] for row in _planned(db, template["id"]) if row["status"] == "planned"}
    assert still == {"2026-11-27", "2026-12-25", "2027-01-08"}

    again = client.post(
        "/api/scheduled/occurrences/skip",
        headers=headers,
        json={"entry_id": int(target["id"])},
    )
    assert again.status_code == 200, again.text
    assert _count(db, account_id) == before_count

    with db.begin() as conn:
        materialize_account(conn, account_id, today=TODAY)
    sweep_scheduled(db, today=TODAY)
    after_sweep = {row["occurred_on"] for row in _planned(db, template["id"]) if row["status"] == "planned"}
    assert after_sweep == still
    assert _row(db, int(target["id"]))["status"] == "skipped"

    blocked = client.delete(
        f"/api/ledger/{target['id']}",
        headers=headers,
        params={"confirm": "true"},
    )
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["detail"]["message"] == MESSAGE
    assert _row(db, int(target["id"]))["status"] == "skipped"

    restored = client.post(
        "/api/scheduled/occurrences/unskip",
        headers=headers,
        json={"entry_id": int(target["id"])},
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["verdict"] == "unskipped"
    assert _row(db, int(target["id"]))["status"] == "planned"
    restored_balance = _balance(client, headers, account_id)
    assert Decimal(restored_balance["projected"]) == Decimal(before["projected"])

    refused = client.post(
        "/api/scheduled/occurrences/unskip",
        headers=headers,
        json={"entry_id": int(next(row["id"] for row in rows if row["occurred_on"] == "2026-11-27"))},
    )
    assert refused.status_code == 409, refused.text


def test_skip_and_match_are_user_scoped(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PROJECTION_HORIZON_DAYS", "43")
    _freeze(monkeypatch)
    headers = _admin_headers(client)
    account_id = _seed_account(db)
    template = _schedule(client, headers, account_id)
    occurrence_id = next(row["id"] for row in _planned(db, template["id"]) if row["occurred_on"] == "2026-11-27")
    created = client.post(
        "/api/admin/users",
        headers=headers,
        json={
            "username": "neighbor",
            "email": "neighbor@example.com",
            "password": "NeighborPassword123!",
            "role": "owner",
            "account_ids": [],
        },
    )
    assert created.status_code == 200, created.text
    token = client.post(
        "/api/auth/login",
        json={"username": "neighbor", "password": "NeighborPassword123!"},
    ).json()["access_token"]
    stranger = {"Authorization": f"Bearer {token}"}
    skipped = client.post(
        "/api/scheduled/occurrences/skip",
        headers=stranger,
        json={"entry_id": int(occurrence_id)},
    )
    assert skipped.status_code == 404, skipped.text
    assert _row(db, int(occurrence_id))["status"] == "planned"


def test_carved_editor_agent_can_skip_and_a_password_editor_cannot(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PROJECTION_HORIZON_DAYS", "43")
    _freeze(monkeypatch)
    personal, _business, owner, agent, identity = _editor_on(client, db, "louis")
    created = client.post(
        "/api/scheduled",
        headers=owner,
        json={
            "account_id": personal,
            "payee": PAYEE,
            "amount": str(PLANNED),
            "cadence": "every_2_weeks",
            "next_date": "2026-11-27",
        },
    )
    assert created.status_code == 200, created.text
    occurrence_id = next(
        row["id"]
        for row in _planned(db, created.json()["id"])
        if row["occurred_on"] == "2026-12-11"
    )
    password = client.post(
        "/api/auth/login",
        json={"username": "louis", "password": "EditorPassword123!"},
    ).json()["access_token"]
    refused = client.post(
        "/api/scheduled/occurrences/skip",
        headers={"Authorization": f"Bearer {password}"},
        json={"entry_id": int(occurrence_id)},
    )
    assert refused.status_code == 403, refused.text
    assert _row(db, int(occurrence_id))["status"] == "planned"

    _carve(monkeypatch, identity, personal)
    skipped = client.post(
        "/api/scheduled/occurrences/skip",
        headers=agent,
        json={"entry_id": int(occurrence_id)},
    )
    assert skipped.status_code == 200, skipped.text
    assert _row(db, int(occurrence_id))["status"] == "skipped"
    assert {row["occurred_on"] for row in _planned(db, created.json()["id"]) if row["status"] == "planned"} >= {
        "2026-11-27",
        "2026-12-25",
    }
