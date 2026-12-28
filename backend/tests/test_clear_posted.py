"""NMR-541: only an owner password session can clear a posted line."""

import json

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.auth.owner_write import OWNER_WRITE_REFUSAL
from client import NmrHttpClient
from tools import list_transactions

PASSWORD = "EditorPassword123!"
APP_REFUSAL = {
    "status": 403,
    "code": "ACCESS_DENIED",
    "detail": "Use the NMR app to clear posted lines.",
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


def _user(client: TestClient, username: str, role: str, account_ids: list[int]) -> dict[str, str]:
    created = client.post(
        "/api/admin/users",
        headers=_admin_headers(client),
        json={
            "username": username,
            "email": f"{username}@example.com",
            "password": PASSWORD,
            "role": role,
            "account_ids": account_ids,
        },
    )
    assert created.status_code == 200, created.text
    token = client.post(
        "/api/auth/login",
        json={"username": username, "password": PASSWORD},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _louis(client: TestClient) -> dict[str, str]:
    headers = _user(client, "louis", "editor", [11, 12])
    user_id = client.get("/api/auth/me", headers=headers).json()["id"]
    issued = client.post(
        f"/api/admin/users/{user_id}/agent-credential",
        headers=_admin_headers(client),
    )
    assert issued.status_code == 200, issued.text
    authed = client.post("/api/agent/auth", json={"agent_secret": issued.json()["agent_secret"]})
    assert authed.status_code == 200, authed.text
    return {"Authorization": f"Bearer {authed.json()['access_token']}"}


def _owner(client: TestClient) -> dict[str, str]:
    return _user(client, "owner", "owner", [11, 12])


def _processing(
    client: TestClient,
    headers: dict[str, str],
    *,
    account_id: int = 12,
    amount: str = "-18.40",
    payee: str = "Demo Market",
    occurred_on: str = "2026-09-02",
) -> int:
    created = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": amount,
            "occurred_on": occurred_on,
            "payee": payee,
            "status": "planned",
            "processing": True,
        },
    )
    assert created.status_code == 200, created.text
    return int(created.json()["entry"]["id"])


def _row(client: TestClient, headers: dict[str, str], entry_id: int) -> dict:
    response = client.get(f"/api/ledger/{entry_id}", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def _clear(client: TestClient, headers: dict[str, str], items: list, account_id: int = 12):
    return client.post(
        "/api/ledger/clear-posted",
        headers=headers,
        json={"account_id": account_id, "items": items},
    )


def test_owner_exact_posted_match_returns_the_ledger_id(client: TestClient, db: Engine) -> None:
    _seed_household(db)
    headers = _owner(client)
    entry_id = _processing(client, headers)
    response = _clear(
        client,
        headers,
        [{"date": "2026-09-02", "amount": "-18.40", "payee": "Demo Market", "status": "posted"}],
    )
    assert response.status_code == 200, response.text
    assert response.json()["results"] == [
        {
            "date": "2026-09-02",
            "amount": "-18.40",
            "payee": "Demo Market",
            "status": "posted",
            "code": "cleared",
            "entry_id": entry_id,
        }
    ]
    saved = _row(client, headers, entry_id)
    assert saved["status"] == "cleared"
    assert saved["processing"] is False
    assert saved["posted_on"] == "2026-09-02"


def test_owner_mismatch_ambiguous_and_no_match_stay_distinct(client: TestClient, db: Engine) -> None:
    _seed_household(db)
    headers = _owner(client)
    mismatch_id = _processing(client, headers, amount="-18.40")
    mismatch = _clear(
        client,
        headers,
        [{"date": "2026-09-02", "amount": "-18.41", "payee": "Demo Market", "status": "posted"}],
    )
    assert mismatch.status_code == 200, mismatch.text
    assert mismatch.json()["results"][0]["code"] == "amount_mismatch"
    assert _row(client, headers, mismatch_id)["status"] == "planned"

    first = _processing(client, headers, amount="-3.00", payee="Demo Pair")
    second = _processing(client, headers, amount="-3.00", payee="Demo Pair")
    ambiguous = _clear(
        client,
        headers,
        [{"date": "2026-09-02", "amount": "-3.00", "payee": "Demo Pair", "status": "posted"}],
    )
    assert ambiguous.json()["results"][0]["code"] == "ambiguous"
    assert _row(client, headers, first)["status"] == "planned"
    assert _row(client, headers, second)["status"] == "planned"

    pending = _clear(
        client,
        headers,
        [
            {"date": "2026-09-02", "amount": "-4.00", "payee": "Demo Cafe", "status": "pending"},
            {"date": "2026-09-02", "amount": "-9.00", "payee": "Missing Shop", "status": "posted"},
        ],
    )
    assert [row["code"] for row in pending.json()["results"]] == ["pending", "no_match"]


def test_owner_clear_posted_accepts_more_than_25_items(client: TestClient, db: Engine) -> None:
    _seed_household(db)
    headers = _owner(client)
    items = [
        {"date": "2026-09-02", "amount": "-1.00", "payee": "Nope", "status": "posted"}
        for _ in range(26)
    ]
    response = _clear(client, headers, items)
    assert response.status_code == 200, response.text
    assert len(response.json()["results"]) == 26
    assert {row["code"] for row in response.json()["results"]} == {"no_match"}


def test_owner_line_without_date_or_amount_is_422(client: TestClient, db: Engine) -> None:
    _seed_household(db)
    headers = _owner(client)
    missing_date = _clear(
        client,
        headers,
        [{"amount": "-1.00", "payee": "Demo Market", "status": "posted"}],
    )
    missing_amount = _clear(
        client,
        headers,
        [{"date": "2026-09-02", "payee": "Demo Market", "status": "posted"}],
    )
    assert missing_date.status_code == 422, missing_date.text
    assert missing_amount.status_code == 422, missing_amount.text
    assert "Demo Market" not in missing_date.text
    assert "Demo Market" not in missing_amount.text


def _ledger_count(db: Engine) -> int:
    with db.connect() as conn:
        return int(conn.execute(text("SELECT COUNT(*) FROM ledger_entries")).scalar_one())


def _assert_agent_cannot_post_ledger(client: TestClient, db: Engine, headers: dict[str, str]) -> None:
    before = _ledger_count(db)
    refused = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": 12,
            "amount": "-18.40",
            "occurred_on": "2026-09-02",
            "payee": "Demo Market",
            "status": "planned",
            "processing": True,
        },
    )
    assert refused.status_code == 403, refused.text
    assert refused.json() == OWNER_WRITE_REFUSAL
    assert _ledger_count(db) == before


def test_every_masked_clear_posted_shape_is_the_same_refusal(client: TestClient, db: Engine) -> None:
    _seed_household(db)
    owner = _owner(client)
    headers = _louis(client)
    _assert_agent_cannot_post_ledger(client, db, headers)
    entry_id = _processing(client, owner)
    line = {"date": "2026-09-02", "amount": "-18.40", "payee": "Demo Market", "status": "posted"}
    shapes = [
        [],
        [line],
        [line for _ in range(25)],
        [line for _ in range(4000)],
        [{"id": entry_id}],
        [{"id": 2**30 + 7}],
        [{"amount": "-18.40"}],
    ]
    bodies = []
    raw = []
    for items in shapes:
        response = _clear(client, headers, items)
        assert response.status_code == 403, response.text
        bodies.append(response.json())
        raw.append(response.content)
    assert bodies == [APP_REFUSAL] * len(shapes)
    assert len(set(raw)) == 1
    saved = _row(client, owner, entry_id)
    assert saved["status"] == "planned"
    assert saved["processing"] is True
    assert saved["posted_on"] is None
    editor = _user(client, "ed", "editor", [12])
    viewer = _user(client, "viewer1", "viewer", [12])
    assert _clear(client, editor, [line]).content == raw[0]
    assert _clear(client, viewer, [line]).content == raw[0]


def test_masked_list_transactions_matches_the_http_list(client: TestClient, db: Engine) -> None:
    _seed_household(db)
    owner = _owner(client)
    headers = _louis(client)
    entry_id = _processing(client, owner)
    params = {"account_id": 12, "payee": "Demo"}
    before = _ledger_count(db)
    agent = NmrHttpClient(http=client, token=headers["Authorization"].removeprefix("Bearer "))
    assert list_transactions(agent, params) == agent.list_transactions(params)
    assert _ledger_count(db) == before
    owner_http = NmrHttpClient(http=client, token=owner["Authorization"].removeprefix("Bearer "))
    listed = list_transactions(owner_http, params)
    assert listed["entries"][0]["id"] == entry_id
    assert f"[ID: {entry_id}]" in json.dumps(listed)
