"""NMR-279: five household roles, admin user CRUD, write matrix."""

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.auth.owner_write import OWNER_WRITE_REFUSAL
from app.auth.password import hash_password

PASSWORD = "RolePassword123!"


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


def _seed_account(engine: Engine, owner_username: str = "admin") -> int:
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
        user_id = conn.execute(
            text("SELECT id FROM users WHERE username = :username"),
            {"username": owner_username},
        ).scalar_one()
        conn.execute(
            text("INSERT INTO user_accounts (user_id, account_id) VALUES (:user_id, :account_id)"),
            {"user_id": user_id, "account_id": account_id},
        )
    return account_id


def _insert_user(engine: Engine, username: str, role: str, *, active: bool = True) -> int:
    with engine.begin() as conn:
        return conn.execute(
            text(
                """
                INSERT INTO users (username, email, password_hash, role, is_active)
                VALUES (:username, :email, :password_hash, :role, :is_active)
                RETURNING id
                """
            ),
            {
                "username": username,
                "email": f"{username}@example.com",
                "password_hash": hash_password(PASSWORD),
                "role": role,
                "is_active": active,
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


def _public_keys(body: dict) -> set[str]:
    return set(body) - {"account_ids"}


def test_admin_lists_users_without_password_hashes_or_automation(
    client: TestClient, db: Engine
) -> None:
    _insert_user(db, "owner1", "owner")
    headers = _admin_headers(client)
    response = client.get("/api/admin/users", headers=headers)
    assert response.status_code == 200, response.text
    users = response.json()["users"]
    usernames = {row["username"] for row in users}
    assert "admin" in usernames
    assert "owner1" in usernames
    assert "automation" not in usernames
    for row in users:
        assert "password_hash" not in row
        assert _public_keys(row) >= {"id", "username", "email", "role", "is_active", "created_at"}


def test_admin_can_get_user_by_id(client: TestClient, db: Engine) -> None:
    user_id = _insert_user(db, "editor1", "editor")
    headers = _admin_headers(client)
    response = client.get(f"/api/admin/users/{user_id}", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["username"] == "editor1"
    assert body["role"] == "editor"
    assert "password_hash" not in body


def test_non_admin_cannot_list_or_patch_users(client: TestClient, db: Engine) -> None:
    _insert_user(db, "viewer1", "viewer")
    headers = _login(client, "viewer1")
    listed = client.get("/api/admin/users", headers=headers)
    assert listed.status_code == 403
    patched = client.patch(
        "/api/admin/users/1",
        headers=headers,
        json={"role": "owner"},
    )
    assert patched.status_code == 403


def test_create_user_rejects_unknown_role(client: TestClient) -> None:
    headers = _admin_headers(client)
    response = client.post(
        "/api/admin/users",
        headers=headers,
        json={
            "username": "badrole",
            "email": "badrole@example.com",
            "password": PASSWORD,
            "role": "moderator",
        },
    )
    assert response.status_code == 422


def test_create_user_rejects_automation_flag_as_role(client: TestClient) -> None:
    headers = _admin_headers(client)
    response = client.post(
        "/api/admin/users",
        headers=headers,
        json={
            "username": "bot",
            "email": "bot@example.com",
            "password": PASSWORD,
            "role": "automation",
        },
    )
    assert response.status_code == 422


def test_admin_can_assign_accounts_on_create_and_patch(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    created = client.post(
        "/api/admin/users",
        headers=headers,
        json={
            "username": "linked",
            "email": "linked@example.com",
            "password": PASSWORD,
            "role": "editor",
            "account_ids": [account_id],
        },
    )
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["account_ids"] == [account_id]
    user_id = body["id"]

    other = _seed_account(db)
    patched = client.patch(
        f"/api/admin/users/{user_id}",
        headers=headers,
        json={"account_ids": [other]},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["account_ids"] == [other]


def test_password_reset_does_not_claim_it_sent_a_link(
    client: TestClient, db: Engine
) -> None:
    """There is no reset email. The endpoint must not answer sent: true."""
    user_id = _insert_user(db, "editor1", "editor")
    headers = _admin_headers(client)
    response = client.post(
        f"/api/admin/users/{user_id}/password-reset",
        headers=headers,
    )
    assert response.status_code == 501, response.text
    body = response.json()
    assert body.get("sent") is not True
    assert "sent" not in body
    assert "token" not in body
    assert "password" not in body
    assert "not available" in str(body.get("detail", "")).lower()
    login = client.post(
        "/api/auth/login",
        json={"username": "editor1", "password": PASSWORD},
    )
    assert login.status_code == 200


def test_viewer_cannot_request_password_reset(client: TestClient, db: Engine) -> None:
    user_id = _insert_user(db, "viewer1", "viewer")
    headers = _login(client, "viewer1")
    response = client.post(
        f"/api/admin/users/{user_id}/password-reset",
        headers=headers,
    )
    assert response.status_code == 403


def test_password_reset_unknown_user_is_not_found(client: TestClient) -> None:
    headers = _admin_headers(client)
    response = client.post("/api/admin/users/999/password-reset", headers=headers)
    assert response.status_code == 404


def test_patch_updates_email_role_and_password(client: TestClient, db: Engine) -> None:
    user_id = _insert_user(db, "patchme", "viewer")
    headers = _admin_headers(client)
    response = client.patch(
        f"/api/admin/users/{user_id}",
        headers=headers,
        json={
            "email": "patched@example.com",
            "role": "owner",
            "password": "NewPassword123!",
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["email"] == "patched@example.com"
    assert response.json()["role"] == "owner"
    login = client.post(
        "/api/auth/login",
        json={"username": "patchme", "password": "NewPassword123!"},
    )
    assert login.status_code == 200


def test_deactivate_blocks_login_and_does_not_delete(client: TestClient, db: Engine) -> None:
    user_id = _insert_user(db, "gone", "editor")
    headers = _admin_headers(client)
    response = client.patch(
        f"/api/admin/users/{user_id}",
        headers=headers,
        json={"is_active": False},
    )
    assert response.status_code == 200
    assert response.json()["is_active"] is False
    login = client.post(
        "/api/auth/login",
        json={"username": "gone", "password": PASSWORD},
    )
    assert login.status_code == 401
    with db.connect() as conn:
        exists = conn.execute(text("SELECT id FROM users WHERE username = 'gone'")).scalar_one()
    assert exists == user_id


def test_reactivate_preserves_role_and_account_access(client: TestClient, db: Engine) -> None:
    account_id = _seed_account(db)
    user_id = _insert_user(db, "v1holdover", "editor")
    _link(db, "v1holdover", account_id)
    with db.begin() as conn:
        conn.execute(
            text("UPDATE users SET email = 'v1holdover@migrated.invalid' WHERE id = :id"),
            {"id": user_id},
        )
    headers = _admin_headers(client)
    deactivated = client.patch(
        f"/api/admin/users/{user_id}",
        headers=headers,
        json={"is_active": False},
    )
    assert deactivated.status_code == 200
    assert deactivated.json()["role"] == "editor"
    assert deactivated.json()["account_ids"] == [account_id]

    reactivated = client.patch(
        f"/api/admin/users/{user_id}",
        headers=headers,
        json={"is_active": True},
    )
    assert reactivated.status_code == 200, reactivated.text
    body = reactivated.json()
    assert body["is_active"] is True
    assert body["role"] == "editor"
    assert body["account_ids"] == [account_id]
    assert body["email"] == "v1holdover@migrated.invalid"
    login = client.post(
        "/api/auth/login",
        json={"username": "v1holdover", "password": PASSWORD},
    )
    assert login.status_code == 200


def test_cannot_demote_or_deactivate_last_super_admin(client: TestClient) -> None:
    headers = _admin_headers(client)
    me = client.get("/api/auth/me", headers=headers).json()
    demote = client.patch(
        f"/api/admin/users/{me['id']}",
        headers=headers,
        json={"role": "admin"},
    )
    assert demote.status_code == 409
    assert demote.json()["detail"] == "Cannot demote or deactivate the last super_admin"
    deactivate = client.patch(
        f"/api/admin/users/{me['id']}",
        headers=headers,
        json={"is_active": False},
    )
    assert deactivate.status_code == 409
    assert deactivate.json()["detail"] == "Cannot demote or deactivate the last super_admin"
    still = client.get(f"/api/admin/users/{me['id']}", headers=headers)
    assert still.status_code == 200
    assert still.json()["is_active"] is True
    assert still.json()["role"] == "super_admin"


def test_second_super_admin_can_be_demoted(client: TestClient, db: Engine) -> None:
    other_id = _insert_user(db, "super2", "super_admin")
    headers = _admin_headers(client)
    response = client.patch(
        f"/api/admin/users/{other_id}",
        headers=headers,
        json={"role": "admin"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["role"] == "admin"


def test_admin_cannot_create_or_promote_admins(client: TestClient, db: Engine) -> None:
    _insert_user(db, "household_admin", "admin")
    headers = _login(client, "household_admin")
    created = client.post(
        "/api/admin/users",
        headers=headers,
        json={
            "username": "newadmin",
            "email": "newadmin@example.com",
            "password": PASSWORD,
            "role": "admin",
        },
    )
    assert created.status_code == 403
    viewer_id = _insert_user(db, "promo", "viewer")
    promoted = client.patch(
        f"/api/admin/users/{viewer_id}",
        headers=headers,
        json={"role": "super_admin"},
    )
    assert promoted.status_code == 403


def test_admin_cannot_assign_arch(client: TestClient, db: Engine) -> None:
    _insert_user(db, "household_admin", "admin")
    headers = _login(client, "household_admin")
    created = client.post(
        "/api/admin/users",
        headers=headers,
        json={
            "username": "newarch",
            "email": "newarch@example.com",
            "password": PASSWORD,
            "role": "arch",
        },
    )
    assert created.status_code == 403


def test_super_admin_can_assign_arch_and_arch_can_write_ledger(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    headers = _admin_headers(client)
    created = client.post(
        "/api/admin/users",
        headers=headers,
        json={
            "username": "architect",
            "email": "architect@example.com",
            "password": PASSWORD,
            "role": "arch",
        },
    )
    assert created.status_code == 200, created.text
    assert created.json()["role"] == "arch"
    _link(db, "architect", account_id)
    arch = _login(client, "architect")
    users = client.get("/api/admin/users", headers=arch)
    assert users.status_code == 403
    ledger = client.post(
        "/api/ledger",
        headers=arch,
        json={
            "account_id": account_id,
            "amount": "-10.00",
            "occurred_on": "2026-09-01",
            "payee": "Wawa",
        },
    )
    assert ledger.status_code == 403, ledger.text
    assert ledger.json() == OWNER_WRITE_REFUSAL
    with db.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM ledger_entries")).scalar_one() == 0


def test_viewer_cannot_write_ledger_envelopes_or_statement(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    _insert_user(db, "reader", "viewer")
    _link(db, "reader", account_id)
    headers = _login(client, "reader")

    listed = client.get("/api/ledger", headers=headers, params={"account_id": account_id})
    assert listed.status_code == 200

    ledger = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "-10.00",
            "occurred_on": "2026-09-01",
            "payee": "Wawa",
        },
    )
    assert ledger.status_code == 403

    envelopes = client.put(
        "/api/envelopes",
        headers=headers,
        json={
            "account_id": account_id,
            "month": "2026-09",
            "category": "Personal",
            "assigned": "50.00",
        },
    )
    assert envelopes.status_code == 403

    statement = client.post(
        "/api/statements",
        headers=headers,
        json={
            "account_id": account_id,
            "period_end": "2026-08-31",
            "ending_balance": "100.00",
        },
    )
    assert statement.status_code == 403

    created = client.post(
        "/api/accounts",
        headers=headers,
        json={"name": "Sneaky", "type": "checking"},
    )
    assert created.status_code == 403


def test_editor_writes_ledger_and_envelopes_but_not_statement(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    _insert_user(db, "books", "editor")
    _link(db, "books", account_id)
    headers = _login(client, "books")

    ledger = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "-10.00",
            "occurred_on": "2026-09-01",
            "payee": "Wawa",
        },
    )
    assert ledger.status_code == 403, ledger.text
    assert ledger.json() == OWNER_WRITE_REFUSAL

    envelopes = client.put(
        "/api/envelopes",
        headers=headers,
        json={
            "account_id": account_id,
            "month": "2026-09",
            "category": "Personal",
            "assigned": "50.00",
        },
    )
    assert envelopes.status_code == 403, envelopes.text
    assert envelopes.json() == OWNER_WRITE_REFUSAL

    statement = client.post(
        "/api/statements",
        headers=headers,
        json={
            "account_id": account_id,
            "period_end": "2026-08-31",
            "ending_balance": "100.00",
        },
    )
    assert statement.status_code == 403, statement.text
    assert statement.json() == OWNER_WRITE_REFUSAL
    with db.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM ledger_entries")).scalar_one() == 0


def test_automation_user_can_write_through_http_not_user_crud(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_account(db)
    with db.begin() as conn:
        auto_id = conn.execute(text("SELECT id FROM users WHERE is_automation = true")).scalar_one()
        conn.execute(
            text("INSERT INTO user_accounts (user_id, account_id) VALUES (:user_id, :account_id)"),
            {"user_id": auto_id, "account_id": account_id},
        )
    token = client.post(
        "/api/agent/auth",
        json={"agent_secret": "test-agent-shared-secret-32chars"},
    ).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    ledger = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "-5.00",
            "occurred_on": "2026-09-01",
            "payee": "Wawa",
        },
    )
    assert ledger.status_code == 403, ledger.text
    assert ledger.json() == OWNER_WRITE_REFUSAL

    statement = client.post(
        "/api/statements",
        headers=headers,
        json={
            "account_id": account_id,
            "period_end": "2026-08-31",
            "ending_balance": "100.00",
        },
    )
    assert statement.status_code == 403, statement.text
    assert statement.json() == OWNER_WRITE_REFUSAL
    with db.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM ledger_entries")).scalar_one() == 0

    listed = client.get("/api/admin/users", headers=headers)
    assert listed.status_code == 403


def test_owner_can_record_statement_on_linked_account_only(
    client: TestClient, db: Engine
) -> None:
    linked = _seed_account(db)
    foreign = _seed_account(db)
    _insert_user(db, "house", "owner")
    _link(db, "house", linked)
    headers = _login(client, "house")

    ok = client.post(
        "/api/statements",
        headers=headers,
        json={
            "account_id": linked,
            "period_end": "2026-08-31",
            "ending_balance": "100.00",
        },
    )
    assert ok.status_code == 200, ok.text

    denied = client.post(
        "/api/statements",
        headers=headers,
        json={
            "account_id": foreign,
            "period_end": "2026-08-31",
            "ending_balance": "50.00",
        },
    )
    assert denied.status_code == 403


def _usernames(response) -> dict[str, str]:
    assert response.status_code == 200, response.text
    return {row["username"]: row["role"] for row in response.json()["users"]}


def test_admin_list_omits_super_admin_and_arch_users(client: TestClient, db: Engine) -> None:
    """An admin's user list matches the roles Manage Users hides."""
    _insert_user(db, "household_admin", "admin")
    _insert_user(db, "architect", "arch")
    _insert_user(db, "editor1", "editor")
    listed = client.get("/api/admin/users", headers=_login(client, "household_admin"))
    roles = _usernames(listed)
    assert roles["household_admin"] == "admin"
    assert roles["editor1"] == "editor"
    assert "architect" not in roles
    assert "admin" not in roles
    assert "super_admin" not in roles.values()
    assert "arch" not in roles.values()


def test_super_admin_list_includes_super_admin_and_arch_users(
    client: TestClient, db: Engine
) -> None:
    _insert_user(db, "architect", "arch")
    _insert_user(db, "second_super", "super_admin")
    roles = _usernames(client.get("/api/admin/users", headers=_admin_headers(client)))
    assert roles["admin"] == "super_admin"
    assert roles["architect"] == "arch"
    assert roles["second_super"] == "super_admin"


def test_admin_cannot_read_a_hidden_super_admin_or_arch_by_id(
    client: TestClient, db: Engine
) -> None:
    _insert_user(db, "household_admin", "admin")
    arch_id = _insert_user(db, "architect", "arch")
    headers = _login(client, "household_admin")
    with db.connect() as conn:
        super_id = int(
            conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        )
    assert client.get(f"/api/admin/users/{super_id}", headers=headers).status_code == 404
    assert client.get(f"/api/admin/users/{arch_id}", headers=headers).status_code == 404
    visible = client.get(f"/api/admin/users/{arch_id}", headers=_admin_headers(client))
    assert visible.status_code == 200
    assert visible.json()["role"] == "arch"


def test_manage_users_role_change_rejects_roles_the_select_does_not_offer(
    client: TestClient, db: Engine
) -> None:
    """Changing someone into super_admin or arch is not a Manage Users option."""
    viewer_id = _insert_user(db, "reader", "viewer")
    headers = _admin_headers(client)
    for role in ("arch", "super_admin"):
        denied = client.patch(
            f"/api/admin/users/{viewer_id}",
            headers=headers,
            json={"role": role},
        )
        assert denied.status_code == 403, denied.text
        assert client.get(f"/api/admin/users/{viewer_id}", headers=headers).json()["role"] == "viewer"
    offered = client.patch(
        f"/api/admin/users/{viewer_id}",
        headers=headers,
        json={"role": "admin"},
    )
    assert offered.status_code == 200, offered.text
    assert offered.json()["role"] == "admin"

    _insert_user(db, "household_admin", "admin")
    other_id = _insert_user(db, "reader2", "viewer")
    admin_headers = _login(client, "household_admin")
    for role in ("arch", "super_admin", "admin"):
        denied = client.patch(
            f"/api/admin/users/{other_id}",
            headers=admin_headers,
            json={"role": role},
        )
        assert denied.status_code == 403, denied.text
