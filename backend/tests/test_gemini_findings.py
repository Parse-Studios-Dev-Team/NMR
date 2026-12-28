"""Regression tests for the Gemini review of ce823e6. Synthetic data only."""

from datetime import date
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError

from app.auth.password import hash_password
from app.domain.egress_mask import scrub_text

PASSWORD = "RolePassword123!"


def _admin_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _login(client: TestClient, username: str) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": username, "password": PASSWORD},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _insert_user(engine: Engine, username: str, role: str) -> int:
    with engine.begin() as conn:
        return int(
            conn.execute(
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
        )


def test_month_prompt_bands_amounts_counts_and_scores_and_ollama_stays_on_loopback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GEM-1: exact cents, raw ids, and a non-loopback Ollama host never leave the box."""
    from app.domain.generate import OllamaHostRefused, build_month_messages, ollama_url, post_ollama

    messages = build_month_messages(
        evidence=[
            {
                "id": 2,
                "kind": "history",
                "envelope_id": 10,
                "category": "Groceries ACCT1234567890",
                "previous_assigned": "800.00",
                "new_assigned": "1400.00",
                "month": "2026-08",
                "score": "1.26",
            }
        ],
        target_month="2026-09",
    )
    blob = "\n".join(item["content"] for item in messages)
    assert "1400.00" not in blob
    assert "800.00" not in blob
    assert "1400" not in blob
    assert "800" not in blob
    assert "1000-5000" in blob
    assert "500-1000" in blob
    assert "id=2" not in blob
    assert "envelope_id" not in blob
    assert "1234567890" not in blob
    assert "1.26" not in blob
    assert "1.3" in blob
    assert "row_count=1" not in blob
    assert "row_count=0-10" in blob

    for refused in ("http://10.1.2.3:11434", "http://ollama.example:11434", "http://0.0.0.0:11434"):
        monkeypatch.setenv("NMR_OLLAMA_URL", refused)
        with pytest.raises(OllamaHostRefused):
            ollama_url()
    monkeypatch.setenv("NMR_OLLAMA_URL", "http://127.0.0.1:9")
    assert ollama_url() == "http://127.0.0.1:9"
    monkeypatch.setenv("NMR_OLLAMA_URL", "http://localhost:11434/")
    assert ollama_url() == "http://localhost:11434"
    monkeypatch.setenv("NMR_OLLAMA_URL", "http://[::1]:11434")
    assert ollama_url() == "http://[::1]:11434"

    def _refuse_post(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("Ollama was contacted")

    monkeypatch.setattr("app.domain.generate.httpx.post", _refuse_post)
    monkeypatch.setattr("app.domain.generate.append_rag_log", lambda _row: None)
    monkeypatch.setenv("NMR_OLLAMA_URL", "http://10.9.8.7:11434")
    assert post_ollama([{"role": "user", "content": "x"}]) is None


def test_agent_and_automation_tokens_cannot_unmask_retro_plan(monkeypatch: pytest.MonkeyPatch) -> None:
    """GEM-2: masked=false still masks agent and automation tokens."""
    from app.auth.deps import get_current_user
    from app.auth.jwt import create_access_token
    from app.database import get_db
    from app.main import app
    from app.routers import retro_reconcile as route
    from tests.test_retro_reconcile_unit import _plan

    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql://postgres:postgres@127.0.0.1:5432/nmr_v2_test",
    )
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-for-testing-only-minimum-32-chars")

    class Conn:
        def rollback(self) -> None:
            return None

    monkeypatch.setattr(route, "build_plan", lambda db, uid, sel: _plan())
    app.dependency_overrides[get_db] = lambda: Conn()
    body = {
        "target_category": "Conveniences",
        "categories": ["Dining"],
    }
    try:
        cases = (
            ("owner", False, True),
            ("admin", False, True),
            ("super_admin", False, True),
        )
        for role, automation, agent in cases:
            app.dependency_overrides[get_current_user] = lambda role=role, automation=automation: {
                "id": 1,
                "role": role,
                "is_automation": automation,
            }
            token = create_access_token(1, agent=agent)
            response = TestClient(app).post(
                "/api/reconcile/retro/plan?masked=false",
                headers={"Authorization": f"Bearer {token}"},
                json=body,
            )
            assert response.status_code == 200, response.text
            assert response.json().get("masked") is True
            assert "4.37" not in response.text
            assert "6493" not in response.text

        app.dependency_overrides[get_current_user] = lambda: {
            "id": 1,
            "role": "owner",
            "is_automation": True,
        }
        password = create_access_token(1, agent=False)
        automation = TestClient(app).post(
            "/api/reconcile/retro/plan?masked=false",
            headers={"Authorization": f"Bearer {password}"},
            json=body,
        )
        assert automation.status_code == 200, automation.text
        assert automation.json().get("masked") is True

        app.dependency_overrides[get_current_user] = lambda: {
            "id": 1,
            "role": "owner",
            "is_automation": False,
        }
        interactive = TestClient(app).post(
            "/api/reconcile/retro/plan?masked=false",
            headers={"Authorization": f"Bearer {password}"},
            json=body,
        )
        assert interactive.status_code == 200, interactive.text
        assert interactive.json().get("masked", False) is False
    finally:
        app.dependency_overrides.clear()


def test_scrub_masks_glued_account_runs_and_does_not_leak_money_digits() -> None:
    """GEM-3: letter-glued account runs and cent amounts do not survive scrubbing."""
    account = scrub_text("ACCT1234567890")
    reference = scrub_text("paid Ref1234567890X today")
    money = scrub_text("total 123456.78 due")
    assert "1234567890" not in account
    assert "1234567890" not in reference
    assert "5678" not in money
    assert "123456.78" not in money
    assert "amount" in money
    assert scrub_text("Publix 2026-10-21 store 1234") == "Publix 2026-10-21 store 1234"


def test_admin_cannot_manage_an_equal_or_higher_role(client: TestClient, db: Engine) -> None:
    """GEM-6: an admin cannot edit, reset, or mint credentials for a peer or a super_admin."""
    _insert_user(db, "desk_admin", "admin")
    peer_id = _insert_user(db, "other_admin", "admin")
    editor_id = _insert_user(db, "desk_editor", "editor")
    headers = _login(client, "desk_admin")
    with db.connect() as conn:
        super_id = int(
            conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()
        )

    for user_id in (super_id, peer_id):
        patched = client.patch(
            f"/api/admin/users/{user_id}",
            headers=headers,
            json={"email": "taken@example.com"},
        )
        assert patched.status_code == 403, patched.text
        reset = client.post(f"/api/admin/users/{user_id}/password-reset", headers=headers)
        assert reset.status_code == 403, reset.text
        issued = client.post(f"/api/admin/users/{user_id}/agent-credential", headers=headers)
        assert issued.status_code == 403, issued.text
        revoked = client.delete(f"/api/admin/users/{user_id}/agent-credential", headers=headers)
        assert revoked.status_code == 403, revoked.text

    allowed = client.patch(
        f"/api/admin/users/{editor_id}",
        headers=headers,
        json={"email": "desk_editor@example.com"},
    )
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["email"] == "desk_editor@example.com"


def test_no_delete_caller_cannot_rewrite_amount_or_dates_before_a_match(
    client: TestClient, db: Engine
) -> None:
    """GEM-4: a caller who cannot delete cannot retouch a bank row and then match it away."""
    headers = _admin_headers(client)
    with db.begin() as conn:
        account_id = int(
            conn.execute(
                text(
                    """
                    INSERT INTO accounts (name, type, active)
                    VALUES ('Checking', 'checking', true)
                    RETURNING id
                    """
                )
            ).scalar_one()
        )
        admin_id = int(conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one())
        conn.execute(
            text("INSERT INTO user_accounts (user_id, account_id) VALUES (:user_id, :account_id)"),
            {"user_id": admin_id, "account_id": account_id},
        )
        conn.execute(
            text("UPDATE users SET deny_ledger_delete = true WHERE id = :user_id"),
            {"user_id": admin_id},
        )
    created = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": account_id,
            "amount": "-500.00",
            "occurred_on": "2026-08-10",
            "posted_on": "2026-08-10",
            "payee": "CITY WATER",
            "status": "cleared",
        },
    )
    assert created.status_code == 200, created.text
    entry_id = int(created.json()["entry"]["id"])
    for payload in (
        {"amount": "-5.00"},
        {"occurred_on": "2026-08-01"},
        {"posted_on": "2026-08-01"},
    ):
        refused = client.patch(f"/api/ledger/{entry_id}", headers=headers, json=payload)
        assert refused.status_code == 403, refused.text
        assert refused.json()["detail"] == "Access denied"
    same = client.patch(
        f"/api/ledger/{entry_id}",
        headers=headers,
        json={"amount": "-500.00", "payee": "City Water"},
    )
    assert same.status_code == 200, same.text
    entry = same.json()["entry"]
    assert entry["amount"] == "-500.00"
    assert entry["occurred_on"] == "2026-08-10"
    assert entry["posted_on"] == "2026-08-10"
    assert entry["payee"] == "City Water"


def _downgrade_rows(conn, account_id: int) -> tuple[int, int]:
    skipped_id = int(
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source
                )
                VALUES (:account_id, -40.00, '2026-08-03', 'Skipped Bill', 'skipped', 'manual')
                RETURNING id
                """
            ),
            {"account_id": account_id},
        ).scalar_one()
    )
    kept_id = int(
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, posted_on, payee, status, source
                )
                VALUES (
                    :account_id, -40.00, '2026-08-04', '2026-08-04',
                    'Kept Charge', 'cleared', 'manual'
                )
                RETURNING id
                """
            ),
            {"account_id": account_id},
        ).scalar_one()
    )
    absorbed_id = int(
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, posted_on, payee, status, source,
                    superseded_by
                )
                VALUES (
                    :account_id, -40.00, '2026-08-04', '2026-08-04',
                    'Absorbed Charge', 'skipped', 'import', :kept_id
                )
                RETURNING id
                """
            ),
            {"account_id": account_id, "kept_id": kept_id},
        ).scalar_one()
    )
    return skipped_id, absorbed_id


def test_occurrence_downgrade_refuses_matched_or_skipped_rows(db: Engine) -> None:
    """GEM-5: downgrade must not revive a skipped bill or count an absorbed bank row twice."""
    from app.migrations.occurrence_reconcile import DOWNGRADE_STATEMENTS

    with db.begin() as conn:
        account_id = int(
            conn.execute(
                text(
                    """
                    INSERT INTO accounts (name, type, active)
                    VALUES ('Checking', 'checking', true)
                    RETURNING id
                    """
                )
            ).scalar_one()
        )
        skipped_id, absorbed_id = _downgrade_rows(conn, account_id)

    with db.connect() as conn:
        trans = conn.begin()
        try:
            with pytest.raises(DBAPIError, match="Refusing to downgrade"):
                for statement in DOWNGRADE_STATEMENTS:
                    conn.execute(text(statement))
        finally:
            trans.rollback()

    with db.connect() as conn:
        rows = {
            int(row["id"]): row["status"]
            for row in conn.execute(
                text(
                    """
                    SELECT id, status
                    FROM ledger_entries
                    WHERE id IN (:skipped_id, :absorbed_id)
                    """
                ),
                {"skipped_id": skipped_id, "absorbed_id": absorbed_id},
            ).mappings()
        }
        assert rows[skipped_id] == "skipped"
        assert rows[absorbed_id] == "skipped"
        column = conn.execute(
            text(
                """
                SELECT 1
                FROM information_schema.columns
                WHERE table_schema = 'public'
                  AND table_name = 'ledger_entries'
                  AND column_name = 'superseded_by'
                """
            )
        ).scalar()
        assert column == 1


def test_occurrence_downgrade_runs_when_nothing_was_matched(db: Engine) -> None:
    """A database with no match or skip data can still leave this revision."""
    from app.migrations.occurrence_reconcile import DOWNGRADE_STATEMENTS, UPGRADE_STATEMENTS

    with db.begin() as conn:
        for statement in DOWNGRADE_STATEMENTS:
            conn.execute(text(statement))
        for statement in UPGRADE_STATEMENTS:
            conn.execute(text(statement))
        restored = conn.execute(
            text(
                """
                SELECT 1
                FROM information_schema.columns
                WHERE table_schema = 'public'
                  AND table_name = 'ledger_entries'
                  AND column_name = 'superseded_by'
                """
            )
        ).scalar()
        assert restored == 1


def test_export_reconcile_and_activity_skip_hidden_rows(db: Engine) -> None:
    """GEM-7: skipped and superseded rows stay out of export, reconcile, and activity."""
    from app.domain.activity_read import read_account_transactions, read_month_summary
    from app.domain.export import build_signed_export
    from app.domain.statement_reconcile import reconcile_statement

    with db.begin() as conn:
        account_id = int(
            conn.execute(
                text(
                    """
                    INSERT INTO accounts (name, type, active)
                    VALUES ('Checking', 'checking', true)
                    RETURNING id
                    """
                )
            ).scalar_one()
        )
        user_id = int(conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one())
        conn.execute(
            text("INSERT INTO user_accounts (user_id, account_id) VALUES (:user_id, :account_id)"),
            {"user_id": user_id, "account_id": account_id},
        )
        visible_id = int(
            conn.execute(
                text(
                    """
                    INSERT INTO ledger_entries (
                        account_id, amount, occurred_on, posted_on, payee, status, source
                    )
                    VALUES (
                        :account_id, -20.00, '2026-08-10', '2026-08-10',
                        'Visible Grocer', 'cleared', 'import'
                    )
                    RETURNING id
                    """
                ),
                {"account_id": account_id},
            ).scalar_one()
        )
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, posted_on, payee, status, source
                )
                VALUES (
                    :account_id, -15.00, '2026-08-11', '2026-08-11',
                    'Skipped Bill', 'skipped', 'manual'
                )
                """
            ),
            {"account_id": account_id},
        )
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, posted_on, payee, status, source,
                    superseded_by
                )
                VALUES (
                    :account_id, -20.00, '2026-08-10', '2026-08-10',
                    'Absorbed Charge', 'skipped', 'import', :visible_id
                )
                """
            ),
            {"account_id": account_id, "visible_id": visible_id},
        )
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, posted_on, payee, status, source
                )
                VALUES (
                    :account_id, 50.00, '2026-08-02', '2026-08-02',
                    'Payday', 'cleared', 'import'
                )
                """
            ),
            {"account_id": account_id},
        )
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries (
                    account_id, amount, occurred_on, payee, status, source
                )
                VALUES (
                    :account_id, 80.00, '2026-08-03', 'Skipped Payday', 'skipped', 'manual'
                )
                """
            ),
            {"account_id": account_id},
        )
        actor = {"id": user_id, "username": "admin", "role": "super_admin"}
        exported = build_signed_export(
            conn,
            actor,
            [account_id],
            date(2026, 8, 15),
            date(2026, 8, 1),
            date(2026, 8, 31),
        )
        reconciled = reconcile_statement(
            conn,
            user_id,
            account_id,
            period_start=date(2026, 8, 1),
            period_end=date(2026, 8, 31),
            opening_balance=Decimal("0.00"),
            closing_balance=Decimal("0.00"),
            statement="2026-08-10 Visible Grocer -20.00",
        )
        activity = read_account_transactions(
            conn,
            user_id,
            account_id,
            date_from=date(2026, 8, 1),
            date_to=date(2026, 8, 31),
        )
        summary = read_month_summary(conn, user_id, account_id, "2026-08")

    exported_payees = {row["payee"] for row in exported["ledger"]}
    unmatched = {row["payee"] for row in reconciled["unmatched_ledger"]}
    listed = {row["payee"] for row in activity["entries"]}
    for hidden in ("Skipped Bill", "Absorbed Charge", "Skipped Payday"):
        assert hidden not in exported_payees
        assert hidden not in unmatched
        assert hidden not in listed
    assert "Visible Grocer" in exported_payees
    assert "Visible Grocer" in listed
    assert "Visible Grocer" not in unmatched
    assert reconciled["matched_count"] == 1
    assert summary["income"] == "50.00"
