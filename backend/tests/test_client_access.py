"""T14: no self-linking to a client account, owner-approved grants, audit, offboarding."""

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.auth.agent_credentials import issue_agent_credential
from app.auth.password import hash_password

PASSWORD = "GrantPassword123!"


def _login(client: TestClient, username: str, password: str = PASSWORD) -> dict[str, str]:
    response = client.post("/api/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _admin(client: TestClient) -> dict[str, str]:
    return _login(client, "admin", "AdminPassword123!")


def _user(engine: Engine, username: str, role: str) -> int:
    with engine.begin() as conn:
        return conn.execute(
            text(
                """
                INSERT INTO users (username, email, password_hash, role, is_active)
                VALUES (:u, :e, :p, :r, true) RETURNING id
                """
            ),
            {"u": username, "e": f"{username}@example.com", "p": hash_password(PASSWORD), "r": role},
        ).scalar_one()


def _uid(engine: Engine, username: str) -> int:
    with engine.begin() as conn:
        return conn.execute(text("SELECT id FROM users WHERE username = :u"), {"u": username}).scalar_one()


def _account(engine: Engine, name: str, *linked: int) -> int:
    with engine.begin() as conn:
        account_id = conn.execute(
            text("INSERT INTO accounts (name, type, active) VALUES (:n, 'checking', true) RETURNING id"),
            {"n": name},
        ).scalar_one()
        for user_id in linked:
            conn.execute(
                text("INSERT INTO user_accounts (user_id, account_id) VALUES (:u, :a)"),
                {"u": user_id, "a": account_id},
            )
    return account_id


def _links(engine: Engine, user_id: int) -> list[int]:
    with engine.begin() as conn:
        rows = conn.execute(
            text("SELECT account_id FROM user_accounts WHERE user_id = :u ORDER BY account_id"), {"u": user_id}
        ).fetchall()
    return [row[0] for row in rows]


def _audit_actions(engine: Engine, account_id: int) -> list[str]:
    with engine.begin() as conn:
        rows = conn.execute(
            text("SELECT action FROM audit_log WHERE entity = 'account' AND entity_id = :a ORDER BY id"),
            {"a": account_id},
        ).fetchall()
    return [row[0] for row in rows]


def test_admin_cannot_self_link_to_a_client_account(client: TestClient, db: Engine) -> None:
    owner = _user(db, "clientowner", "owner")
    admin_id = _uid(db, "admin")
    acct = _account(db, "Client Checking", owner)

    response = client.patch(f"/api/admin/users/{admin_id}", json={"account_ids": [acct]}, headers=_admin(client))
    assert response.status_code == 200, response.text
    body = response.json()
    assert acct not in body["account_ids"]
    assert body["pending_access_grants"][0]["account_id"] == acct
    assert acct not in _links(db, admin_id)
    assert "access_grant_requested" in _audit_actions(db, acct)


def test_admin_cannot_link_someone_else_to_a_client_account_either(client: TestClient, db: Engine) -> None:
    owner = _user(db, "clientowner", "owner")
    helper = _user(db, "helper", "viewer")
    acct = _account(db, "Client Checking", owner)

    response = client.patch(f"/api/admin/users/{helper}", json={"account_ids": [acct]}, headers=_admin(client))
    assert response.status_code == 200, response.text
    assert response.json()["account_ids"] == []
    assert _links(db, helper) == []


def test_owner_approves_grant_and_link_is_logged(client: TestClient, db: Engine) -> None:
    owner = _user(db, "clientowner", "owner")
    admin_id = _uid(db, "admin")
    acct = _account(db, "Client Checking", owner)
    client.patch(f"/api/admin/users/{admin_id}", json={"account_ids": [acct]}, headers=_admin(client))

    owner_headers = _login(client, "clientowner")
    grants = client.get("/api/access-grants", headers=owner_headers).json()["grants"]
    assert len(grants) == 1 and grants[0]["can_decide"] is True
    grant_id = grants[0]["id"]

    # The requester cannot approve their own request.
    own = client.post(f"/api/access-grants/{grant_id}/approve", headers=_admin(client))
    assert own.status_code == 403

    approved = client.post(f"/api/access-grants/{grant_id}/approve", headers=owner_headers)
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"
    assert acct in _links(db, admin_id)
    actions = _audit_actions(db, acct)
    assert actions[-2:] == ["access_grant_approved", "account_link"]

    again = client.post(f"/api/access-grants/{grant_id}/approve", headers=owner_headers)
    assert again.status_code == 409


def test_owner_can_deny_grant(client: TestClient, db: Engine) -> None:
    owner = _user(db, "clientowner", "owner")
    admin_id = _uid(db, "admin")
    acct = _account(db, "Client Checking", owner)
    client.patch(f"/api/admin/users/{admin_id}", json={"account_ids": [acct]}, headers=_admin(client))
    owner_headers = _login(client, "clientowner")
    grant_id = client.get("/api/access-grants", headers=owner_headers).json()["grants"][0]["id"]

    denied = client.post(f"/api/access-grants/{grant_id}/deny", headers=owner_headers)
    assert denied.status_code == 200 and denied.json()["status"] == "denied"
    assert acct not in _links(db, admin_id)


def test_viewer_on_account_cannot_approve(client: TestClient, db: Engine) -> None:
    owner = _user(db, "clientowner", "owner")
    viewer = _user(db, "kid", "viewer")
    admin_id = _uid(db, "admin")
    acct = _account(db, "Client Checking", owner, viewer)
    client.patch(f"/api/admin/users/{admin_id}", json={"account_ids": [acct]}, headers=_admin(client))
    viewer_headers = _login(client, "kid")
    grant = client.get("/api/access-grants", headers=viewer_headers).json()["grants"][0]
    assert grant["can_decide"] is False
    assert client.post(f"/api/access-grants/{grant['id']}/approve", headers=viewer_headers).status_code == 403


def test_agent_token_cannot_approve(client: TestClient, db: Engine) -> None:
    owner = _user(db, "clientowner", "owner")
    admin_id = _uid(db, "admin")
    acct = _account(db, "Client Checking", owner)
    client.patch(f"/api/admin/users/{admin_id}", json={"account_ids": [acct]}, headers=_admin(client))
    with db.begin() as conn:
        secret = issue_agent_credential(conn, owner)
    token = client.post("/api/agent/auth", json={"agent_secret": secret}).json()["access_token"]
    agent_headers = {"Authorization": f"Bearer {token}"}
    assert client.get("/api/access-grants", headers=agent_headers).status_code == 403
    grant_id = client.get("/api/access-grants", headers=_login(client, "clientowner")).json()["grants"][0]["id"]
    assert client.post(f"/api/access-grants/{grant_id}/approve", headers=agent_headers).status_code == 403
    assert acct not in _links(db, admin_id)


def test_member_admin_links_directly_and_unlink_is_logged(client: TestClient, db: Engine) -> None:
    admin_id = _uid(db, "admin")
    spouse = _user(db, "spouse", "editor")
    acct = _account(db, "Household Checking", admin_id)

    linked = client.patch(f"/api/admin/users/{spouse}", json={"account_ids": [acct]}, headers=_admin(client))
    assert linked.json()["account_ids"] == [acct]
    unlinked = client.patch(f"/api/admin/users/{spouse}", json={"account_ids": []}, headers=_admin(client))
    assert unlinked.json()["account_ids"] == []
    assert _audit_actions(db, acct)[-2:] == ["account_link", "account_unlink"]


def test_new_account_with_nobody_on_it_links_directly(client: TestClient, db: Engine) -> None:
    acct = _account(db, "New Client")
    created = client.post(
        "/api/admin/users",
        json={
            "username": "newowner",
            "email": "newowner@example.com",
            "password": PASSWORD,
            "role": "owner",
            "account_ids": [acct],
        },
        headers=_admin(client),
    )
    assert created.status_code == 200, created.text
    assert created.json()["account_ids"] == [acct]
    assert _audit_actions(db, acct) == ["account_link"]


def _seed_client_rows(engine: Engine, acct: int) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (account_id, occurred_on, payee, amount, status, source)
                VALUES (:a, DATE '2026-10-01', 'FAKE COFFEE', -4.50, 'cleared', 'manual'),
                       (:a, DATE '2026-10-02', 'FAKE PAYCHECK', 1000.00, 'cleared', 'manual')
                """
            ),
            {"a": acct},
        )


WRITTEN = {"received_on": "2026-10-20", "from_name": "Fake Client Owner", "kind": "email", "reference": "FAKE-REQ-001 inbox thread"}


def _age_offboarding(db: Engine, acct: int, *, days: int) -> None:
    with db.begin() as conn:
        conn.execute(
            text("UPDATE accounts SET offboarded_at = offboarded_at - make_interval(days => :d) WHERE id = :a"),
            {"a": acct, "d": days},
        )


def test_offboard_preview_revoke_then_delete(client: TestClient, db: Engine) -> None:
    owner = _user(db, "clientowner", "owner")
    acct = _account(db, "Leaving Client", owner)
    keep = _account(db, "Staying Client", owner)
    _seed_client_rows(db, acct)
    with db.begin() as conn:
        issue_agent_credential(conn, owner)
    headers = _admin(client)

    preview = client.get(f"/api/admin/accounts/{acct}/offboard", headers=headers)
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["row_counts"]["ledger_entries"] == 2
    assert body["stage"] == "active"
    assert "12 weeks" in body["backup_retention_note"]
    assert body["agent_credentials_to_revoke"] == []  # owner still has another account
    assert "FAKE" not in str(body)  # counts only, no transaction text

    early = client.post(f"/api/admin/accounts/{acct}/offboard/delete", json={"confirm_name": "Leaving Client"}, headers=headers)
    assert early.status_code == 409

    wrong = client.post(f"/api/admin/accounts/{acct}/offboard/revoke", json={"confirm_name": "nope"}, headers=headers)
    assert wrong.status_code == 400

    revoked = client.post(f"/api/admin/accounts/{acct}/offboard/revoke", json={"confirm_name": "Leaving Client"}, headers=headers)
    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["unlinked_user_ids"] == [owner]
    assert _links(db, owner) == [keep]

    in_grace = client.post(f"/api/admin/accounts/{acct}/offboard/delete", json={"confirm_name": "Leaving Client", "written_request": WRITTEN}, headers=headers)
    assert in_grace.status_code == 409
    assert "30 days" in in_grace.json()["detail"]  # default grace window
    _age_offboarding(db, acct, days=31)
    no_request = client.post(f"/api/admin/accounts/{acct}/offboard/delete", json={"confirm_name": "Leaving Client"}, headers=headers)
    assert no_request.status_code == 422
    assert "written request" in no_request.json()["detail"]
    with db.begin() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM ledger_entries WHERE account_id = :a"), {"a": acct}).scalar_one() == 2

    deleted = client.post(f"/api/admin/accounts/{acct}/offboard/delete", json={"confirm_name": "Leaving Client", "written_request": WRITTEN}, headers=headers)
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["written_request"]["reference"] == WRITTEN["reference"]
    assert deleted.json()["row_counts"]["ledger_entries"] == 2
    with db.begin() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM accounts WHERE id = :a"), {"a": acct}).scalar_one() == 0
        assert conn.execute(text("SELECT COUNT(*) FROM ledger_entries WHERE account_id = :a"), {"a": acct}).scalar_one() == 0
        assert conn.execute(text("SELECT COUNT(*) FROM accounts WHERE id = :a"), {"a": keep}).scalar_one() == 1
    assert _audit_actions(db, acct)[-1] == "client_offboard_delete"


def test_revoke_drops_agent_access_for_single_account_client(client: TestClient, db: Engine) -> None:
    owner = _user(db, "clientowner", "owner")
    acct = _account(db, "Only Client", owner)
    with db.begin() as conn:
        secret = issue_agent_credential(conn, owner)
    revoked = client.post(f"/api/admin/accounts/{acct}/offboard/revoke", json={"confirm_name": "Only Client"}, headers=_admin(client))
    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["agent_credentials_revoked_for"] == [owner]
    assert client.post("/api/agent/auth", json={"agent_secret": secret}).status_code in (401, 503)


def test_offboarding_refuses_protected_rows(client: TestClient, db: Engine, monkeypatch) -> None:
    owner = _user(db, "clientowner", "owner")
    acct = _account(db, "Protected Client", owner)
    _seed_client_rows(db, acct)
    with db.begin() as conn:
        entry_id = conn.execute(text("SELECT MIN(id) FROM ledger_entries WHERE account_id = :a"), {"a": acct}).scalar_one()
    monkeypatch.setenv("NMR_RETRO_PROTECTED_ENTRY_IDS", str(entry_id))
    headers = _admin(client)
    assert client.get(f"/api/admin/accounts/{acct}/offboard", headers=headers).json()["protected"] is True
    refused = client.post(f"/api/admin/accounts/{acct}/offboard/revoke", json={"confirm_name": "Protected Client"}, headers=headers)
    assert refused.status_code == 409
    assert _links(db, owner) == [acct]


def test_offboarding_needs_user_manager(client: TestClient, db: Engine) -> None:
    owner = _user(db, "clientowner", "owner")
    acct = _account(db, "Client", owner)
    response = client.get(f"/api/admin/accounts/{acct}/offboard", headers=_login(client, "clientowner"))
    assert response.status_code == 403


def test_offboard_delete_honours_grace_window(client: TestClient, db: Engine, monkeypatch) -> None:
    owner = _user(db, "clientowner", "owner")
    acct = _account(db, "Grace Client", owner)
    headers = _admin(client)
    client.post(f"/api/admin/accounts/{acct}/offboard/revoke", json={"confirm_name": "Grace Client"}, headers=headers)
    monkeypatch.setenv("NMR_OFFBOARD_DELETE_GRACE_DAYS", "30")
    blocked = client.post(f"/api/admin/accounts/{acct}/offboard/delete", json={"confirm_name": "Grace Client"}, headers=headers)
    assert blocked.status_code == 409
    assert "30 days" in blocked.json()["detail"]


def test_offboard_default_grace_is_30_days(client: TestClient, db: Engine, monkeypatch) -> None:
    monkeypatch.delenv("NMR_OFFBOARD_DELETE_GRACE_DAYS", raising=False)
    owner = _user(db, "clientowner", "owner")
    acct = _account(db, "Default Grace Client", owner)
    headers = _admin(client)
    client.post(f"/api/admin/accounts/{acct}/offboard/revoke", json={"confirm_name": "Default Grace Client"}, headers=headers)
    preview = client.get(f"/api/admin/accounts/{acct}/offboard", headers=headers).json()
    assert preview["delete_grace_days"] == 30
    assert preview["delete_needs_written_request"] is True
    assert preview["delete_opens_at"] is not None
    _age_offboarding(db, acct, days=29)
    body = {"confirm_name": "Default Grace Client", "written_request": WRITTEN}
    assert client.post(f"/api/admin/accounts/{acct}/offboard/delete", json=body, headers=headers).status_code == 409
    _age_offboarding(db, acct, days=2)
    assert client.post(f"/api/admin/accounts/{acct}/offboard/delete", json=body, headers=headers).status_code == 200


def test_offboard_delete_rejects_bad_written_request(client: TestClient, db: Engine) -> None:
    owner = _user(db, "clientowner", "owner")
    acct = _account(db, "Request Client", owner)
    _seed_client_rows(db, acct)
    headers = _admin(client)
    client.post(f"/api/admin/accounts/{acct}/offboard/revoke", json={"confirm_name": "Request Client"}, headers=headers)
    _age_offboarding(db, acct, days=31)
    bad = [
        {**WRITTEN, "kind": "phone_call"},
        {**WRITTEN, "from_name": "  "},
        {**WRITTEN, "reference": ""},
        {**WRITTEN, "received_on": "2099-01-01"},
    ]
    for req in bad:
        r = client.post(f"/api/admin/accounts/{acct}/offboard/delete", json={"confirm_name": "Request Client", "written_request": req}, headers=headers)
        assert r.status_code == 422, (req, r.text)
    with db.begin() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM ledger_entries WHERE account_id = :a"), {"a": acct}).scalar_one() == 2
        payload = conn.execute(
            text("SELECT payload FROM audit_log WHERE action = 'client_offboard_delete' AND entity_id = :a"), {"a": acct}
        ).fetchall()
    assert payload == []
    ok = client.post(f"/api/admin/accounts/{acct}/offboard/delete", json={"confirm_name": "Request Client", "written_request": WRITTEN}, headers=headers)
    assert ok.status_code == 200, ok.text
    with db.begin() as conn:
        logged = conn.execute(
            text("SELECT payload FROM audit_log WHERE action = 'client_offboard_delete' AND entity_id = :a"), {"a": acct}
        ).scalar_one()
    logged = logged if isinstance(logged, dict) else __import__("json").loads(logged)
    assert logged["written_request"]["kind"] == "email"
    assert "FAKE COFFEE" not in str(logged)
