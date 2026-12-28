"""NMR-269: record_statement is a document. available() is not overwritten."""

from datetime import date
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.auth.password import hash_password
from tests.test_budget_month_lifecycle import _freeze_business_today


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _seed_account(engine: Engine) -> int:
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
        admin_id = conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        conn.execute(
            text("INSERT INTO user_accounts (user_id, account_id) VALUES (:user_id, :account_id)"),
            {"user_id": admin_id, "account_id": account_id},
        )
    return account_id


def _record(client: TestClient, headers: dict[str, str], account_id: int) -> dict:
    response = client.post(
        "/api/statements",
        headers=headers,
        json={
            "account_id": account_id,
            "period_end": "2026-08-01",
            "ending_balance": "1000.00",
            "import_key": "demo-bank-checking-2026-08-stmt",
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def _recon(client: TestClient, headers: dict[str, str], account_id: int) -> dict:
    response = client.get(
        "/api/reconciliation",
        headers=headers,
        params={"account_id": account_id, "period_end": "2026-08-01"},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _post_statement(
    client: TestClient,
    headers: dict[str, str],
    account_id: int,
    period_end: str,
    ending_balance: str,
) -> dict:
    response = client.post(
        "/api/statements",
        headers=headers,
        json={
            "account_id": account_id,
            "period_end": period_end,
            "ending_balance": ending_balance,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def _post_cleared(
    client: TestClient,
    headers: dict[str, str],
    account_id: int,
    amount: str,
    occurred_on: str,
    payee: str,
    posted_on: str | None = None,
) -> None:
    payload: dict[str, str | int] = {
        "account_id": account_id,
        "amount": amount,
        "occurred_on": occurred_on,
        "payee": payee,
        "status": "cleared",
    }
    if posted_on is not None:
        payload["posted_on"] = posted_on
    created = client.post("/api/ledger", headers=headers, json=payload)
    assert created.status_code == 200, created.text


def _recon_on(
    client: TestClient, headers: dict[str, str], account_id: int, period_end: str
) -> dict:
    response = client.get(
        "/api/reconciliation",
        headers=headers,
        params={"account_id": account_id, "period_end": period_end},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _payees(rows: list[dict]) -> list[str]:
    return [row["payee"] for row in rows]


def test_rerecording_a_period_without_a_key_keeps_the_existing_key(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    first = _record(client, headers, account_id)
    assert first["import_key"] == "demo-bank-checking-2026-08-stmt"
    again = client.post(
        "/api/statements",
        headers=headers,
        json={
            "account_id": account_id,
            "period_end": "2026-08-01",
            "ending_balance": "1100.00",
        },
    )
    assert again.status_code == 200, again.text
    body = again.json()
    assert Decimal(str(body["ending_balance"])) == Decimal("1100.00")
    assert body["import_key"] == "demo-bank-checking-2026-08-stmt"


def test_cleared_row_inside_the_opening_statement_writes_no_gap_or_correction(
    client: TestClient, db: Engine
) -> None:
    """The opening ending is the balance. It does not assume the account opened at 0."""
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _post_cleared(client, headers, account_id, "2500.00", "2026-09-02", "Opening deposit", posted_on="2026-09-02")
    preview = client.post(
        "/api/statements/preview",
        headers=headers,
        json={"account_id": account_id, "period_end": "2026-09-30", "ending_balance": "4321.09"},
    )
    assert preview.status_code == 200, preview.text
    assert Decimal(preview.json()["gap"]) == Decimal("0")
    recorded = _post_statement(client, headers, account_id, "2026-09-30", "4321.09")
    assert Decimal(recorded["ending_balance"]) == Decimal("4321.09")
    cleared = client.get(
        "/api/ledger",
        headers=headers,
        params={"account_id": account_id, "status": "cleared", "limit": 50},
    ).json()["entries"]
    assert [row["payee"] for row in cleared] == ["Opening deposit"]
    body = _recon_on(client, headers, account_id, "2026-09-30")
    assert Decimal(str(body["available"])) == Decimal("4321.09")
    assert Decimal(str(body["gap"])) == Decimal("0")
    assert body["note"] is None
    assert "Opening deposit" in _payees(body["in_period_cleared"])
    assert "Bank balance correction" not in _payees(body["in_period_cleared"])


def test_opening_statement_no_rows_available_1000_gap_0(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    recorded = _record(client, headers, account_id)
    assert Decimal(str(recorded["ending_balance"])) == Decimal("1000.00")
    body = _recon(client, headers, account_id)
    assert Decimal(str(body["ending_balance"])) == Decimal("1000.00")
    assert Decimal(str(body["available"])) == Decimal("1000.00")
    assert Decimal(str(body["gap"])) == Decimal("0")
    balance = client.get(
        f"/api/accounts/{account_id}/balance",
        headers=headers,
        params={"as_of": "2026-08-01"},
    )
    assert Decimal(str(balance.json()["available"])) == Decimal("1000.00")
    assert body["unmatched_planned"] == []
    assert body["post_statement_cleared"] == []


def test_cleared_after_period_end_walks_recon_available_and_gap_stays_zero(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _record(client, headers, account_id)
    created = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "-50.00",
            "occurred_on": "2026-08-02",
            "payee": "Wawa",
            "status": "cleared",
        },
    )
    assert created.status_code == 200, created.text
    live = client.get(
        f"/api/accounts/{account_id}/balance",
        headers=headers,
        params={"as_of": "2026-08-15"},
    )
    assert Decimal(str(live.json()["available"])) == Decimal("950.00")
    body = _recon(client, headers, account_id)
    post_sum = sum(Decimal(str(row["amount"])) for row in body["post_statement_cleared"])
    assert post_sum == Decimal("-50.00")
    assert Decimal(str(body["available"])) == Decimal(str(body["ending_balance"])) + post_sum
    assert Decimal(str(body["available"])) == Decimal("950.00")
    assert Decimal(str(body["gap"])) == Decimal("0")
    assert body["note"] is None


def test_cleared_inside_statement_is_listed_and_not_added_again(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _record(client, headers, account_id)
    created = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "-50.00",
            "occurred_on": "2026-08-01",
            "payee": "Wawa",
            "status": "cleared",
        },
    )
    assert created.status_code == 200, created.text
    body = _recon(client, headers, account_id)
    assert Decimal(str(body["available"])) == Decimal("1000.00")
    assert Decimal(str(body["gap"])) == Decimal("0")
    assert body["note"] is None
    assert any(Decimal(str(row["amount"])) == Decimal("-50.00") for row in body["in_period_cleared"])
    assert "Bank balance correction" not in _payees(body["in_period_cleared"])
    assert body["post_statement_cleared"] == []
    live = client.get(
        f"/api/accounts/{account_id}/balance",
        headers=headers,
        params={"as_of": "2026-08-01"},
    )
    assert Decimal(str(live.json()["available"])) == Decimal("1000.00")


def test_statement_plus_post_statement_cleared_is_recon_available(
    client: TestClient, db: Engine
) -> None:
    """NMR-450: available is ending + cleared after period_end, not in-period lines.

    Prior ending -70.50 plus in-period cleared 262.51 equals the statement ending,
    so the ledger and the statement agree and gap stays 0.
    """
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    prior = client.post(
        "/api/statements",
        headers=headers,
        json={
            "account_id": account_id,
            "period_end": "2026-08-04",
            "ending_balance": "-70.50",
        },
    )
    assert prior.status_code == 200, prior.text
    rows = [
        ("-5.78", "2026-09-01", "cleared", "DigitalOcean"),
        ("-16.00", "2026-09-01", "cleared", "Bank fee"),
        ("284.29", "2026-09-03", "cleared", "Other in-statement"),
        ("-0.30", "2026-09-05", "cleared", "Plaid fee"),
        ("-12.00", "2026-09-10", "cleared", "Linear"),
        ("250.00", "2026-09-18", "cleared", "Demo transfer"),
        ("-150.00", "2026-09-20", "planned", "Demo software"),
    ]
    for amount, occurred_on, status, payee in rows:
        created = client.post(
            "/api/ledger",
            headers=headers,
            json={
                "account_id": account_id,
                "amount": amount,
                "occurred_on": occurred_on,
                "payee": payee,
                "status": status,
            },
        )
        assert created.status_code == 200, created.text
    current = client.post(
        "/api/statements",
        headers=headers,
        json={
            "account_id": account_id,
            "period_end": "2026-09-04",
            "ending_balance": "192.01",
        },
    )
    assert current.status_code == 200, current.text
    response = client.get(
        "/api/reconciliation",
        headers=headers,
        params={"account_id": account_id, "period_end": "2026-09-04"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    ending = Decimal(str(body["ending_balance"]))
    post_sum = sum((Decimal(str(row["amount"])) for row in body["post_statement_cleared"]), Decimal("0"))
    in_period_sum = sum((Decimal(str(row["amount"])) for row in body["in_period_cleared"]), Decimal("0"))
    assert ending == Decimal("192.01")
    assert post_sum == Decimal("237.70")
    assert in_period_sum == Decimal("262.51")
    assert Decimal(str(body["available"])) == ending + post_sum
    assert Decimal(str(body["available"])) == Decimal("429.71")
    assert Decimal(str(body["gap"])) == Decimal("0")
    assert body["note"] is None
    assert body["unmatched_planned"] == []
    live = client.get(
        f"/api/accounts/{account_id}/balance",
        headers=headers,
        params={"as_of": "2026-09-24"},
    )
    assert Decimal(str(live.json()["available"])) == Decimal("279.71")


def test_gap_is_traced_available_minus_ledger_when_in_period_cleared_is_missing(
    client: TestClient, db: Engine
) -> None:
    """Gap compares the statement trace to the prior statement plus cleared rows after it."""
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    recorded = client.post(
        "/api/statements",
        headers=headers,
        json={
            "account_id": account_id,
            "period_end": "2026-08-01",
            "ending_balance": "1000.00",
        },
    )
    assert recorded.status_code == 200, recorded.text
    preview = client.post(
        "/api/statements/preview",
        headers=headers,
        json={
            "account_id": account_id,
            "period_end": "2026-09-01",
            "ending_balance": "950.00",
        },
    )
    assert preview.status_code == 200, preview.text
    assert Decimal(preview.json()["gap"]) == Decimal("-50.00")
    recorded = client.post(
        "/api/statements",
        headers=headers,
        json={
            "account_id": account_id,
            "period_end": "2026-09-01",
            "ending_balance": "950.00",
        },
    )
    assert recorded.status_code == 200, recorded.text
    response = client.get(
        "/api/reconciliation",
        headers=headers,
        params={"account_id": account_id, "period_end": "2026-09-01"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert Decimal(str(body["available"])) == Decimal("950.00")
    assert _payees(body["in_period_cleared"]) == ["Bank balance correction"]
    assert Decimal(str(body["gap"])) == Decimal("0")
    duplicate = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "-50.00",
            "occurred_on": "2026-08-15",
            "payee": "Wawa",
            "status": "cleared",
        },
    )
    assert duplicate.status_code == 200, duplicate.text
    again = client.get(
        "/api/reconciliation",
        headers=headers,
        params={"account_id": account_id, "period_end": "2026-09-01"},
    )
    assert again.status_code == 200, again.text
    doubled = again.json()
    assert Decimal(str(doubled["available"])) == Decimal("950.00")
    assert Decimal(str(doubled["gap"])) == Decimal("50.00")


def test_replay_import_key_does_not_duplicate_statement(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    first = _record(client, headers, account_id)
    second = _record(client, headers, account_id)
    assert first["id"] == second["id"]
    with db.connect() as conn:
        count = conn.execute(
            text("SELECT COUNT(*) FROM statements WHERE account_id = :account_id"),
            {"account_id": account_id},
        ).scalar_one()
    assert count == 1


def test_statement_idor(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO users (username, email, password_hash, role, is_active)
                VALUES ('stranger', 'stranger@example.com', :password_hash, 'viewer', true)
                """
            ),
            {"password_hash": hash_password("StrangerPassword123!")},
        )
    stranger = {
        "Authorization": (
            "Bearer "
            + client.post(
                "/api/auth/login",
                json={"username": "stranger", "password": "StrangerPassword123!"},
            ).json()["access_token"]
        )
    }
    recorded = client.post(
        "/api/statements",
        headers=stranger,
        json={
            "account_id": account_id,
            "period_end": "2026-08-01",
            "ending_balance": "1000.00",
            "import_key": "stolen",
        },
    )
    assert recorded.status_code == 403
    listed = client.get(
        "/api/reconciliation",
        headers=stranger,
        params={"account_id": account_id, "period_end": "2026-08-01"},
    )
    assert listed.status_code == 403


def test_row_authorized_sept_30_posted_oct_1_lands_in_october(
    client: TestClient, db: Engine
) -> None:
    """A cleared row belongs to the period of its posted_on.

    Authorized 9/30 and posted 10/1 is October activity. A cleared row with
    no posted_on stays on occurred_on.
    """
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _post_statement(client, headers, account_id, "2026-09-30", "1000.00")
    _post_statement(client, headers, account_id, "2026-10-31", "950.00")
    _post_cleared(
        client,
        headers,
        account_id,
        "-50.00",
        "2026-09-30",
        "Posts in October",
        posted_on="2026-10-01",
    )
    _post_cleared(
        client,
        headers,
        account_id,
        "-20.00",
        "2026-09-12",
        "No post date",
    )
    september = _recon_on(client, headers, account_id, "2026-09-30")
    october = _recon_on(client, headers, account_id, "2026-10-31")
    assert "Posts in October" not in _payees(september["in_period_cleared"])
    assert "Posts in October" in _payees(september["post_statement_cleared"])
    assert "No post date" in _payees(september["in_period_cleared"])
    assert "No post date" not in _payees(september["post_statement_cleared"])
    assert "Posts in October" in _payees(october["in_period_cleared"])
    assert "Posts in October" not in _payees(october["post_statement_cleared"])
    assert "No post date" not in _payees(october["in_period_cleared"])


def test_reconciliation_of_posted_boundary_rows_ties_to_the_bank(
    client: TestClient, db: Engine
) -> None:
    """September's bank ending excludes rows posted in October.

    Prior 17712.92 plus the September post 4209.25 is the bank's 21922.17.
    The same amount authorized 9/30 and posted 10/1 is outside that close.
    Counting it inside September is the 26131.42 books figure. Gap stays 0
    when the statement is the bank number.
    """
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _post_statement(client, headers, account_id, "2026-08-31", "17712.92")
    _post_cleared(
        client,
        headers,
        account_id,
        "4209.25",
        "2026-09-15",
        "September deposit",
        posted_on="2026-09-15",
    )
    _post_cleared(
        client,
        headers,
        account_id,
        "4209.25",
        "2026-09-30",
        "Posts in October",
        posted_on="2026-10-01",
    )
    _post_statement(client, headers, account_id, "2026-09-30", "21922.17")
    body = _recon_on(client, headers, account_id, "2026-09-30")
    in_period = sum(
        (Decimal(str(row["amount"])) for row in body["in_period_cleared"]),
        Decimal("0"),
    )
    post = sum(
        (Decimal(str(row["amount"])) for row in body["post_statement_cleared"]),
        Decimal("0"),
    )
    ending = Decimal(str(body["ending_balance"]))
    assert ending == Decimal("21922.17")
    assert _payees(body["in_period_cleared"]) == ["September deposit"]
    assert _payees(body["post_statement_cleared"]) == ["Posts in October"]
    assert in_period == Decimal("4209.25")
    assert post == Decimal("4209.25")
    assert Decimal("17712.92") + in_period == ending
    assert Decimal(str(body["available"])) == ending + post
    assert Decimal(str(body["available"])) == Decimal("26131.42")
    assert Decimal(str(body["gap"])) == Decimal("0")
    assert body["note"] is None


def test_reconciliation_reports_gap_when_ending_includes_later_posted_rows(
    client: TestClient, db: Engine
) -> None:
    """A statement ending that swallowed October posts does not tie.

    26131.42 is prior plus both deposits. Only 4209.25 posted in September,
    so the gap is the 4209.25 that posted on 10/1.
    """
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _post_statement(client, headers, account_id, "2026-08-31", "17712.92")
    _post_cleared(
        client,
        headers,
        account_id,
        "4209.25",
        "2026-09-15",
        "September deposit",
        posted_on="2026-09-15",
    )
    _post_cleared(
        client,
        headers,
        account_id,
        "4209.25",
        "2026-09-30",
        "Posts in October",
        posted_on="2026-10-01",
    )
    preview = client.post(
        "/api/statements/preview",
        headers=headers,
        json={"account_id": account_id, "period_end": "2026-09-30", "ending_balance": "26131.42"},
    )
    assert preview.status_code == 200, preview.text
    assert Decimal(preview.json()["gap"]) == Decimal("4209.25")
    _post_statement(client, headers, account_id, "2026-09-30", "26131.42")
    body = _recon_on(client, headers, account_id, "2026-09-30")
    assert "Posts in October" not in _payees(body["in_period_cleared"])
    assert "Posts in October" in _payees(body["post_statement_cleared"])
    assert "Bank balance correction" in _payees(body["in_period_cleared"])
    assert Decimal(str(body["gap"])) == Decimal("0")


def _statement_keys(engine: Engine, account_id: int) -> list[tuple[str, str | None]]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT period_end, import_key
                FROM statements
                WHERE account_id = :account_id
                ORDER BY period_end, id
                """
            ),
            {"account_id": account_id},
        ).mappings().all()
    return [(row["period_end"].isoformat(), row["import_key"]) for row in rows]


def _statement_count(engine: Engine, account_id: int) -> int:
    with engine.connect() as conn:
        return int(
            conn.execute(
                text("SELECT COUNT(*) FROM statements WHERE account_id = :account_id"),
                {"account_id": account_id},
            ).scalar_one()
        )


def test_preview_explains_a_25_gap_without_writing_the_statement(
    client: TestClient, db: Engine
) -> None:
    """A $25 statement gap is explained before anything is recorded.

    The preview lists the processing row that could close it and flags a
    same-day pair. It does not insert or overwrite a statement.
    """
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _post_statement(client, headers, account_id, "2026-07-31", "180.00")
    deposit = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "25.00",
            "occurred_on": "2026-08-10",
            "payee": "Demo deposit",
            "status": "planned",
            "processing": True,
        },
    )
    assert deposit.status_code == 200, deposit.text
    first = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "-10.00",
            "occurred_on": "2026-08-12",
            "payee": "Demo groceries",
            "status": "planned",
        },
    )
    second = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "-10.00",
            "occurred_on": "2026-08-12",
            "payee": "Demo groceries again",
            "status": "planned",
        },
    )
    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    before = _statement_count(db, account_id)

    response = client.post(
        "/api/statements/preview",
        headers=headers,
        json={
            "account_id": account_id,
            "period_end": "2026-08-31",
            "ending_balance": "205.00",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert Decimal(str(body["ending_balance"])) == Decimal("205.00")
    assert Decimal(str(body["available"])) == Decimal("205.00")
    assert Decimal(str(body["gap"])) == Decimal("25.00")
    assert body["note"] is not None
    planned = body["unmatched_planned"]
    demo_deposit = next(row for row in planned if row["payee"] == "Demo deposit")
    assert demo_deposit["processing"] is True
    assert demo_deposit["status"] == "planned"
    pair_ids = {int(first.json()["entry"]["id"]), int(second.json()["entry"]["id"])}
    assert len(body["likely_duplicates"]) == 1
    duplicate = body["likely_duplicates"][0]
    assert {int(duplicate["id_a"]), int(duplicate["id_b"])} == pair_ids
    assert Decimal(str(duplicate["amount"])) == Decimal("-10.00")

    assert _statement_count(db, account_id) == before == 1
    stored = _recon_on(client, headers, account_id, "2026-07-31")
    assert Decimal(str(stored["ending_balance"])) == Decimal("180.00")
    missing = client.get(
        "/api/reconciliation",
        headers=headers,
        params={"account_id": account_id, "period_end": "2026-08-31"},
    )
    assert missing.status_code == 404


def test_matched_statement_adds_no_row_and_a_real_gap_is_one_correction(
    client: TestClient, db: Engine
) -> None:
    """A later cleared row must not inflate the gap. A real gap is one undoable row."""
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _post_statement(client, headers, account_id, "2026-08-31", "4000.00")
    _post_cleared(client, headers, account_id, "321.09", "2026-09-15", "Rent share", posted_on="2026-09-15")
    _post_cleared(client, headers, account_id, "1500.00", "2026-10-02", "Later deposit", posted_on="2026-10-02")
    before = client.get(
        "/api/ledger",
        headers=headers,
        params={"account_id": account_id, "status": "cleared", "limit": 50},
    ).json()["entries"]
    preview = client.post(
        "/api/statements/preview",
        headers=headers,
        json={"account_id": account_id, "period_end": "2026-09-30", "ending_balance": "4321.09"},
    )
    assert preview.status_code == 200, preview.text
    assert Decimal(preview.json()["gap"]) == Decimal("0.00")
    _post_statement(client, headers, account_id, "2026-09-30", "4321.09")
    after = client.get(
        "/api/ledger",
        headers=headers,
        params={"account_id": account_id, "status": "cleared", "limit": 50},
    ).json()["entries"]
    assert len(after) == len(before)
    assert "Bank balance correction" not in {row["payee"] for row in after}

    gap_preview = client.post(
        "/api/statements/preview",
        headers=headers,
        json={"account_id": account_id, "period_end": "2026-10-31", "ending_balance": "6000.00"},
    )
    assert gap_preview.status_code == 200, gap_preview.text
    # 6000.00 - 4321.09 prior - 1500.00 posted on 10/02 = 178.91
    assert Decimal(gap_preview.json()["gap"]) == Decimal("178.91")
    recorded = _post_statement(client, headers, account_id, "2026-10-31", "6000.00")
    assert Decimal(recorded["ending_balance"]) == Decimal("6000.00")
    cleared = client.get(
        "/api/ledger",
        headers=headers,
        params={"account_id": account_id, "status": "cleared", "limit": 50},
    ).json()["entries"]
    corrections = [row for row in cleared if row["payee"] == "Bank balance correction"]
    assert len(corrections) == 1
    assert Decimal(corrections[0]["amount"]) == Decimal("178.91")
    again = _post_statement(client, headers, account_id, "2026-10-31", "6000.00")
    assert Decimal(again["ending_balance"]) == Decimal("6000.00")
    cleared_again = client.get(
        "/api/ledger",
        headers=headers,
        params={"account_id": account_id, "status": "cleared", "limit": 50},
    ).json()["entries"]
    assert len([row for row in cleared_again if row["payee"] == "Bank balance correction"]) == 1
    entry_id = corrections[0]["id"]
    undone = client.post(f"/api/ledger/{entry_id}/undo-correction", headers=headers)
    assert undone.status_code == 200, undone.text
    assert undone.json()["entry"]["status"] == "skipped"
    cleared_after = client.get(
        "/api/ledger",
        headers=headers,
        params={"account_id": account_id, "status": "cleared", "limit": 50},
    ).json()["entries"]
    assert all(row["payee"] != "Bank balance correction" for row in cleared_after)
    with db.connect() as conn:
        audit = conn.execute(
            text(
                """
                SELECT action, entity, entity_id
                FROM audit_log
                WHERE entity = 'ledger_entry' AND entity_id = :entry_id
                ORDER BY id
                """
            ),
            {"entry_id": entry_id},
        ).mappings().all()
    assert any(
        row["action"] == "undo_correction" and row["entity"] == "ledger_entry" for row in audit
    )


def test_statement_preview_accepts_commas_and_explains_a_bad_balance(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    preview = client.post(
        "/api/statements/preview",
        headers=headers,
        json={"account_id": account_id, "period_end": "2026-09-30", "ending_balance": "2,531.51"},
    )
    assert preview.status_code == 200, preview.text
    assert Decimal(preview.json()["ending_balance"]) == Decimal("2531.51")
    rejected = client.post(
        "/api/statements/preview",
        headers=headers,
        json={"account_id": account_id, "period_end": "2026-09-30", "ending_balance": "nope"},
    )
    assert rejected.status_code == 422, rejected.text
    assert "2,531.51" in rejected.text


def _set_opening(
    client: TestClient,
    headers: dict[str, str],
    account_id: int,
    amount: str,
    as_of: str,
) -> None:
    response = client.patch(
        f"/api/accounts/{account_id}",
        headers=headers,
        json={"opening_balance": amount, "opening_as_of": as_of},
    )
    assert response.status_code == 200, response.text


def _corrections(client: TestClient, headers: dict[str, str], account_id: int) -> list[dict]:
    cleared = client.get(
        "/api/ledger",
        headers=headers,
        params={"account_id": account_id, "status": "cleared", "limit": 50},
    ).json()["entries"]
    return [row for row in cleared if row["payee"] == "Bank balance correction"]


def test_first_statement_matches_opening_plus_cleared_rows_after_the_as_of_date(
    client: TestClient, db: Engine
) -> None:
    """Opening 1000.00 plus a later cleared -50.00 is a 950.00 statement. Gap stays 0.

    A cleared row on or before the as-of date is already inside the opening.
    It is not part of this statement's cleared rows.
    """
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _set_opening(client, headers, account_id, "1000.00", "2026-09-01")
    _post_cleared(client, headers, account_id, "200.00", "2026-08-15", "Already inside", posted_on="2026-08-15")
    _post_cleared(client, headers, account_id, "-50.00", "2026-09-02", "Coffee", posted_on="2026-09-02")
    preview = client.post(
        "/api/statements/preview",
        headers=headers,
        json={"account_id": account_id, "period_end": "2026-09-30", "ending_balance": "950.00"},
    )
    assert preview.status_code == 200, preview.text
    assert Decimal(preview.json()["gap"]) == Decimal("0")
    assert _payees(preview.json()["in_period_cleared"]) == ["Coffee"]
    _post_statement(client, headers, account_id, "2026-09-30", "950.00")
    assert _corrections(client, headers, account_id) == []
    body = _recon_on(client, headers, account_id, "2026-09-30")
    assert Decimal(str(body["gap"])) == Decimal("0")
    assert _payees(body["in_period_cleared"]) == ["Coffee"]


def test_first_statement_gap_from_opening_is_one_replayed_correction(
    client: TestClient, db: Engine
) -> None:
    """Opening 1000.00 plus cleared 2500.00 against 4321.09 is one 821.09 correction.

    Recording that statement again adds nothing. A changed ending writes the
    delta. Undoing that delta and recording again puts it back. The statement
    row stays one per period_end.
    """
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _set_opening(client, headers, account_id, "1000.00", "2026-09-01")
    _post_cleared(client, headers, account_id, "2500.00", "2026-09-15", "Deposit", posted_on="2026-09-15")
    preview = client.post(
        "/api/statements/preview",
        headers=headers,
        json={"account_id": account_id, "period_end": "2026-09-30", "ending_balance": "4321.09"},
    )
    assert preview.status_code == 200, preview.text
    assert Decimal(preview.json()["gap"]) == Decimal("821.09")
    _post_statement(client, headers, account_id, "2026-09-30", "4321.09")
    corrections = _corrections(client, headers, account_id)
    assert len(corrections) == 1
    assert Decimal(corrections[0]["amount"]) == Decimal("821.09")
    _post_statement(client, headers, account_id, "2026-09-30", "4321.09")
    assert len(_corrections(client, headers, account_id)) == 1
    assert _statement_keys(db, account_id) == [
        ("2026-09-01", "opening"),
        ("2026-09-30", None),
    ]

    changed = client.post(
        "/api/statements/preview",
        headers=headers,
        json={"account_id": account_id, "period_end": "2026-09-30", "ending_balance": "4400.00"},
    )
    assert changed.status_code == 200, changed.text
    assert Decimal(changed.json()["gap"]) == Decimal("78.91")
    _post_statement(client, headers, account_id, "2026-09-30", "4400.00")
    amounts = {Decimal(row["amount"]) for row in _corrections(client, headers, account_id)}
    assert amounts == {Decimal("821.09"), Decimal("78.91")}
    assert _statement_keys(db, account_id) == [
        ("2026-09-01", "opening"),
        ("2026-09-30", None),
    ]

    delta = next(
        row for row in _corrections(client, headers, account_id) if Decimal(row["amount"]) == Decimal("78.91")
    )
    undone = client.post(f"/api/ledger/{delta['id']}/undo-correction", headers=headers)
    assert undone.status_code == 200, undone.text
    assert undone.json()["entry"]["status"] == "skipped"
    assert {Decimal(row["amount"]) for row in _corrections(client, headers, account_id)} == {Decimal("821.09")}
    _post_statement(client, headers, account_id, "2026-09-30", "4400.00")
    assert {Decimal(row["amount"]) for row in _corrections(client, headers, account_id)} == {
        Decimal("821.09"),
        Decimal("78.91"),
    }
    assert _statement_keys(db, account_id) == [
        ("2026-09-01", "opening"),
        ("2026-09-30", None),
    ]


def test_cleared_rows_on_or_before_the_opening_as_of_are_not_a_first_statement_gap(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _set_opening(client, headers, account_id, "1000.00", "2026-09-15")
    _post_cleared(client, headers, account_id, "400.00", "2026-09-01", "Already in opening", posted_on="2026-09-01")
    _post_cleared(client, headers, account_id, "100.00", "2026-09-15", "On the as-of date", posted_on="2026-09-15")
    preview = client.post(
        "/api/statements/preview",
        headers=headers,
        json={"account_id": account_id, "period_end": "2026-09-30", "ending_balance": "1000.00"},
    )
    assert preview.status_code == 200, preview.text
    assert Decimal(preview.json()["gap"]) == Decimal("0")
    assert preview.json()["in_period_cleared"] == []
    _post_statement(client, headers, account_id, "2026-09-30", "1000.00")
    assert _corrections(client, headers, account_id) == []


def test_later_statement_gap_ignores_the_opening_balance(client: TestClient, db: Engine) -> None:
    """A later statement still uses the prior ending. The opening is only the first anchor."""
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _set_opening(client, headers, account_id, "1000.00", "2026-08-01")
    _post_statement(client, headers, account_id, "2026-08-31", "4000.00")
    _post_cleared(client, headers, account_id, "321.09", "2026-09-15", "Rent share", posted_on="2026-09-15")
    _post_cleared(client, headers, account_id, "1500.00", "2026-10-02", "Later deposit", posted_on="2026-10-02")
    _post_statement(client, headers, account_id, "2026-09-30", "4321.09")
    preview = client.post(
        "/api/statements/preview",
        headers=headers,
        json={"account_id": account_id, "period_end": "2026-10-31", "ending_balance": "6000.00"},
    )
    assert preview.status_code == 200, preview.text
    assert Decimal(preview.json()["gap"]) == Decimal("178.91")


def _correction_amounts(client: TestClient, headers: dict[str, str], account_id: int) -> list[Decimal]:
    return [Decimal(row["amount"]) for row in _corrections(client, headers, account_id)]


def test_opening_as_of_on_or_after_the_first_statement_is_rejected(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _set_opening(client, headers, account_id, "1000.00", "2026-09-01")
    recorded = client.post(
        "/api/statements",
        headers=headers,
        json={"account_id": account_id, "period_end": "2026-09-30", "ending_balance": "1000.00"},
    )
    assert recorded.status_code == 200, recorded.text
    before = _correction_amounts(client, headers, account_id)
    for as_of in ("2026-09-30", "2026-10-01"):
        rejected = client.patch(
            f"/api/accounts/{account_id}",
            headers=headers,
            json={"opening_balance": "1000.00", "opening_as_of": as_of},
        )
        assert rejected.status_code == 400, rejected.text
        assert rejected.json()["detail"] == (
            "Opening date must be before the first statement (2026-09-30)."
        )
    listed = client.get("/api/accounts", headers=headers)
    saved = next(row for row in listed.json()["accounts"] if row["id"] == account_id)
    assert saved["opening_as_of"] == "2026-09-01"
    assert saved["opening_balance"] == "1000.00"
    assert _correction_amounts(client, headers, account_id) == before
    assert _statement_keys(db, account_id) == [
        ("2026-09-01", "opening"),
        ("2026-09-30", None),
    ]


def test_first_statement_on_or_before_the_opening_as_of_is_rejected(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _set_opening(client, headers, account_id, "1000.00", "2026-09-15")
    for period_end in ("2026-09-15", "2026-09-01"):
        rejected = client.post(
            "/api/statements",
            headers=headers,
            json={
                "account_id": account_id,
                "period_end": period_end,
                "ending_balance": "5000.00",
            },
        )
        assert rejected.status_code == 400, rejected.text
        assert rejected.json()["detail"] == (
            "Statement date must be after the opening date (2026-09-15)."
        )
        preview = client.post(
            "/api/statements/preview",
            headers=headers,
            json={
                "account_id": account_id,
                "period_end": period_end,
                "ending_balance": "5000.00",
            },
        )
        assert preview.status_code == 400, preview.text
    assert _corrections(client, headers, account_id) == []
    assert _statement_keys(db, account_id) == [("2026-09-15", "opening")]
    accepted = client.post(
        "/api/statements",
        headers=headers,
        json={"account_id": account_id, "period_end": "2026-09-16", "ending_balance": "1000.00"},
    )
    assert accepted.status_code == 200, accepted.text
    assert _corrections(client, headers, account_id) == []


def test_editing_the_opening_replaces_the_first_statement_correction(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _set_opening(client, headers, account_id, "1000.00", "2026-09-01")
    _post_cleared(client, headers, account_id, "2500.00", "2026-09-15", "Deposit", posted_on="2026-09-15")
    recorded = client.post(
        "/api/statements",
        headers=headers,
        json={"account_id": account_id, "period_end": "2026-09-30", "ending_balance": "4321.09"},
    )
    assert recorded.status_code == 200, recorded.text
    assert _correction_amounts(client, headers, account_id) == [Decimal("821.09")]
    edited = client.patch(
        f"/api/accounts/{account_id}",
        headers=headers,
        json={"opening_balance": "2000.00", "opening_as_of": "2026-09-01"},
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["opening_balance"] == "2000.00"
    assert _correction_amounts(client, headers, account_id) == [Decimal("-178.91")]


def test_editing_the_opening_still_replaces_a_correction_of_the_same_amount(
    client: TestClient, db: Engine
) -> None:
    """178.91 makes a stale in-sum recompute equal the old 821.09 correction.

    That equal amount must not keep the old row. The replacement is 1642.18.
    """
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _set_opening(client, headers, account_id, "1000.00", "2026-09-01")
    recorded = client.post(
        "/api/statements",
        headers=headers,
        json={"account_id": account_id, "period_end": "2026-09-30", "ending_balance": "1821.09"},
    )
    assert recorded.status_code == 200, recorded.text
    assert _correction_amounts(client, headers, account_id) == [Decimal("821.09")]
    edited = client.patch(
        f"/api/accounts/{account_id}",
        headers=headers,
        json={"opening_balance": "178.91", "opening_as_of": "2026-09-01"},
    )
    assert edited.status_code == 200, edited.text
    assert _correction_amounts(client, headers, account_id) == [Decimal("1642.18")]


def test_clearing_the_opening_removes_the_first_statement_correction(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _set_opening(client, headers, account_id, "1000.00", "2026-09-01")
    recorded = client.post(
        "/api/statements",
        headers=headers,
        json={"account_id": account_id, "period_end": "2026-09-30", "ending_balance": "1821.09"},
    )
    assert recorded.status_code == 200, recorded.text
    assert _correction_amounts(client, headers, account_id) == [Decimal("821.09")]
    cleared = client.patch(
        f"/api/accounts/{account_id}",
        headers=headers,
        json={"opening_balance": None, "opening_as_of": None},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["opening_balance"] is None
    assert cleared.json()["opening_as_of"] is None
    assert _corrections(client, headers, account_id) == []
    assert _statement_keys(db, account_id) == [("2026-09-30", None)]


def test_first_statement_correction_stays_out_of_uncategorized_month_flow(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _freeze_business_today(monkeypatch, date(2026, 12, 14))
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _set_opening(client, headers, account_id, "1000.00", "2026-09-01")
    preview = client.post(
        "/api/statements/preview",
        headers=headers,
        json={"account_id": account_id, "period_end": "2026-09-30", "ending_balance": "900.00"},
    )
    assert preview.status_code == 200, preview.text
    assert Decimal(preview.json()["gap"]) == Decimal("-100.00")
    _post_statement(client, headers, account_id, "2026-09-30", "900.00")
    corrections = _corrections(client, headers, account_id)
    assert len(corrections) == 1
    assert Decimal(corrections[0]["amount"]) == Decimal("-100.00")
    month = client.get(
        "/api/envelopes",
        headers=headers,
        params={"account_id": account_id, "month": "2026-09"},
    )
    assert month.status_code == 200, month.text
    assert all(row["key"] != "uncategorized" for row in month.json()["flow_adjustments"])


def test_statement_gap_over_the_cap_is_rejected_and_writes_nothing(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    _post_statement(client, headers, account_id, "2026-08-01", "0.00")
    _post_cleared(client, headers, account_id, "-0.01", "2026-09-15", "Penny")
    rejected = client.post(
        "/api/statements",
        headers=headers,
        json={"account_id": account_id, "period_end": "2026-09-30", "ending_balance": "1000000.00"},
    )
    assert rejected.status_code == 400, rejected.text
    assert rejected.json()["detail"] == "Amount must be at most 1,000,000.00."
    with db.connect() as conn:
        stored = conn.execute(
            text("SELECT count(*) FROM statements WHERE account_id = :account_id"),
            {"account_id": account_id},
        ).scalar_one()
        corrections = conn.execute(
            text(
                """
                SELECT count(*)
                FROM ledger_entries
                WHERE account_id = :account_id AND payee = 'Bank balance correction'
                """
            ),
            {"account_id": account_id},
        ).scalar_one()
    assert stored == 1
    assert corrections == 0
