"""Review fixes for the month projection, apply, and envelope reads."""

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.domain.budget_math import month_budget
from tests.test_projection import _admin_headers, _seed_account

TODAY = date(2030, 1, 15)
_COUNT_TABLES = (
    "ledger_entries",
    "audit_log",
    "budget_months",
    "budget_envelopes",
    "budget_envelope_adjustments",
)


def _freeze(monkeypatch) -> None:
    for module in (
        "app.domain.projection.business_today",
        "app.domain.balance.business_today",
        "app.domain.budget_math.business_today",
        "app.domain.scheduled.business_today",
    ):
        monkeypatch.setattr(module, lambda: TODAY)


def _counts(db: Engine) -> dict[str, int]:
    with db.connect() as conn:
        return {
            table: int(conn.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar_one())
            for table in _COUNT_TABLES
        }


def _digest(db: Engine) -> str:
    """Row contents, so an UPDATE that keeps the same count still changes this."""
    with db.connect() as conn:
        return str(
            conn.execute(
                text(
                    """
                    SELECT md5(concat_ws('|',
                        (
                            SELECT COALESCE(string_agg(
                                id::text || ':' || COALESCE(opened_at::text, '')
                                    || ':' || history_imported::text
                                    || ':' || COALESCE(locked_at::text, ''),
                                '|' ORDER BY id
                            ), '')
                            FROM budget_months
                        ),
                        (
                            SELECT COALESCE(string_agg(
                                id::text || ':' || assigned::text,
                                '|' ORDER BY id
                            ), '')
                            FROM budget_envelopes
                        ),
                        (
                            SELECT COALESCE(string_agg(
                                id::text || ':' || amount::text || ':' || status
                                    || ':' || COALESCE(posted_on::text, ''),
                                '|' ORDER BY id
                            ), '')
                            FROM ledger_entries
                        ),
                        (
                            SELECT COALESCE(string_agg(
                                id::text || ':' || action || ':' || COALESCE(entity, '')
                                    || ':' || COALESCE(payload::text, ''),
                                '|' ORDER BY id
                            ), '')
                            FROM audit_log
                        )
                    ))
                    """
                )
            ).scalar_one()
        )


def test_month_projection_splits_history_processing_and_upcoming(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    """A whole month keeps paid days out of upcoming and returns processing."""
    _freeze(monkeypatch)
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, posted_on, payee, status, source,
                    import_key, client_id
                )
                VALUES
                    (:account_id, -40.00, '2030-01-02', '2030-01-02', 'Fictional Flats',
                     'cleared', 'manual', NULL, NULL),
                    (:account_id, -8.00, '2030-01-10', NULL, 'Sample Fuel',
                     'planned', 'import', 'demo-bank-2030-01-processing', 'demo-fuel'),
                    (:account_id, -15.00, '2030-01-20', NULL, 'Sample Power',
                     'planned', 'manual', NULL, NULL)
                """
            ),
            {"account_id": account_id},
        )
    before = _counts(db)
    before_digest = _digest(db)
    response = client.get(
        "/api/projection",
        headers=headers,
        params={"account_id": account_id, "from": "2030-01-01", "to": "2030-01-31"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    upcoming = [row["payee"] for row in body["upcoming"]]
    history = [row["payee"] for row in body["history"]]
    processing = [row["payee"] for row in body["processing"]]
    assert "Fictional Flats" not in upcoming
    assert "Fictional Flats" in history
    assert "Sample Fuel" not in upcoming
    assert processing == ["Sample Fuel"]
    assert "Sample Power" in upcoming
    assert all(row["date"] >= "2030-01-15" for row in body["upcoming"])
    assert _counts(db) == before
    assert _digest(db) == before_digest


def test_apply_dry_run_rejects_strings_and_numbers(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    for value in ("true", "false", 0, 1):
        response = client.post(
            "/api/projection/apply",
            headers=headers,
            json={"account_id": account_id, "dry_run": value},
        )
        assert response.status_code == 422, response.text
    accepted = client.post(
        "/api/projection/apply",
        headers=headers,
        json={"account_id": account_id, "dry_run": True},
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["dry_run"] is True


def test_apply_requires_a_preview_and_caps_the_window(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _freeze(monkeypatch)
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    before = _counts(db)
    year = client.post(
        "/api/projection/apply",
        headers=headers,
        json={"account_id": account_id, "dry_run": False, "to": "2031-01-15"},
    )
    assert year.status_code == 422, year.text
    bare = client.post(
        "/api/projection/apply",
        headers=headers,
        json={"account_id": account_id, "dry_run": False, "to": "2030-02-01"},
    )
    assert bare.status_code == 422, bare.text
    preview = client.post(
        "/api/projection/apply",
        headers=headers,
        json={"account_id": account_id, "dry_run": True, "to": "2030-02-01"},
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["dry_run"] is True
    assert preview.json()["preview_token"]
    assert _counts(db) == before
    written = client.post(
        "/api/projection/apply",
        headers=headers,
        json={
            "account_id": account_id,
            "dry_run": False,
            "to": "2030-02-01",
            "preview_token": preview.json()["preview_token"],
        },
    )
    assert written.status_code == 200, written.text
    assert written.json()["dry_run"] is False
    mismatched = client.post(
        "/api/projection/apply",
        headers=headers,
        json={
            "account_id": account_id,
            "dry_run": False,
            "to": (TODAY + timedelta(days=10)).isoformat(),
            "preview_token": preview.json()["preview_token"],
        },
    )
    assert mismatched.status_code == 422, mismatched.text
    past = client.post(
        "/api/projection/apply",
        headers=headers,
        json={"account_id": account_id, "dry_run": True, "to": "2029-12-01"},
    )
    assert past.status_code == 422, past.text


@pytest.mark.real_household_allow_list
def test_get_envelopes_does_not_backfill(client: TestClient, db: Engine, monkeypatch) -> None:
    _freeze(monkeypatch)
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    with db.begin() as conn:
        category_id = conn.execute(text("SELECT id FROM categories LIMIT 1")).scalar_one()
        month_id = conn.execute(
            text(
                """
                INSERT INTO budget_months (account_id, month, opened_at, history_imported)
                VALUES (:account_id, '2030-01-01', NULL, true)
                RETURNING id
                """
            ),
            {"account_id": account_id},
        ).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO budget_envelopes (budget_month_id, category_id, assigned)
                VALUES (:month_id, :category_id, 40.00)
                """
            ),
            {"month_id": month_id, "category_id": category_id},
        )
    before = _counts(db)
    before_digest = _digest(db)
    response = client.get(
        "/api/envelopes",
        headers=headers,
        params={"account_id": account_id, "month": "2030-01"},
    )
    assert response.status_code == 200, response.text
    assert _counts(db) == before
    assert _digest(db) == before_digest
    shown = {row["category"]: row["assigned"] for row in response.json()["envelopes"]}
    assert "40.00" in shown.values()
    monkeypatch.setenv("NMR_HOUSEHOLD_ACCOUNT_IDS", str(account_id))
    me = client.get("/api/auth/me", headers=headers)
    assert me.status_code == 200, me.text
    issued = client.post(
        f"/api/admin/users/{me.json()['id']}/agent-credential",
        headers=headers,
    )
    assert issued.status_code == 200, issued.text
    authed = client.post("/api/agent/auth", json={"agent_secret": issued.json()["agent_secret"]})
    assert authed.status_code == 200, authed.text
    agent = {"Authorization": f"Bearer {authed.json()['access_token']}"}
    after_credential = _counts(db)
    after_digest = _digest(db)
    agent_response = client.get(
        "/api/envelopes",
        headers=agent,
        params={"account_id": account_id, "month": "2030-01"},
    )
    assert agent_response.status_code == 200, agent_response.text
    assert _counts(db) == after_credential
    assert _digest(db) == after_digest
    agent_shown = {row["category"]: row["assigned"] for row in agent_response.json()["envelopes"]}
    assert agent_shown == shown
    with db.connect() as conn:
        user_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        stored = month_budget(conn, int(user_id), account_id, "2030-01", persist=True)
    stored_assigned = {row["category"]: row["assigned"] for row in stored["envelopes"]}
    assert shown == stored_assigned
    with db.connect() as conn:
        month = conn.execute(
            text(
                """
                SELECT opened_at, history_imported
                FROM budget_months
                WHERE account_id = :account_id AND month = '2030-01-01'
                """
            ),
            {"account_id": account_id},
        ).one()
    assert month.opened_at is None
    assert month.history_imported is True


def test_apply_preview_token_expires_and_rejects_a_different_preview(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    """The token lasts 15 minutes and only fits the preview it was minted for."""
    _freeze(monkeypatch)
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    clock = {"now": 1_800_000_000}

    monkeypatch.setattr("app.domain.projection.time.time", lambda: clock["now"])
    preview = client.post(
        "/api/projection/apply",
        headers=headers,
        json={"account_id": account_id, "dry_run": True, "to": "2030-02-01"},
    )
    assert preview.status_code == 200, preview.text
    token = preview.json()["preview_token"]
    parts = token.split(".")
    assert len(parts) == 3
    tampered = ".".join([parts[0], "0" * 64, parts[2]])
    mismatched = client.post(
        "/api/projection/apply",
        headers=headers,
        json={
            "account_id": account_id,
            "dry_run": False,
            "to": "2030-02-01",
            "preview_token": tampered,
        },
    )
    assert mismatched.status_code == 422, mismatched.text
    clock["now"] += 15 * 60 + 1
    stale = client.post(
        "/api/projection/apply",
        headers=headers,
        json={
            "account_id": account_id,
            "dry_run": False,
            "to": "2030-02-01",
            "preview_token": token,
        },
    )
    assert stale.status_code == 422, stale.text


def test_projection_today_follows_the_client_date_within_one_day(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    """A neighboring client date moves the history cut. A far date does not."""
    _freeze(monkeypatch)
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, posted_on, payee, status, source
                )
                VALUES (:account_id, -40.00, '2030-01-15', '2030-01-15', 'Cedar Rent', 'cleared', 'manual')
                """
            ),
            {"account_id": account_id},
        )
    params = {"account_id": account_id, "from": "2030-01-01", "to": "2030-01-31"}
    shifted = client.get("/api/projection", headers=headers, params={**params, "today": "2030-01-16"})
    assert shifted.status_code == 200, shifted.text
    shifted_body = shifted.json()
    assert shifted_body["today"] == "2030-01-16"
    assert "Cedar Rent" in [row["payee"] for row in shifted_body["history"]]
    assert "Cedar Rent" not in [row["payee"] for row in shifted_body["upcoming"]]
    far = client.get("/api/projection", headers=headers, params={**params, "today": "2030-03-01"})
    assert far.status_code == 200, far.text
    far_body = far.json()
    assert far_body["today"] == "2030-01-15"
    assert "Cedar Rent" in [row["payee"] for row in far_body["upcoming"]]


def test_morning_snapshot_does_not_write_legacy_assigned(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    """GET morning snapshot shows the legacy assigned figure and leaves the row alone."""
    _freeze(monkeypatch)
    monkeypatch.setattr("app.routers.morning_snapshot.business_today", lambda: TODAY)
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    with db.begin() as conn:
        category_id = conn.execute(text("SELECT id FROM categories LIMIT 1")).scalar_one()
        month_id = conn.execute(
            text(
                """
                INSERT INTO budget_months (account_id, month, opened_at, history_imported)
                VALUES (:account_id, '2030-01-01', NULL, true)
                RETURNING id
                """
            ),
            {"account_id": account_id},
        ).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO budget_envelopes (budget_month_id, category_id, assigned)
                VALUES (:month_id, :category_id, 40.00)
                """
            ),
            {"month_id": month_id, "category_id": category_id},
        )
    before = _digest(db)
    response = client.get(
        f"/api/accounts/{account_id}/morning-snapshot",
        headers=headers,
    )
    assert response.status_code == 200, response.text
    assert _digest(db) == before
    assigned = [row["assigned"] for row in response.json()["envelopes"]]
    assert "40.00" in assigned


def test_export_and_rebalance_read_the_budget_without_persisting(monkeypatch) -> None:
    from datetime import date
    from types import SimpleNamespace

    from app.domain import budget_guard, export

    calls: list[bool | str] = []

    def capture(*_args, **kwargs):
        calls.append(kwargs.get("persist", "missing"))
        return {"ready_to_assign": "0.00", "envelopes": []}

    monkeypatch.setattr(export, "month_budget", capture)
    monkeypatch.setattr(export, "_load_accounts", lambda *_a, **_k: [{"id": 7, "name": "Checking", "type": "checking"}])
    monkeypatch.setattr(
        export,
        "snapshot",
        lambda *_a, **_k: SimpleNamespace(available=0, projected=0, period_end=None, ending_balance=0),
    )
    export.build_books(None, 1, [7], date(2030, 6, 7))

    class _Conn:
        def execute(self, *_args, **_kwargs):
            class _Result:
                def scalar_one(self):
                    return 4

            return _Result()

    monkeypatch.setattr(budget_guard, "month_budget", capture)
    monkeypatch.setattr(budget_guard, "require_owned_account", lambda *_a, **_k: None)
    monkeypatch.setattr(budget_guard, "business_today", lambda: date(2030, 6, 7))
    monkeypatch.setattr(budget_guard, "_books_fingerprint", lambda *_a, **_k: "fp")
    monkeypatch.setattr(
        budget_guard,
        "_propose_moves",
        lambda *_a, **_k: {"floor": "0.00", "moves": [], "uncovered": []},
    )
    monkeypatch.setattr(
        budget_guard,
        "_load_proposal",
        lambda *_a, **_k: {
            "id": 4,
            "account_id": 7,
            "applied_at": None,
            "fingerprint": "fp",
            "payload": {"month": "2030-06", "moves": []},
        },
    )
    budget_guard.propose_rebalance(_Conn(), 1, 7, "2030-06")
    budget_guard.apply_rebalance(_Conn(), 1, 4)
    assert calls
    assert calls == [False, False, False, False]
