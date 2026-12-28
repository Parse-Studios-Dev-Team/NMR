"""NMR-271 / NMR-376: create checking/savings/cash. Household-scoped grant. No calibrate."""

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.auth.owner_write import OWNER_WRITE_REFUSAL
from app.auth.password import hash_password

PASSWORD = "HousePassword123!"


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _login(client: TestClient, username: str, password: str = PASSWORD) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": username, "password": password},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _insert_user(engine: Engine, username: str, role: str) -> int:
    with engine.begin() as conn:
        return conn.execute(
            text(
                """
                INSERT INTO users (username, email, password_hash, role, is_active)
                VALUES (:username, :email, :password_hash, :role, true)
                RETURNING id
                """
            ),
            {
                "username": username,
                "email": f"{username}@example.com",
                "password_hash": hash_password(PASSWORD),
                "role": role,
            },
        ).scalar_one()


def _link(engine: Engine, username: str, account_id: int) -> None:
    with engine.begin() as conn:
        user_id = conn.execute(
            text("SELECT id FROM users WHERE username = :username"),
            {"username": username},
        ).scalar_one()
        conn.execute(
            text("INSERT INTO user_accounts (user_id, account_id) VALUES (:user_id, :account_id)"),
            {"user_id": user_id, "account_id": account_id},
        )


def _seed_household_account(engine: Engine, usernames: list[str]) -> int:
    with engine.begin() as conn:
        account_id = conn.execute(
            text(
                """
                INSERT INTO accounts (name, type, active)
                VALUES ('Household Checking', 'checking', true)
                RETURNING id
                """
            )
        ).scalar_one()
    for username in usernames:
        _link(engine, username, account_id)
    return account_id


def _account_ids(client: TestClient, headers: dict[str, str]) -> list[int]:
    listed = client.get("/api/accounts", headers=headers)
    assert listed.status_code == 200, listed.text
    return [row["id"] for row in listed.json()["accounts"]]


def _granted_usernames(engine: Engine, account_id: int) -> set[str]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                """
                SELECT u.username
                FROM user_accounts ua
                INNER JOIN users u ON u.id = ua.user_id
                WHERE ua.account_id = :account_id
                """
            ),
            {"account_id": account_id},
        ).fetchall()
    return {row[0] for row in rows}


def test_create_checking_account_is_listed_for_creator(client: TestClient, db: Engine) -> None:
    headers = _admin_headers(client)
    created = client.post(
        "/api/accounts",
        headers=headers,
        json={"name": "Everyday", "type": "checking"},
    )
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["name"] == "Everyday"
    assert body["type"] == "checking"
    assert body["active"] is True
    assert body["id"]

    listed = client.get("/api/accounts", headers=headers)
    assert listed.status_code == 200
    names = [row["name"] for row in listed.json()["accounts"]]
    assert "Everyday" in names

    with db.connect() as conn:
        granted = conn.execute(
            text(
                """
                SELECT 1
                FROM user_accounts ua
                INNER JOIN users u ON u.id = ua.user_id
                WHERE ua.account_id = :account_id AND u.username = 'admin'
                """
            ),
            {"account_id": body["id"]},
        ).scalar()
    assert granted == 1


def test_create_account_grants_automation_user(client: TestClient, db: Engine) -> None:
    headers = _admin_headers(client)
    created = client.post(
        "/api/accounts",
        headers=headers,
        json={"name": "Books", "type": "checking"},
    )
    assert created.status_code == 200, created.text
    account_id = created.json()["id"]
    with db.connect() as conn:
        granted = conn.execute(
            text(
                """
                SELECT 1
                FROM user_accounts ua
                INNER JOIN users u ON u.id = ua.user_id
                WHERE ua.account_id = :account_id AND u.is_automation = true
                """
            ),
            {"account_id": account_id},
        ).scalar()
    assert granted == 1

    token = client.post(
        "/api/agent/auth",
        json={"agent_secret": "test-agent-shared-secret-32chars"},
    ).json()["access_token"]
    listed = client.get(
        "/api/mcp/accounts",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert listed.status_code == 200
    assert any(row["id"] == account_id for row in listed.json()["accounts"])


def test_create_account_rejects_invalid_type(client: TestClient) -> None:
    headers = _admin_headers(client)
    response = client.post(
        "/api/accounts",
        headers=headers,
        json={"name": "Bad", "type": "credit"},
    )
    assert response.status_code == 400


def test_create_account_requires_auth(client: TestClient) -> None:
    response = client.post("/api/accounts", json={"name": "Cash", "type": "cash"})
    assert response.status_code == 401


def test_viewer_cannot_create_account(client: TestClient, db: Engine) -> None:
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO users (username, email, password_hash, role, is_active)
                VALUES ('reader', 'reader@example.com', :password_hash, 'viewer', true)
                """
            ),
            {"password_hash": hash_password("ViewerPassword123!")},
        )

    token = client.post(
        "/api/auth/login",
        json={"username": "reader", "password": "ViewerPassword123!"},
    ).json()["access_token"]
    response = client.post(
        "/api/accounts",
        headers={"Authorization": f"Bearer {token}"},
        json={"name": "Sneaky", "type": "checking"},
    )
    assert response.status_code == 403

    listed = client.get(
        "/api/accounts",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert listed.status_code == 200
    assert listed.json()["accounts"] == []


def test_created_account_is_hidden_from_unlinked_users(client: TestClient, db: Engine) -> None:
    with db.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO users (username, email, password_hash, role, is_active)
                VALUES ('viewer2', 'viewer2@example.com', :password_hash, 'viewer', true)
                """
            ),
            {"password_hash": hash_password("ViewerPassword123!")},
        )

    admin = _admin_headers(client)
    created = client.post(
        "/api/accounts",
        headers=admin,
        json={"name": "Private", "type": "savings"},
    )
    assert created.status_code == 200, created.text
    account_id = created.json()["id"]

    viewer = client.post(
        "/api/auth/login",
        json={"username": "viewer2", "password": "ViewerPassword123!"},
    ).json()["access_token"]
    listed = client.get(
        "/api/accounts",
        headers={"Authorization": f"Bearer {viewer}"},
    )
    assert listed.status_code == 200
    assert listed.json()["accounts"] == []

    foreign = client.get(
        f"/api/accounts/{account_id}",
        headers={"Authorization": f"Bearer {viewer}"},
    )
    assert foreign.status_code == 403


def test_editor_create_grants_household_owner_and_viewer(client: TestClient, db: Engine) -> None:
    _insert_user(db, "house_owner", "owner")
    _insert_user(db, "house_editor", "editor")
    _insert_user(db, "house_viewer", "viewer")
    _insert_user(db, "stranger", "viewer")
    _seed_household_account(db, ["house_owner", "house_editor", "house_viewer"])

    editor = _login(client, "house_editor")
    created = client.post(
        "/api/accounts",
        headers=editor,
        json={"name": "Editor Temp", "type": "checking"},
    )
    assert created.status_code == 403, created.text
    assert created.json() == OWNER_WRITE_REFUSAL
    with db.connect() as conn:
        created_name = conn.execute(
            text("SELECT COUNT(*) FROM accounts WHERE name = 'Editor Temp'")
        ).scalar_one()
    assert created_name == 0
    assert client.get("/api/admin/users", headers=editor).status_code == 403


def test_household_viewer_sees_editor_account_read_only(client: TestClient, db: Engine) -> None:
    _insert_user(db, "house_owner", "owner")
    _insert_user(db, "house_editor", "editor")
    _insert_user(db, "house_viewer", "viewer")
    account_id = _seed_household_account(db, ["house_owner", "house_editor", "house_viewer"])

    editor = _login(client, "house_editor")
    created = client.post(
        "/api/accounts",
        headers=editor,
        json={"name": "Editor Temp", "type": "savings"},
    )
    assert created.status_code == 403, created.text
    assert created.json() == OWNER_WRITE_REFUSAL

    viewer = _login(client, "house_viewer")
    shown = client.get(f"/api/accounts/{account_id}", headers=viewer)
    assert shown.status_code == 200, shown.text
    assert shown.json()["id"] == account_id

    denied = client.post(
        "/api/ledger",
        headers=viewer,
        json={
            "account_id": account_id,
            "amount": "-10.00",
            "occurred_on": "2026-09-01",
            "payee": "Wawa",
        },
    )
    assert denied.status_code == 403

    owner = _login(client, "house_owner")
    written = client.post(
        "/api/ledger",
        headers=owner,
        json={
            "account_id": account_id,
            "amount": "-10.00",
            "occurred_on": "2026-09-01",
            "payee": "Wawa",
        },
    )
    assert written.status_code == 200, written.text


def test_account_name_rejects_junk_and_archive_keeps_the_row(client: TestClient) -> None:
    headers = _admin_headers(client)
    junk = client.post("/api/accounts", headers=headers, json={"name": "@@@", "type": "checking"})
    assert junk.status_code == 400
    blank = client.post("/api/accounts", headers=headers, json={"name": " ", "type": "checking"})
    assert blank.status_code == 400
    created = client.post(
        "/api/accounts", headers=headers, json={"name": "Ally Savings", "type": "savings"}
    )
    assert created.status_code == 200, created.text
    account_id = created.json()["id"]
    renamed = client.patch(
        f"/api/accounts/{account_id}",
        headers=headers,
        json={"name": "Ally Cash", "type": "cash"},
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["name"] == "Ally Cash"
    assert renamed.json()["type"] == "cash"
    archived = client.post(f"/api/accounts/{account_id}/archive", headers=headers)
    assert archived.status_code == 200, archived.text
    assert archived.json()["active"] is False
    listed = client.get("/api/accounts", headers=headers).json()["accounts"]
    row = next(item for item in listed if item["id"] == account_id)
    assert row["active"] is False
    assert row["name"] == "Ally Cash"


def test_create_account_stores_an_optional_opening_balance(client: TestClient) -> None:
    headers = _admin_headers(client)
    created = client.post(
        "/api/accounts",
        headers=headers,
        json={
            "name": "Opening Checking",
            "type": "checking",
            "opening_balance": "1000.00",
            "opening_as_of": "2026-09-01",
        },
    )
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["opening_balance"] == "1000.00"
    assert body["opening_as_of"] == "2026-09-01"
    listed = client.get("/api/accounts", headers=headers).json()["accounts"]
    row = next(item for item in listed if item["id"] == body["id"])
    assert row["opening_balance"] == "1000.00"
    assert row["opening_as_of"] == "2026-09-01"

    bare = client.post(
        "/api/accounts",
        headers=headers,
        json={"name": "Plain Cash", "type": "cash"},
    )
    assert bare.status_code == 200, bare.text
    assert bare.json()["opening_balance"] is None
    assert bare.json()["opening_as_of"] is None
    at_cap = client.post(
        "/api/accounts",
        headers=headers,
        json={
            "name": "Cap Savings",
            "type": "savings",
            "opening_balance": "1000000.00",
            "opening_as_of": "2026-09-01",
        },
    )
    assert at_cap.status_code == 200, at_cap.text
    assert at_cap.json()["opening_balance"] == "1000000.00"


def test_opening_balance_is_in_available_and_is_not_counted_twice(
    client: TestClient, db: Engine
) -> None:
    headers = _admin_headers(client)
    created = client.post(
        "/api/accounts",
        headers=headers,
        json={
            "name": "Opened",
            "type": "checking",
            "opening_balance": "4321.09",
            "opening_as_of": "2026-08-01",
        },
    )
    assert created.status_code == 200, created.text
    account_id = created.json()["id"]
    on_the_day = client.get(
        f"/api/accounts/{account_id}/balance",
        headers=headers,
        params={"as_of": "2026-08-01"},
    )
    assert on_the_day.status_code == 200, on_the_day.text
    assert on_the_day.json()["available"] == "4321.09"
    _cleared(client, headers, account_id, "2026-08-01", "100.00", "On the as-of date")
    _cleared(client, headers, account_id, "2026-08-02", "-50.00", "After the as-of date")
    later = client.get(
        f"/api/accounts/{account_id}/balance",
        headers=headers,
        params={"as_of": "2026-08-15"},
    )
    assert later.json()["available"] == "4271.09"
    recorded = client.post(
        "/api/statements",
        headers=headers,
        json={
            "account_id": account_id,
            "period_end": "2026-08-31",
            "ending_balance": "4271.09",
        },
    )
    assert recorded.status_code == 200, recorded.text
    anchored = client.get(
        f"/api/accounts/{account_id}/balance",
        headers=headers,
        params={"as_of": "2026-08-31"},
    )
    assert anchored.json()["available"] == "4271.09"
    assert _opening_statement_count(db, account_id) == 1


def test_client_opening_statement_stays_the_one_balance_when_the_opening_is_edited(
    client: TestClient, db: Engine
) -> None:
    headers = _admin_headers(client)
    created = client.post(
        "/api/accounts/client",
        headers=headers,
        json={
            "name": "Client Opened",
            "type": "checking",
            "opening_balance": "4321.09",
            "opening_date": "2026-08-01",
        },
    )
    assert created.status_code == 200, created.text
    account_id = created.json()["id"]
    first = client.get(
        f"/api/accounts/{account_id}/balance",
        headers=headers,
        params={"as_of": "2026-08-01"},
    )
    assert first.json()["available"] == "4321.09"
    edited = client.patch(
        f"/api/accounts/{account_id}",
        headers=headers,
        json={"opening_balance": "1000.00", "opening_as_of": "2026-08-01"},
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["opening_balance"] == "1000.00"
    second = client.get(
        f"/api/accounts/{account_id}/balance",
        headers=headers,
        params={"as_of": "2026-08-15"},
    )
    assert second.json()["available"] == "1000.00"
    assert _opening_statement_count(db, account_id) == 1


def _cleared(
    client: TestClient,
    headers: dict[str, str],
    account_id: int,
    occurred_on: str,
    amount: str,
    payee: str,
) -> None:
    posted = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "payee": payee,
            "amount": amount,
            "occurred_on": occurred_on,
            "status": "cleared",
        },
    )
    assert posted.status_code == 200, posted.text


def _opening_statement_count(engine: Engine, account_id: int) -> int:
    with engine.connect() as conn:
        return int(
            conn.execute(
                text(
                    """
                    SELECT COUNT(*)
                    FROM statements
                    WHERE account_id = :account_id AND import_key = 'opening'
                    """
                ),
                {"account_id": account_id},
            ).scalar_one()
        )


def test_opening_balance_rejects_a_bad_amount_and_a_one_sided_pair(client: TestClient) -> None:
    headers = _admin_headers(client)

    def post(payload: dict) -> object:
        return client.post(
            "/api/accounts",
            headers=headers,
            json={"name": "Bad Opening", "type": "checking", **payload},
        )

    over = post({"opening_balance": "1000000.01", "opening_as_of": "2026-09-01"})
    assert over.status_code == 400, over.text
    assert over.json()["detail"] == "Amount must be at most 1,000,000.00."
    nope = post({"opening_balance": "nope", "opening_as_of": "2026-09-01"})
    assert nope.status_code == 400, nope.text
    assert nope.json()["detail"] == "Enter an amount like 12.34."
    cents = post({"opening_balance": "1.239", "opening_as_of": "2026-09-01"})
    assert cents.status_code == 400, cents.text
    assert cents.json()["detail"] == "Use at most 2 decimal places."
    balance_only = post({"opening_balance": "1000.00"})
    assert balance_only.status_code == 400, balance_only.text
    assert balance_only.json()["detail"] == "opening_balance and opening_as_of must be sent together"
    date_only = post({"opening_as_of": "2026-09-01"})
    assert date_only.status_code == 400, date_only.text
    assert date_only.json()["detail"] == "opening_balance and opening_as_of must be sent together"
    listed = client.get("/api/accounts", headers=headers).json()["accounts"]
    assert all(row["name"] != "Bad Opening" for row in listed)


def test_patch_sets_and_clears_an_opening_balance(client: TestClient) -> None:
    headers = _admin_headers(client)
    created = client.post(
        "/api/accounts",
        headers=headers,
        json={"name": "Edit Checking", "type": "checking"},
    )
    assert created.status_code == 200, created.text
    account_id = created.json()["id"]
    assert created.json()["opening_balance"] is None
    patched = client.patch(
        f"/api/accounts/{account_id}",
        headers=headers,
        json={"opening_balance": "4321.09", "opening_as_of": "2026-08-01"},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["opening_balance"] == "4321.09"
    assert patched.json()["opening_as_of"] == "2026-08-01"
    assert patched.json()["name"] == "Edit Checking"
    renamed = client.patch(
        f"/api/accounts/{account_id}",
        headers=headers,
        json={"name": "Edit Checking Two"},
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["opening_balance"] == "4321.09"
    assert renamed.json()["opening_as_of"] == "2026-08-01"
    one_sided = client.patch(
        f"/api/accounts/{account_id}",
        headers=headers,
        json={"opening_balance": None},
    )
    assert one_sided.status_code == 400, one_sided.text
    cleared = client.patch(
        f"/api/accounts/{account_id}",
        headers=headers,
        json={"opening_balance": None, "opening_as_of": None},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["opening_balance"] is None
    assert cleared.json()["opening_as_of"] is None
    over = client.patch(
        f"/api/accounts/{account_id}",
        headers=headers,
        json={"opening_balance": "1000000.01", "opening_as_of": "2026-08-01"},
    )
    assert over.status_code == 400, over.text
    assert over.json()["detail"] == "Amount must be at most 1,000,000.00."
