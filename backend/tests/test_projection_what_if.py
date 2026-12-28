"""Read-only what-if forecast. A December item moves 12/31 without writing rows."""

import re
from datetime import date
from decimal import Decimal

import jsonschema
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

import privacy_gate
from client import NmrHttpClient

TODAY = date(2026, 10, 27)
HORIZON = "2026-12-31"
ROW_TABLES = (
    "ledger_entries",
    "ledger_splits",
    "scheduled",
    "statements",
    "audit_log",
)


def _freeze_today(monkeypatch) -> None:
    frozen = lambda: TODAY
    monkeypatch.setattr("app.domain.balance.business_today", frozen)
    monkeypatch.setattr("app.domain.scheduled.business_today", frozen)
    monkeypatch.setattr("app.domain.projection.business_today", frozen)


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _seed_account(engine: Engine, ending: str = "10000.00") -> int:
    with engine.begin() as conn:
        account_id = conn.execute(
            text(
                """
                INSERT INTO accounts (name, type, active)
                VALUES ('Checking', 'checking', true)
                RETURNING id
                """
            )
        ).scalar_one()
        for username in ("admin", "automation"):
            user_id = conn.execute(
                text("SELECT id FROM users WHERE username = :username"),
                {"username": username},
            ).scalar_one()
            conn.execute(
                text(
                    "INSERT INTO user_accounts (user_id, account_id) VALUES (:user_id, :account_id)"
                ),
                {"user_id": user_id, "account_id": account_id},
            )
        conn.execute(
            text(
                """
                INSERT INTO statements (account_id, period_end, ending_balance)
                VALUES (:account_id, '2026-09-30', :ending)
                """
            ),
            {"account_id": account_id, "ending": ending},
        )
    return int(account_id)


def _row_counts(engine: Engine) -> dict[str, int]:
    with engine.connect() as conn:
        return {
            table: int(conn.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar_one())
            for table in ROW_TABLES
        }


_EXACT_CENTS = re.compile(r"\d+\.\d{2}")


def _spoken_sentences(answer: str) -> list[str]:
    from app.domain.projection import spoken_sentences

    return spoken_sentences(answer)


def _assert_spoken_for_ai(answer: str, *payees: str) -> None:
    """The sentence the AI hears: ranges, no payee, at most two sentences."""
    assert _EXACT_CENTS.search(answer) is None
    for payee in payees:
        assert payee not in answer
    assert 1 <= len(_spoken_sentences(answer)) <= 2


def _planned_dates(engine: Engine, account_id: int) -> list[str]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT occurred_on
                FROM ledger_entries
                WHERE account_id = :account_id AND status = 'planned'
                ORDER BY occurred_on, id
                """
            ),
            {"account_id": account_id},
        ).scalars().all()
    return [row.isoformat() if hasattr(row, "isoformat") else str(row) for row in rows]


def test_sentence_cap_keeps_a_period_inside_a_name() -> None:
    """A period in a name is not a third sentence, and the cap still stops at two."""
    from app.domain.projection import _cap_sentences, spoken_sentences

    raw = (
        "Dr. Hire starts the change. "
        "The balance is in the 1000-5000 range. "
        "Drop this third sentence."
    )
    assert len(spoken_sentences(raw)) == 3
    capped = _cap_sentences(raw)
    assert spoken_sentences(capped)[0].startswith("Dr. Hire")
    assert len(spoken_sentences(capped)) == 2
    assert "third" not in capped


def _owner_client(client: TestClient) -> NmrHttpClient:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return NmrHttpClient(http=client, token=token)


def test_december_item_changes_year_end_what_if_without_writing(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    """A one-off hire on December 1 changes 12/31 and is spoken with the numbers.

    Scheduled materialization stops about 31 days out, so this date is past
    that horizon. The call must not insert ledger, scheduled, or audit rows.
    """
    _freeze_today(monkeypatch)
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    before = _row_counts(db)

    response = client.post(
        "/api/projection/what-if",
        headers=headers,
        json={
            "account_id": account_id,
            "horizon_date": HORIZON,
            "items": [
                {
                    "amount": "-4000.00",
                    "start": "2026-12-01",
                    "cadence": "once",
                    "payee": "Dr. Hire",
                }
            ],
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert Decimal(body["baseline_projected"]) == Decimal("10000.00")
    assert Decimal(body["what_if_projected"]) == Decimal("6000.00")
    assert body["baseline_projected"] != body["what_if_projected"]
    assert body["low_point"]["date"] == "2026-12-01"
    assert Decimal(body["low_point"]["projected"]) == Decimal("6000.00")
    assert body["horizon_date"] == HORIZON
    answer = body["answer"]
    assert body["low_point"]["date"] in answer
    _assert_spoken_for_ai(answer, "Dr. Hire", "Hire")
    assert _row_counts(db) == before

    projection = client.get(
        "/api/projection",
        headers=headers,
        params={"account_id": account_id, "to": HORIZON},
    )
    assert projection.status_code == 200, projection.text
    assert Decimal(projection.json()["points"][-1]["projected"]) == Decimal("10000.00")
    assert _planned_dates(db, account_id) == []


def test_recurring_item_counts_december_past_materialization_horizon(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    """Monthly amounts keep going through the horizon, not the 31-day cap.

    From 2026-10-27 the 31-day materialize horizon stops before December, so
    December and January would be dropped if this reused that default horizon.
    """
    _freeze_today(monkeypatch)
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    before = _row_counts(db)

    response = client.post(
        "/api/projection/what-if",
        headers=headers,
        json={
            "account_id": account_id,
            "horizon_date": "2027-01-31",
            "items": [
                {
                    "amount": "-1000.00",
                    "start": "2026-11-01",
                    "cadence": "monthly",
                    "payee": "Hire",
                }
            ],
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert Decimal(body["baseline_projected"]) == Decimal("10000.00")
    assert Decimal(body["what_if_projected"]) == Decimal("7000.00")
    assert body["low_point"] == {"date": "2027-01-01", "projected": "7000.00"}
    assert "2027-01-01" in body["answer"]
    _assert_spoken_for_ai(body["answer"], "Hire")
    assert _row_counts(db) == before


def test_saved_december_schedule_is_in_what_if_memory_only(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    """A stored December bill is past materialization, so it is not a ledger row.

    GET /api/projection still shows that occurrence through the requested date,
    in memory only. The what-if baseline matches that series. The hire is extra.
    Row dates on the ledger stay the near-horizon November row.
    """
    _freeze_today(monkeypatch)
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    created = client.post(
        "/api/scheduled",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": "Rent",
            "amount": "-500.00",
            "cadence": "monthly",
            "day_of_month": 15,
        },
    )
    assert created.status_code == 200, created.text
    assert _planned_dates(db, account_id) == ["2026-11-15"]
    before = _row_counts(db)

    books = client.get(
        "/api/projection",
        headers=headers,
        params={"account_id": account_id, "to": HORIZON},
    )
    assert books.status_code == 200, books.text
    assert Decimal(books.json()["points"][-1]["projected"]) == Decimal("9000.00")

    response = client.post(
        "/api/projection/what-if",
        headers=headers,
        json={
            "account_id": account_id,
            "horizon_date": HORIZON,
            "items": [
                {
                    "amount": "-4000.00",
                    "start": "2026-12-01",
                    "cadence": "once",
                    "payee": "Hire",
                }
            ],
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert Decimal(body["baseline_projected"]) == Decimal("9000.00")
    assert Decimal(body["what_if_projected"]) == Decimal("5000.00")
    assert body["low_point"] == {"date": "2026-12-15", "projected": "5000.00"}
    assert "2026-12-15" in body["answer"]
    _assert_spoken_for_ai(body["answer"], "Hire", "Rent")
    assert _row_counts(db) == before
    assert _planned_dates(db, account_id) == ["2026-11-15"]


def test_forecast_what_if_tool_schema_and_call_match_http(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    from server import tool_definitions
    from tools import forecast_what_if

    _freeze_today(monkeypatch)
    account_id = _seed_account(db)
    tool = next(row for row in tool_definitions() if row.name == "forecast_what_if")
    schema = tool.inputSchema
    assert schema.get("type") == "object"
    assert set(schema.get("required") or []) >= {"account_id", "horizon_date", "items"}
    assert schema.get("properties")
    item_schema = schema["properties"]["items"]["items"]
    assert set(item_schema.get("required") or []) >= {"amount", "start"}
    assert item_schema["properties"]["cadence"]["enum"] == [
        "once",
        "weekly",
        "every_2_weeks",
        "monthly",
    ]
    payload = {
        "account_id": account_id,
        "horizon_date": HORIZON,
        "items": [
            {"amount": "-4000.00", "start": "2026-12-01", "cadence": "once", "payee": "Hire"}
        ],
    }
    jsonschema.validate(instance=payload, schema=schema)
    before = _row_counts(db)
    monkeypatch.setenv("NMR_SESSION_AUDIENCE", "owner")
    http = _owner_client(client)
    privacy_gate.bind_client(http)
    try:
        body = forecast_what_if(http, payload)
    finally:
        privacy_gate.bind_client(None)
    assert Decimal(body["what_if_projected"]) == Decimal("6000.00")
    assert Decimal(body["baseline_projected"]) == Decimal("10000.00")
    _assert_spoken_for_ai(body["answer"], "Hire")
    assert _row_counts(db) == before
    if tool.outputSchema is not None:
        jsonschema.validate(instance=body, schema=tool.outputSchema)
