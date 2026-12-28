"""NMR-542: an owner password session stores a statement reconcile run.

The matcher does not change ledger rows. Every other session gets one closed refusal.
"""

import json

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.auth.owner_write import OWNER_WRITE_REFUSAL
from client import NmrHttpClient
from tools import reconcile_statement

PASSWORD = "EditorPassword123!"
APP_REFUSAL = {
    "status": 403,
    "code": "ACCESS_DENIED",
    "detail": "Use the NMR app to reconcile statements.",
}


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _seed_household(db: Engine) -> None:
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO accounts (id, name, type, active) VALUES
                    (11, 'Personal Savings', 'savings', true),
                    (12, 'Personal Checking', 'checking', true),
                    (13, 'Business Checking', 'checking', true)
                """
            )
        )
        conn.execute(
            text(
                """
                SELECT setval(
                    pg_get_serial_sequence('accounts', 'id'),
                    (SELECT MAX(id) FROM accounts)
                )
                """
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO statements (account_id, period_end, ending_balance)
                VALUES (12, '2026-09-30', 1000.00)
                """
            )
        )


def _owner(client: TestClient, db: Engine) -> dict[str, str]:
    created = client.post(
        "/api/admin/users",
        headers=_admin_headers(client),
        json={
            "username": "owner",
            "email": "owner@example.com",
            "password": PASSWORD,
            "role": "owner",
            "account_ids": [],
        },
    )
    assert created.status_code == 200, created.text
    user_id = created.json()["id"]
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO user_accounts (user_id, account_id)
                VALUES (:user_id, 11), (:user_id, 12)
                ON CONFLICT DO NOTHING
                """
            ),
            {"user_id": user_id},
        )
    token = client.post(
        "/api/auth/login",
        json={"username": "owner", "password": PASSWORD},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _louis(client: TestClient) -> dict[str, str]:
    created = client.post(
        "/api/admin/users",
        headers=_admin_headers(client),
        json={
            "username": "louis",
            "email": "louis@example.com",
            "password": PASSWORD,
            "role": "editor",
            "account_ids": [11, 12],
        },
    )
    assert created.status_code == 200, created.text
    token = client.post(
        "/api/auth/login",
        json={"username": "louis", "password": PASSWORD},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _cleared(
    client: TestClient,
    headers: dict[str, str],
    *,
    amount: str,
    payee: str,
    occurred_on: str,
) -> int:
    created = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": 12,
            "amount": amount,
            "occurred_on": occurred_on,
            "posted_on": occurred_on,
            "payee": payee,
            "status": "cleared",
        },
    )
    assert created.status_code == 200, created.text
    return int(created.json()["entry"]["id"])


def _counts(db: Engine) -> tuple[int, int]:
    with db.connect() as conn:
        ledger = int(conn.execute(text("SELECT COUNT(*) FROM ledger_entries")).scalar_one())
        statements = int(conn.execute(text("SELECT COUNT(*) FROM statements")).scalar_one())
    return ledger, statements


def _run_count(db: Engine) -> int:
    with db.connect() as conn:
        return int(conn.execute(text("SELECT COUNT(*) FROM statement_reconcile_runs")).scalar_one())


def _password_user(
    client: TestClient,
    db: Engine,
    username: str,
    role: str,
    account_ids: list[int],
) -> dict[str, str]:
    created = client.post(
        "/api/admin/users",
        headers=_admin_headers(client),
        json={
            "username": username,
            "email": f"{username}@example.com",
            "password": PASSWORD,
            "role": role,
            "account_ids": [],
        },
    )
    assert created.status_code == 200, created.text
    user_id = created.json()["id"]
    if account_ids:
        with db.begin() as conn:
            for account_id in account_ids:
                conn.execute(
                    text(
                        """
                        INSERT INTO user_accounts (user_id, account_id)
                        VALUES (:user_id, :account_id)
                        ON CONFLICT DO NOTHING
                        """
                    ),
                    {"user_id": user_id, "account_id": account_id},
                )
    token = client.post(
        "/api/auth/login",
        json={"username": username, "password": PASSWORD},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _agent_token(client: TestClient, headers: dict[str, str]) -> dict[str, str]:
    user_id = client.get("/api/auth/me", headers=headers).json()["id"]
    issued = client.post(
        f"/api/admin/users/{user_id}/agent-credential",
        headers=_admin_headers(client),
    )
    assert issued.status_code == 200, issued.text
    authed = client.post("/api/agent/auth", json={"agent_secret": issued.json()["agent_secret"]})
    assert authed.status_code == 200, authed.text
    return {"Authorization": f"Bearer {authed.json()['access_token']}"}


def _reconcile(client: TestClient, headers: dict[str, str], statement: str, **overrides):
    body = {
        "account_id": 12,
        "period_start": "2026-10-01",
        "period_end": "2026-10-31",
        "opening_balance": "1000.00",
        "closing_balance": "987.50",
        "statement": statement,
    }
    body.update(overrides)
    return client.post("/api/statements/reconcile", headers=headers, json=body)


def _louis_password(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "louis", "password": PASSWORD},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _refuse_ledger_post(client: TestClient, db: Engine, headers: dict[str, str]) -> None:
    """Account 13 stays refused, and a password editor cannot write accounts 11 or 12.

    The probe rows used for the password PATCH are removed before this returns.
    """
    before = _counts(db)
    refused = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": 13,
            "amount": "-12.50",
            "occurred_on": "2026-10-02",
            "posted_on": "2026-10-02",
            "payee": "Demo Market",
            "status": "cleared",
        },
    )
    assert refused.status_code == 403, refused.text
    assert refused.json() == OWNER_WRITE_REFUSAL

    password = _louis_password(client)
    probes: list[int] = []
    with db.begin() as conn:
        for account_id in (11, 12):
            entry_id = conn.execute(
                text(
                    """
                    INSERT INTO ledger_entries (account_id, amount, occurred_on, payee, status, source)
                    VALUES (:account_id, -1.00, '2026-10-02', 'Password Probe', 'planned', 'manual')
                    RETURNING id
                    """
                ),
                {"account_id": account_id},
            ).scalar_one()
            probes.append(int(entry_id))
    try:
        for account_id in (11, 12):
            posted = client.post(
                "/api/ledger",
                headers=password,
                json={
                    "account_id": account_id,
                    "amount": "-12.50",
                    "occurred_on": "2026-10-02",
                    "payee": "Demo Market",
                },
            )
            assert posted.status_code == 403, posted.text
            assert posted.json() == OWNER_WRITE_REFUSAL
        for entry_id in probes:
            patched = client.patch(
                f"/api/ledger/{entry_id}",
                headers=password,
                json={"payee": "Changed"},
            )
            assert patched.status_code == 403, patched.text
            assert patched.json() == OWNER_WRITE_REFUSAL
            with db.connect() as conn:
                payee = conn.execute(
                    text("SELECT payee FROM ledger_entries WHERE id = :id"),
                    {"id": entry_id},
                ).scalar_one()
            assert payee == "Password Probe"
    finally:
        with db.begin() as conn:
            for entry_id in probes:
                conn.execute(text("DELETE FROM ledger_entries WHERE id = :id"), {"id": entry_id})
    assert _counts(db) == before


def test_csv_statement_ties_opening_and_closing(client: TestClient, db: Engine) -> None:
    _seed_household(db)
    louis = _louis(client)
    _refuse_ledger_post(client, db, louis)
    owner = _owner(client, db)
    entry_id = _cleared(client, owner, amount="-12.50", payee="Demo Market", occurred_on="2026-10-02")
    before = _counts(db)
    response = _reconcile(
        client,
        owner,
        "date,amount,payee\n2026-10-02,-12.50,Demo Market\n",
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert _counts(db) == before
    assert body["matched_count"] == 1
    assert body["unmatched_statement"] == []
    assert body["unmatched_ledger"] == []
    assert body["opening"] == {"statement": "1000.00", "ledger": "1000.00", "ok": True}
    assert body["closing"] == {"statement": "987.50", "ledger": "987.50", "ok": True}
    assert entry_id > 0
    assert _run_count(db) == 1


def test_text_dump_reports_unmatched_on_both_sides(client: TestClient, db: Engine) -> None:
    _seed_household(db)
    louis = _louis(client)
    _refuse_ledger_post(client, db, louis)
    headers = _owner(client, db)
    _cleared(client, headers, amount="-12.50", payee="Demo Market", occurred_on="2026-10-02")
    cafe = _cleared(client, headers, amount="-3.00", payee="Demo Cafe", occurred_on="2026-10-04")
    statement = "\n".join(
        [
            "Beginning balance 1000.00",
            "10/02/2026 Demo Market -12.50",
            "10/06/2026 Demo Pay 500.00",
            "Ending balance 1,487.50",
        ]
    )
    response = _reconcile(client, headers, statement, closing_balance="1487.50")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["matched_count"] == 1
    assert body["unmatched_statement"] == [
        {"handle": "Line-1", "date": "2026-10-06", "amount": "500.00", "payee": "Demo Pay"}
    ]
    assert body["unmatched_ledger"] == [
        {
            "handle": "Ledger-1",
            "id": cafe,
            "date": "2026-10-04",
            "amount": "-3.00",
            "payee": "Demo Cafe",
            "status": "cleared",
        }
    ]
    assert body["opening"]["ok"] is True
    assert body["opening"]["ledger"] == "1000.00"
    assert body["closing"]["ledger"] == "984.50"
    assert body["closing"]["ok"] is False
    assert cafe > 0


def test_tied_ledger_rows_stay_unmatched(client: TestClient, db: Engine) -> None:
    _seed_household(db)
    _louis(client)
    headers = _owner(client, db)
    first = _cleared(client, headers, amount="-12.50", payee="Demo Market", occurred_on="2026-10-02")
    second = _cleared(client, headers, amount="-12.50", payee="Demo Market", occurred_on="2026-10-02")
    response = _reconcile(
        client,
        headers,
        "2026-10-02 Demo Market -12.50\n",
        closing_balance="975.00",
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["matched_count"] == 0
    assert body["unmatched_statement"] == [
        {"handle": "Line-1", "date": "2026-10-02", "amount": "-12.50", "payee": "Demo Market"}
    ]
    assert {row["id"] for row in body["unmatched_ledger"]} == {first, second}


def test_owner_without_the_account_is_access_denied(client: TestClient, db: Engine) -> None:
    _seed_household(db)
    headers = _owner(client, db)
    refused = _reconcile(client, headers, "date,amount,payee\n", account_id=13)
    assert refused.status_code == 403
    assert refused.json()["detail"] == "Access denied"
    assert _run_count(db) == 0


def test_saved_run_opens_by_handle(client: TestClient, db: Engine) -> None:
    _seed_household(db)
    owner = _owner(client, db)
    cafe = _cleared(client, owner, amount="-3.00", payee="Demo Cafe", occurred_on="2026-10-04")
    posted = _reconcile(
        client,
        owner,
        "10/06/2026 Demo Pay 500.00\n",
        closing_balance="1500.00",
    )
    assert posted.status_code == 200, posted.text
    opened = client.get(
        "/api/statements/reconcile-runs/latest",
        headers=owner,
        params={"account_id": 12},
    )
    assert opened.status_code == 200, opened.text
    body = opened.json()
    run_id = body["run_id"]
    by_handle = {row["handle"]: row for row in body["lines"]}
    assert by_handle["Line-1"]["payee"] == "Demo Pay"
    assert by_handle["Line-1"]["amount"] == "500.00"
    assert by_handle["Line-1"]["side"] == "statement"
    assert by_handle["Ledger-1"]["payee"] == "Demo Cafe"
    assert by_handle["Ledger-1"]["entry_id"] == cafe
    by_id = client.get(f"/api/statements/reconcile-runs/{run_id}", headers=owner)
    assert by_id.status_code == 200, by_id.text
    assert by_id.json()["lines"] == body["lines"]


def test_every_masked_reconcile_shape_is_the_same_refusal(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _seed_household(db)
    editor = _louis(client)
    viewer = _password_user(client, db, "viewer1", "viewer", [11, 12])
    agent = _agent_token(client, editor)
    owner = _owner(client, db)
    _cleared(client, owner, amount="-3.00", payee="Demo Cafe", occurred_on="2026-10-04")
    stored = _reconcile(client, owner, "10/06/2026 Demo Pay 500.00\n", closing_balance="1500.00")
    assert stored.status_code == 200, stored.text
    run_id = stored.json()["run_id"]
    before = _run_count(db)

    def explode(*_args, **_kwargs):
        raise AssertionError("reconcile read the ledger")

    monkeypatch.setattr("app.routers.statements.reconcile_statement", explode)
    monkeypatch.setattr("app.routers.statements.get_reconcile_run", explode)
    monkeypatch.setattr("app.routers.statements.latest_reconcile_run", explode)

    line = "10/06/2026 Demo Pay 500.00\n"
    shapes = [
        {"account_id": 12, "statement": line},
        {
            "account_id": 13,
            "period_start": "2026-10-01",
            "period_end": "2026-10-31",
            "opening_balance": "1e30",
            "closing_balance": "-1e30",
            "statement": line * 50,
        },
        {
            "account_id": 11,
            "period_start": "0001-01-01",
            "period_end": "not-a-date",
            "opening_balance": "1000.00",
            "closing_balance": "1000.00",
            "statement": "",
        },
        {},
    ]
    raw = []
    for headers in (editor, viewer, agent):
        for body in shapes:
            response = client.post("/api/statements/reconcile", headers=headers, json=body)
            assert response.status_code == 403, response.text
            assert response.json() == APP_REFUSAL
            raw.append(response.content)
        raw_body = client.post(
            "/api/statements/reconcile",
            headers={**headers, "content-type": "application/json"},
            content=b"not-json",
        )
        assert raw_body.status_code == 403, raw_body.text
        assert raw_body.json() == APP_REFUSAL
        raw.append(raw_body.content)
        for account_id in (11, 12, 13):
            latest = client.get(
                "/api/statements/reconcile-runs/latest",
                headers=headers,
                params={"account_id": account_id},
            )
            assert latest.status_code == 403, latest.text
            assert latest.json() == APP_REFUSAL
            raw.append(latest.content)
        by_id = client.get(f"/api/statements/reconcile-runs/{run_id}", headers=headers)
        missing = client.get("/api/statements/reconcile-runs/999999", headers=headers)
        assert by_id.json() == APP_REFUSAL
        assert missing.json() == APP_REFUSAL
        raw.extend((by_id.content, missing.content))
    assert len(set(raw)) == 1
    assert _run_count(db) == before


def test_owner_reconcile_requires_statement_write(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _seed_household(db)
    owner = _owner(client, db)
    monkeypatch.setattr(
        "app.auth.deps.STATEMENT_WRITERS",
        frozenset({"super_admin", "admin", "arch"}),
    )
    before = _run_count(db)
    response = _reconcile(client, owner, "date,amount,payee\n")
    assert response.status_code == 403, response.text
    assert response.json()["detail"] == "Insufficient permissions"
    assert _run_count(db) == before


def test_statement_line_cap_is_1000(client: TestClient, db: Engine) -> None:
    _seed_household(db)
    owner = _owner(client, db)
    one_thousand = "date,amount,payee\n" + "".join(
        f"2026-10-02,-1.00,Shop {index}\n" for index in range(1000)
    )
    accepted = _reconcile(client, owner, one_thousand, closing_balance="0.00")
    assert accepted.status_code == 200, accepted.text
    assert _run_count(db) == 1
    too_many = "date,amount,payee\n" + "".join(
        f"2026-10-02,-1.00,Shop {index}\n" for index in range(1001)
    )
    refused = _reconcile(client, owner, too_many, closing_balance="0.00")
    assert refused.status_code == 422, refused.text
    assert _run_count(db) == 1


def test_other_tenant_run_matches_a_missing_run(client: TestClient, db: Engine) -> None:
    _seed_household(db)
    owner = _owner(client, db)
    stored = _reconcile(client, owner, "date,amount,payee\n")
    assert stored.status_code == 200, stored.text
    run_id = stored.json()["run_id"]
    other = _password_user(client, db, "other", "owner", [11])
    foreign = client.get(f"/api/statements/reconcile-runs/{run_id}", headers=other)
    missing = client.get("/api/statements/reconcile-runs/999999", headers=other)
    assert foreign.status_code == 404, foreign.text
    assert missing.status_code == 404, missing.text
    assert foreign.content == missing.content
    assert foreign.json() == {"detail": "Reconcile run not found"}
    assert "Demo" not in foreign.text


def test_owner_bad_date_and_amount_are_422(client: TestClient, db: Engine) -> None:
    _seed_household(db)
    owner = _owner(client, db)
    before = _run_count(db)
    bad_date = _reconcile(client, owner, "date,amount,payee\n", period_end="2026-02-31")
    nonsense = _reconcile(client, owner, "date,amount,payee\n", period_start="nope")
    huge = _reconcile(client, owner, "date,amount,payee\n", opening_balance="1e30")
    ancient = _reconcile(client, owner, "date,amount,payee\n", period_start="0001-01-01")
    assert bad_date.status_code == 422, bad_date.text
    assert nonsense.status_code == 422, nonsense.text
    assert huge.status_code == 422, huge.text
    assert ancient.status_code == 422, ancient.text
    assert _run_count(db) == before


def test_mcp_masked_reconcile_is_the_closed_refusal(client: TestClient, db: Engine) -> None:
    _seed_household(db)
    editor = _louis(client)
    agent = _agent_token(client, editor)
    owner = _owner(client, db)
    _refuse_ledger_post(client, db, editor)
    _refuse_ledger_post(client, db, agent)
    _cleared(client, owner, amount="-12.50", payee="Demo Market", occurred_on="2026-10-02")
    payloads = [
        {
            "account_id": 12,
            "period_start": "2026-10-01",
            "period_end": "2026-10-31",
            "opening_balance": "1000.00",
            "closing_balance": "1487.50",
            "statement": "10/02/2026 Demo Market -12.50\n10/06/2026 Demo Pay 500.00\n",
        },
        {
            "account_id": 13,
            "period_start": "0001-01-01",
            "period_end": "2026-02-31",
            "opening_balance": "1e30",
            "closing_balance": "0",
            "statement": "Demo Pay 500.00",
        },
        {},
    ]
    seen = []
    for headers in (editor, agent):
        token = headers["Authorization"].removeprefix("Bearer ")
        http = NmrHttpClient(http=client, token=token)
        for payload in payloads:
            seen.append(reconcile_statement(http, payload))
    assert seen == [APP_REFUSAL] * len(seen)
    assert _run_count(db) == 0
    blob = json.dumps(seen)
    assert "Demo Pay" not in blob
    assert "500.00" not in blob
    assert "Demo Market" not in blob
