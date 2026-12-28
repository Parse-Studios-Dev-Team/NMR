"""Vic N304: budget sums ignore absorbed rows, and a match cannot delete a row.

Synthetic amounts only. A no-delete caller cannot match outside the amount and
date window. A full-permission caller can, and unmatch puts both rows back.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.domain.occurrence_reconcile import _within_match_tolerance
from app.domain.scheduled import materialize_account
from app.domain.scheduled_sweep import sweep_scheduled
from tests.test_envelopes import _admin_headers, _seed_account

TODAY = date(2026, 11, 26)
UTILITIES = Decimal("58.00")
DINING = Decimal("40.00")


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


def _budget(client: TestClient, headers: dict[str, str], account_id: int) -> dict:
    response = client.get(
        "/api/envelopes",
        headers=headers,
        params={"account_id": account_id, "month": "2026-11"},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _envelope(body: dict, name: str) -> dict:
    return next(row for row in body["envelopes"] if row["category"] == name)


def _statement_adjustment(body: dict) -> str | None:
    for row in body["flow_adjustments"]:
        if row["label"] == "Statement adjustment":
            return f"{row['direction']} {row['amount']}"
    return None


def _row(engine: Engine, entry_id: int) -> dict:
    with engine.connect() as conn:
        row = conn.execute(
            text(
                """
                SELECT amount, occurred_on::text AS occurred_on, posted_on::text AS posted_on,
                       status, payee, processing_flag, superseded_by, scheduled_id
                FROM ledger_entries
                WHERE id = :id
                """
            ),
            {"id": entry_id},
        ).mappings().one()
        splits = conn.execute(
            text(
                """
                SELECT category_id, amount
                FROM ledger_splits
                WHERE entry_id = :id
                ORDER BY id
                """
            ),
            {"id": entry_id},
        ).mappings().all()
    return {
        "amount": f"{row['amount']:.2f}",
        "occurred_on": row["occurred_on"],
        "posted_on": row["posted_on"],
        "status": row["status"],
        "payee": row["payee"],
        "processing_flag": bool(row["processing_flag"]),
        "superseded_by": row["superseded_by"],
        "scheduled_id": row["scheduled_id"],
        "splits": [(int(split["category_id"]), f"{split['amount']:.2f}") for split in splits],
    }


def _planned_id(engine: Engine, scheduled_id: int) -> int:
    with engine.connect() as conn:
        return int(
            conn.execute(
                text(
                    """
                    SELECT id FROM ledger_entries
                    WHERE scheduled_id = :scheduled_id AND status = 'planned'
                    ORDER BY occurred_on, id
                    LIMIT 1
                    """
                ),
                {"scheduled_id": scheduled_id},
            ).scalar_one()
        )


def test_match_does_not_double_count_utilities_and_skip_leaves_spent(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PROJECTION_HORIZON_DAYS", "43")
    _freeze(monkeypatch)
    headers = _admin_headers(client)
    account_id = _seed_account(db)
    created = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "City Water",
            "amount": f"-{UTILITIES}",
            "cadence": "monthly",
            "next_date": "2026-11-27",
            "category": "Utilities",
        },
    )
    assert created.status_code == 200, created.text
    category_id = int(created.json()["category_id"])
    occurrence_id = _planned_id(db, created.json()["id"])
    with db.begin() as conn:
        bank_id = int(
            conn.execute(
                text(
                    """
                    INSERT INTO ledger_entries (
                        account_id, amount, occurred_on, posted_on, payee, status, source
                    )
                    VALUES (
                        :account_id, :amount, '2026-11-24', '2026-11-24', 'CITY WATER',
                        'cleared', 'import'
                    )
                    RETURNING id
                    """
                ),
                {"account_id": account_id, "amount": f"-{UTILITIES}"},
            ).scalar_one()
        )
        conn.execute(
            text(
                """
                INSERT INTO ledger_splits (entry_id, category_id, amount)
                VALUES (:entry_id, :category_id, :amount)
                """
            ),
            {"entry_id": bank_id, "category_id": category_id, "amount": UTILITIES},
        )
    before = _budget(client, headers, account_id)
    assert _envelope(before, "Utilities")["spent_cleared"] == "58.00"
    assert before["ready_to_assign"] == "-58.00"

    matched = client.post(
        "/api/scheduled/occurrences/match",
        headers=headers,
        json={"entry_id": occurrence_id, "bank_entry_id": bank_id},
    )
    assert matched.status_code == 200, matched.text
    after = _budget(client, headers, account_id)
    utilities = _envelope(after, "Utilities")
    assert utilities["spent_cleared"] == "58.00"
    assert utilities["spent_planned"] == "0.00"
    assert utilities["spent"] == "58.00"
    assert after["ready_to_assign"] == "-58.00"
    assert _statement_adjustment(after) is None

    dining = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Corner Cafe",
            "amount": f"-{DINING}",
            "cadence": "monthly",
            "next_date": "2026-11-28",
            "category": "Dining",
        },
    )
    assert dining.status_code == 200, dining.text
    dining_id = _planned_id(db, dining.json()["id"])
    with_plan = _budget(client, headers, account_id)
    planned_dining = _envelope(with_plan, "Dining")
    assert planned_dining["spent"] == "40.00"
    assert planned_dining["spent_planned"] == "40.00"
    skipped = client.post(
        "/api/scheduled/occurrences/skip",
        headers=headers,
        json={"entry_id": dining_id},
    )
    assert skipped.status_code == 200, skipped.text
    final = _budget(client, headers, account_id)
    cafe_rows = [row for row in final["envelopes"] if row["category"] == "Dining"]
    assert cafe_rows == [] or (
        cafe_rows[0]["spent"] == "0.00"
        and cafe_rows[0]["spent_cleared"] == "0.00"
        and cafe_rows[0]["spent_planned"] == "0.00"
        and all(item["payee"] != "Corner Cafe" for item in cafe_rows[0]["activity"])
    )
    assert final["ready_to_assign"] == "-58.00"
    assert _statement_adjustment(final) is None


def test_out_of_tolerance_match_cannot_delete_and_unmatch_restores(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _freeze(monkeypatch)
    headers = _admin_headers(client)
    account_id = _seed_account(db)
    gym_on = (TODAY + timedelta(days=2)).isoformat()
    created = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Gym",
            "amount": "-30.00",
            "cadence": "monthly",
            "next_date": gym_on,
        },
    )
    assert created.status_code == 200, created.text
    gym_id = _planned_id(db, created.json()["id"])
    with db.begin() as conn:
        rent_id = int(
            conn.execute(
                text(
                    """
                    INSERT INTO ledger_entries (
                        account_id, amount, occurred_on, posted_on, payee, status, source
                    )
                    VALUES (
                        :account_id, -1500.00, :occurred_on, :occurred_on, 'Rent',
                        'cleared', 'manual'
                    )
                    RETURNING id
                    """
                ),
                {"account_id": account_id, "occurred_on": gym_on},
            ).scalar_one()
        )
        conn.execute(text("UPDATE users SET deny_ledger_delete = true WHERE username = 'admin'"))
    gym_before = _row(db, gym_id)
    rent_before = _row(db, rent_id)

    denied = client.post(
        "/api/scheduled/occurrences/match",
        headers=headers,
        json={"entry_id": gym_id, "bank_entry_id": rent_id, "override": True},
    )
    assert denied.status_code == 409, denied.text
    assert _row(db, gym_id) == gym_before
    assert _row(db, rent_id) == rent_before

    with db.begin() as conn:
        conn.execute(text("UPDATE users SET deny_ledger_delete = false WHERE username = 'admin'"))
    still = client.post(
        "/api/scheduled/occurrences/match",
        headers=headers,
        json={"entry_id": gym_id, "bank_entry_id": rent_id},
    )
    assert still.status_code == 409, still.text
    assert _row(db, gym_id) == gym_before
    assert _row(db, rent_id) == rent_before

    forced = client.post(
        "/api/scheduled/occurrences/match",
        headers=headers,
        json={"entry_id": gym_id, "bank_entry_id": rent_id, "override": True},
    )
    assert forced.status_code == 200, forced.text
    assert _row(db, gym_id)["amount"] == "-1500.00"
    assert _row(db, gym_id)["status"] == "cleared"
    assert _row(db, rent_id)["status"] == "skipped"
    assert _row(db, rent_id)["superseded_by"] == gym_id

    restored = client.post(
        "/api/scheduled/occurrences/unmatch",
        headers=headers,
        json={"entry_id": gym_id},
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["verdict"] == "unmatched"
    assert _row(db, gym_id) == gym_before
    assert _row(db, rent_id) == rent_before


def test_match_refuses_a_transfer_leg_and_a_missing_posted_on(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _freeze(monkeypatch)
    headers = _admin_headers(client)
    checking = _seed_account(db)
    with db.begin() as conn:
        savings = int(
            conn.execute(
                text(
                    """
                    INSERT INTO accounts (name, type, active)
                    VALUES ('Savings', 'savings', true)
                    RETURNING id
                    """
                )
            ).scalar_one()
        )
        admin_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        conn.execute(
            text("INSERT INTO user_accounts (user_id, account_id) VALUES (:user_id, :account_id)"),
            {"user_id": admin_id, "account_id": savings},
        )
    transfer = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": checking,
            "payee": "Move to savings",
            "amount": "-25.00",
            "cadence": "monthly",
            "next_date": (TODAY + timedelta(days=2)).isoformat(),
            "transfer_account_id": savings,
        },
    )
    assert transfer.status_code == 200, transfer.text
    leg_id = _planned_id(db, transfer.json()["id"])
    with db.begin() as conn:
        bank_id = int(
            conn.execute(
                text(
                    """
                    INSERT INTO ledger_entries (
                        account_id, amount, occurred_on, posted_on, payee, status, source
                    )
                    VALUES (
                        :account_id, -25.00, :occurred_on, :occurred_on, 'Savings xfer',
                        'cleared', 'manual'
                    )
                    RETURNING id
                    """
                ),
                {"account_id": checking, "occurred_on": (TODAY + timedelta(days=2)).isoformat()},
            ).scalar_one()
        )
        bare_id = int(
            conn.execute(
                text(
                    """
                    INSERT INTO ledger_entries (
                        account_id, amount, occurred_on, payee, status, source
                    )
                    VALUES (
                        :account_id, -25.00, :occurred_on, 'No post date', 'cleared', 'manual'
                    )
                    RETURNING id
                    """
                ),
                {"account_id": checking, "occurred_on": (TODAY + timedelta(days=3)).isoformat()},
            ).scalar_one()
        )
    plain = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": checking,
            "payee": "Plain bill",
            "amount": "-25.00",
            "cadence": "monthly",
            "next_date": (TODAY + timedelta(days=3)).isoformat(),
        },
    )
    assert plain.status_code == 200, plain.text
    plain_id = _planned_id(db, plain.json()["id"])
    leg_before = _row(db, leg_id)
    plain_before = _row(db, plain_id)

    refused_leg = client.post(
        "/api/scheduled/occurrences/match",
        headers=headers,
        json={"entry_id": leg_id, "bank_entry_id": bank_id},
    )
    assert refused_leg.status_code == 409, refused_leg.text
    assert _row(db, leg_id) == leg_before

    missing_post = client.post(
        "/api/scheduled/occurrences/match",
        headers=headers,
        json={"entry_id": plain_id, "bank_entry_id": bare_id},
    )
    assert missing_post.status_code == 422, missing_post.text
    assert missing_post.json()["detail"] == "The bank row needs a posted_on date."
    assert _row(db, plain_id) == plain_before
    assert _row(db, bare_id)["posted_on"] is None


def test_unmatch_refuses_a_reconciled_occurrence_or_bank_row(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _freeze(monkeypatch)
    headers = _admin_headers(client)
    account_id = _seed_account(db)
    day = (TODAY + timedelta(days=2)).isoformat()
    created = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Gym",
            "amount": "-30.00",
            "cadence": "monthly",
            "next_date": day,
        },
    )
    assert created.status_code == 200, created.text
    occurrence_id = _planned_id(db, created.json()["id"])
    with db.begin() as conn:
        bank_id = int(
            conn.execute(
                text(
                    """
                    INSERT INTO ledger_entries (
                        account_id, amount, occurred_on, posted_on, payee, status, source
                    )
                    VALUES (
                        :account_id, -30.00, :day, :day, 'GYM', 'cleared', 'manual'
                    )
                    RETURNING id
                    """
                ),
                {"account_id": account_id, "day": day},
            ).scalar_one()
        )
    matched = client.post(
        "/api/scheduled/occurrences/match",
        headers=headers,
        json={"entry_id": occurrence_id, "bank_entry_id": bank_id},
    )
    assert matched.status_code == 200, matched.text
    with db.begin() as conn:
        statement_id = conn.execute(
            text(
                """
                INSERT INTO statements (account_id, period_end, ending_balance)
                VALUES (:account_id, '2026-11-30', -30.00)
                RETURNING id
                """
            ),
            {"account_id": account_id},
        ).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO statement_lines (statement_id, posted_on, amount, payee_raw, matched_entry_id)
                VALUES (:statement_id, :day, -30.00, 'GYM', :entry_id)
                """
            ),
            {"statement_id": statement_id, "day": day, "entry_id": occurrence_id},
        )
    locked = _row(db, occurrence_id)
    hidden = _row(db, bank_id)
    refused = client.post(
        "/api/scheduled/occurrences/unmatch",
        headers=headers,
        json={"entry_id": occurrence_id},
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == "Unreconcile this statement before matching the row."
    assert _row(db, occurrence_id) == locked
    assert _row(db, bank_id) == hidden
    with db.connect() as conn:
        still = conn.execute(
            text("SELECT matched_entry_id FROM statement_lines WHERE matched_entry_id = :id"),
            {"id": occurrence_id},
        ).scalar_one()
    assert int(still) == occurrence_id

    with db.begin() as conn:
        conn.execute(text("DELETE FROM statement_lines WHERE matched_entry_id = :id"), {"id": occurrence_id})
        conn.execute(
            text(
                """
                INSERT INTO statement_lines (statement_id, posted_on, amount, payee_raw, matched_entry_id)
                VALUES (:statement_id, :day, -30.00, 'GYM', :entry_id)
                """
            ),
            {"statement_id": statement_id, "day": day, "entry_id": bank_id},
        )
    refused_bank = client.post(
        "/api/scheduled/occurrences/unmatch",
        headers=headers,
        json={"entry_id": occurrence_id},
    )
    assert refused_bank.status_code == 409, refused_bank.text
    assert _row(db, occurrence_id)["status"] == "cleared"
    assert _row(db, bank_id)["status"] == "skipped"
    assert _row(db, bank_id)["superseded_by"] == occurrence_id


def test_no_delete_caller_is_measured_against_the_template_amount(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _freeze(monkeypatch)
    headers = _admin_headers(client)
    account_id = _seed_account(db)
    day = (TODAY + timedelta(days=2)).isoformat()
    created = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Gym",
            "amount": "-30.00",
            "cadence": "monthly",
            "next_date": day,
        },
    )
    assert created.status_code == 200, created.text
    occurrence_id = _planned_id(db, created.json()["id"])
    with db.begin() as conn:
        conn.execute(
            text("UPDATE ledger_entries SET amount = -1500.00 WHERE id = :id"),
            {"id": occurrence_id},
        )
        rent_id = int(
            conn.execute(
                text(
                    """
                    INSERT INTO ledger_entries (
                        account_id, amount, occurred_on, posted_on, payee, status, source
                    )
                    VALUES (
                        :account_id, -1500.00, :day, :day, 'Rent', 'cleared', 'manual'
                    )
                    RETURNING id
                    """
                ),
                {"account_id": account_id, "day": day},
            ).scalar_one()
        )
        conn.execute(text("UPDATE users SET deny_ledger_delete = true WHERE username = 'admin'"))
    edited = _row(db, occurrence_id)
    rent = _row(db, rent_id)
    refused = client.post(
        "/api/scheduled/occurrences/match",
        headers=headers,
        json={"entry_id": occurrence_id, "bank_entry_id": rent_id, "override": True},
    )
    assert refused.status_code == 409, refused.text
    assert _row(db, occurrence_id) == edited
    assert _row(db, rent_id) == rent

    with db.begin() as conn:
        conn.execute(text("UPDATE users SET deny_ledger_delete = false WHERE username = 'admin'"))
    allowed = client.post(
        "/api/scheduled/occurrences/match",
        headers=headers,
        json={"entry_id": occurrence_id, "bank_entry_id": rent_id},
    )
    assert allowed.status_code == 200, allowed.text
    assert _row(db, occurrence_id)["status"] == "cleared"
    assert _row(db, rent_id)["superseded_by"] == occurrence_id


def test_unmatch_restores_the_bank_row_after_the_schedule_is_archived(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _freeze(monkeypatch)
    headers = _admin_headers(client)
    account_id = _seed_account(db)
    day = (TODAY + timedelta(days=2)).isoformat()
    created = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Gym",
            "amount": "-30.00",
            "cadence": "monthly",
            "next_date": day,
        },
    )
    assert created.status_code == 200, created.text
    scheduled_id = int(created.json()["id"])
    occurrence_id = _planned_id(db, scheduled_id)
    with db.begin() as conn:
        bank_id = int(
            conn.execute(
                text(
                    """
                    INSERT INTO ledger_entries (
                        account_id, amount, occurred_on, posted_on, payee, status, source
                    )
                    VALUES (
                        :account_id, -30.00, :day, :day, 'GYM', 'cleared', 'manual'
                    )
                    RETURNING id
                    """
                ),
                {"account_id": account_id, "day": day},
            ).scalar_one()
        )
    before = _row(db, bank_id)
    matched = client.post(
        "/api/scheduled/occurrences/match",
        headers=headers,
        json={"entry_id": occurrence_id, "bank_entry_id": bank_id},
    )
    assert matched.status_code == 200, matched.text
    archived = client.delete(
        f"/api/scheduled/{scheduled_id}",
        headers=headers,
        params={"confirm": "true"},
    )
    assert archived.status_code == 200, archived.text
    assert _row(db, bank_id)["status"] == "skipped"
    assert _row(db, bank_id)["superseded_by"] == occurrence_id
    listed = client.get(
        "/api/ledger", headers=headers, params={"account_id": account_id, "limit": 100}
    )
    assert bank_id not in {int(item["id"]) for item in listed.json()["entries"]}

    restored = client.post(
        "/api/scheduled/occurrences/unmatch",
        headers=headers,
        json={"entry_id": occurrence_id},
    )
    assert restored.status_code == 200, restored.text
    assert _row(db, bank_id) == before
    assert _row(db, occurrence_id)["status"] == "skipped"
    assert _row(db, occurrence_id)["amount"] == "-30.00"
    skipped = client.post(
        "/api/scheduled/occurrences/skip",
        headers=headers,
        json={"entry_id": occurrence_id},
    )
    assert skipped.status_code == 400, skipped.text
    listed_after = client.get(
        "/api/ledger", headers=headers, params={"account_id": account_id, "limit": 100}
    )
    assert bank_id in {int(item["id"]) for item in listed_after.json()["entries"]}


def _anchor(engine: Engine, scheduled_id: int) -> tuple[str, str | None]:
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT amount, anchor_amount FROM scheduled WHERE id = :id"),
            {"id": scheduled_id},
        ).one()
    anchor = None if row[1] is None else f"{row[1]:.2f}"
    return f"{row[0]:.2f}", anchor


def _planned_rows(engine: Engine, scheduled_id: int) -> list[str]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT occurred_on::text
                FROM ledger_entries
                WHERE scheduled_id = :id AND status = 'planned'
                ORDER BY occurred_on
                """
            ),
            {"id": scheduled_id},
        ).scalars().all()
    return list(rows)


def test_archived_unmatch_does_not_bring_the_bill_back(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PROJECTION_HORIZON_DAYS", "43")
    _freeze(monkeypatch)
    headers = _admin_headers(client)
    account_id = _seed_account(db)
    day = (TODAY + timedelta(days=3)).isoformat()
    created = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "City Water",
            "amount": "-60.00",
            "cadence": "monthly",
            "next_date": day,
            "category": "Utilities",
        },
    )
    assert created.status_code == 200, created.text
    scheduled_id = int(created.json()["id"])
    category_id = int(created.json()["category_id"])
    occurrence_id = _planned_id(db, scheduled_id)
    with db.begin() as conn:
        bank_id = int(
            conn.execute(
                text(
                    """
                    INSERT INTO ledger_entries (
                        account_id, amount, occurred_on, posted_on, payee, status, source
                    )
                    VALUES (
                        :account_id, -58.00, :day, :day, 'CITY WATER', 'cleared', 'import'
                    )
                    RETURNING id
                    """
                ),
                {"account_id": account_id, "day": day},
            ).scalar_one()
        )
        conn.execute(
            text(
                """
                INSERT INTO ledger_splits (entry_id, category_id, amount)
                VALUES (:entry_id, :category_id, 58.00)
                """
            ),
            {"entry_id": bank_id, "category_id": category_id},
        )
    matched = client.post(
        "/api/scheduled/occurrences/match",
        headers=headers,
        json={"entry_id": occurrence_id, "bank_entry_id": bank_id},
    )
    assert matched.status_code == 200, matched.text
    archived = client.delete(
        f"/api/scheduled/{scheduled_id}",
        headers=headers,
        params={"confirm": "true"},
    )
    assert archived.status_code == 200, archived.text
    with db.begin() as conn:
        conn.execute(text("UPDATE users SET deny_ledger_delete = true WHERE username = 'admin'"))
    restored = client.post(
        "/api/scheduled/occurrences/unmatch",
        headers=headers,
        json={"entry_id": occurrence_id},
    )
    assert restored.status_code == 200, restored.text
    assert _row(db, occurrence_id)["status"] == "skipped"
    assert _row(db, bank_id)["status"] == "cleared"
    assert _row(db, bank_id)["superseded_by"] is None
    assert _row(db, bank_id)["amount"] == "-58.00"
    budget = _budget(client, headers, account_id)
    utilities = _envelope(budget, "Utilities")
    assert utilities["spent"] == "58.00"
    assert utilities["spent_cleared"] == "58.00"
    assert utilities["spent_planned"] == "0.00"
    projection = client.get(
        "/api/projection", headers=headers, params={"account_id": account_id}
    )
    assert projection.status_code == 200, projection.text
    listed = projection.json()["upcoming"] + projection.json()["overdue"]
    assert all(row["payee"] != "City Water" for row in listed)
    assert all(row["amount"] != "-60.00" for row in listed)
    with db.begin() as conn:
        materialize_account(conn, account_id, today=TODAY)
    sweep_scheduled(db, today=TODAY)
    assert _planned_rows(db, scheduled_id) == []
    assert _row(db, occurrence_id)["status"] == "skipped"
    for path in ("skip", "match"):
        body = {"entry_id": occurrence_id}
        if path == "match":
            body["bank_entry_id"] = bank_id
        refused = client.post(
            f"/api/scheduled/occurrences/{path}",
            headers=headers,
            json=body,
        )
        assert refused.status_code == 400, refused.text


def test_no_delete_edits_do_not_move_the_anchor_and_agent_schedules_cannot_match(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _freeze(monkeypatch)
    headers = _admin_headers(client)
    account_id = _seed_account(db)
    day = (TODAY + timedelta(days=2)).isoformat()
    created = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Gym",
            "amount": "-30.00",
            "cadence": "monthly",
            "next_date": day,
        },
    )
    assert created.status_code == 200, created.text
    scheduled_id = int(created.json()["id"])
    assert _anchor(db, scheduled_id) == ("-30.00", "-30.00")
    changed = client.patch(
        f"/api/scheduled/{scheduled_id}",
        headers=headers,
        json={"amount": "-40.00"},
    )
    assert changed.status_code == 200, changed.text
    assert _anchor(db, scheduled_id) == ("-40.00", "-40.00")
    occurrence_id = _planned_id(db, scheduled_id)
    with db.begin() as conn:
        close_id = int(
            conn.execute(
                text(
                    """
                    INSERT INTO ledger_entries (
                        account_id, amount, occurred_on, posted_on, payee, status, source
                    )
                    VALUES (
                        :account_id, -40.00, :day, :day, 'GYM', 'cleared', 'manual'
                    )
                    RETURNING id
                    """
                ),
                {"account_id": account_id, "day": day},
            ).scalar_one()
        )
        conn.execute(text("UPDATE users SET deny_ledger_delete = true WHERE username = 'admin'"))
    allowed = client.post(
        "/api/scheduled/occurrences/match",
        headers=headers,
        json={"entry_id": occurrence_id, "bank_entry_id": close_id},
    )
    assert allowed.status_code == 200, allowed.text

    with db.begin() as conn:
        conn.execute(text("UPDATE users SET deny_ledger_delete = false WHERE username = 'admin'"))
    second = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Rent plan",
            "amount": "-30.00",
            "cadence": "monthly",
            "next_date": (TODAY + timedelta(days=4)).isoformat(),
        },
    )
    assert second.status_code == 200, second.text
    rent_schedule = int(second.json()["id"])
    with db.begin() as conn:
        conn.execute(text("UPDATE users SET deny_ledger_delete = true WHERE username = 'admin'"))
    edited = client.patch(
        f"/api/scheduled/{rent_schedule}",
        headers=headers,
        json={"amount": "-1500.00"},
    )
    assert edited.status_code == 200, edited.text
    assert _anchor(db, rent_schedule) == ("-1500.00", "-30.00")
    rent_occurrence = _planned_id(db, rent_schedule)
    rent_day = (TODAY + timedelta(days=4)).isoformat()
    with db.begin() as conn:
        rent_id = int(
            conn.execute(
                text(
                    """
                    INSERT INTO ledger_entries (
                        account_id, amount, occurred_on, posted_on, payee, status, source
                    )
                    VALUES (
                        :account_id, -1500.00, :day, :day, 'Rent', 'cleared', 'manual'
                    )
                    RETURNING id
                    """
                ),
                {"account_id": account_id, "day": rent_day},
            ).scalar_one()
        )
    before = _row(db, rent_occurrence)
    hidden = _row(db, rent_id)
    refused = client.post(
        "/api/scheduled/occurrences/match",
        headers=headers,
        json={"entry_id": rent_occurrence, "bank_entry_id": rent_id, "override": True},
    )
    assert refused.status_code == 409, refused.text
    assert _row(db, rent_occurrence) == before
    assert _row(db, rent_id) == hidden

    invented = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Plaza Lease",
            "amount": "-1500.00",
            "cadence": "monthly",
            "next_date": (TODAY + timedelta(days=10)).isoformat(),
        },
    )
    assert invented.status_code == 200, invented.text
    invented_id = int(invented.json()["id"])
    assert _anchor(db, invented_id) == ("-1500.00", None)
    invented_occurrence = _planned_id(db, invented_id)
    invented_day = (TODAY + timedelta(days=10)).isoformat()
    with db.begin() as conn:
        invented_bank = int(
            conn.execute(
                text(
                    """
                    INSERT INTO ledger_entries (
                        account_id, amount, occurred_on, posted_on, payee, status, source
                    )
                    VALUES (
                        :account_id, -1500.00, :day, :day, 'Rent copy', 'cleared', 'manual'
                    )
                    RETURNING id
                    """
                ),
                {"account_id": account_id, "day": invented_day},
            ).scalar_one()
        )
    invented_before = _row(db, invented_occurrence)
    bank_before = _row(db, invented_bank)
    blocked = client.post(
        "/api/scheduled/occurrences/match",
        headers=headers,
        json={
            "entry_id": invented_occurrence,
            "bank_entry_id": invented_bank,
            "override": True,
        },
    )
    assert blocked.status_code == 409, blocked.text
    assert _row(db, invented_occurrence) == invented_before
    assert _row(db, invented_bank) == bank_before


def test_amount_tolerance_boundaries_are_inclusive() -> None:
    day = date(2026, 11, 1)
    week = day + timedelta(days=7)
    eight = day + timedelta(days=8)
    assert _within_match_tolerance(Decimal("-1000.00"), day, Decimal("-1250.00"), day)
    assert _within_match_tolerance(Decimal("100.00"), day, Decimal("125.00"), day)
    assert not _within_match_tolerance(Decimal("100.00"), day, Decimal("125.01"), day)
    assert _within_match_tolerance(Decimal("100.00"), day, Decimal("75.00"), day)
    assert not _within_match_tolerance(Decimal("100.00"), day, Decimal("74.99"), day)
    assert not _within_match_tolerance(Decimal("-5.00"), day, Decimal("-0.01"), day)
    assert _within_match_tolerance(Decimal("-5.00"), day, Decimal("-2.50"), day)
    assert not _within_match_tolerance(Decimal("-5.00"), day, Decimal("-2.49"), day)
    assert _within_match_tolerance(Decimal("-5.00"), day, Decimal("-15.00"), day)
    assert not _within_match_tolerance(Decimal("-5.00"), day, Decimal("-15.01"), day)
    assert _within_match_tolerance(Decimal("-40.00"), day, Decimal("-40.00"), week)
    assert not _within_match_tolerance(Decimal("-40.00"), day, Decimal("-40.00"), eight)


def test_five_dollars_does_not_match_one_cent(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _freeze(monkeypatch)
    headers = _admin_headers(client)
    account_id = _seed_account(db)
    day = (TODAY + timedelta(days=1)).isoformat()
    created = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Snack",
            "amount": "-5.00",
            "cadence": "monthly",
            "next_date": day,
        },
    )
    assert created.status_code == 200, created.text
    occurrence_id = _planned_id(db, created.json()["id"])
    with db.begin() as conn:
        bank_id = int(
            conn.execute(
                text(
                    """
                    INSERT INTO ledger_entries (
                        account_id, amount, occurred_on, posted_on, payee, status, source
                    )
                    VALUES (
                        :account_id, -0.01, :day, :day, 'PENNY', 'cleared', 'manual'
                    )
                    RETURNING id
                    """
                ),
                {"account_id": account_id, "day": day},
            ).scalar_one()
        )
    refused = client.post(
        "/api/scheduled/occurrences/match",
        headers=headers,
        json={"entry_id": occurrence_id, "bank_entry_id": bank_id},
    )
    assert refused.status_code == 409, refused.text
    assert _row(db, occurrence_id)["status"] == "planned"
    assert _row(db, occurrence_id)["amount"] == "-5.00"
    assert _row(db, bank_id)["status"] == "cleared"
