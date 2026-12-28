"""NMR-348: owner-only backup status; /health stays liveness."""

import json
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.domain.build_info import _backup_status
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.auth.password import hash_password

PASSWORD = "RolePassword123!"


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


def _write_status(path: Path) -> None:
    path.write_text(
        json.dumps(
            {
                "schema": "nmr.backup.status.v1",
                "last_success_id": "20260906T153001Z",
                "last_success_at": "2026-09-06T15:30:01Z",
                "last_error": None,
                "stale": False,
                "replicas": {"icloud": "ok"},
                "restored_ok": True,
            }
        ),
        encoding="utf-8",
    )


def test_health_stays_ok_when_backup_missing(client: TestClient, monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("NMR_BACKUP_STATUS_PATH", str(tmp_path / "missing.json"))
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "deployment": "customer"}


def test_ops_backup_404_when_never_run(client: TestClient, db: Engine, monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("NMR_BACKUP_STATUS_PATH", str(tmp_path / "status.json"))
    _insert_user(db, "house", "owner")
    headers = _login(client, "house")
    response = client.get("/api/ops/backup", headers=headers)
    assert response.status_code == 404


def test_owner_reads_backup_status(client: TestClient, db: Engine, monkeypatch, tmp_path: Path) -> None:
    status = tmp_path / "status.json"
    _write_status(status)
    monkeypatch.setenv("NMR_BACKUP_STATUS_PATH", str(status))
    _insert_user(db, "house", "owner")
    headers = _login(client, "house")
    response = client.get("/api/ops/backup", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["last_success_id"] == "20260906T153001Z"
    assert body["replicas"]["icloud"] == "ok"


def test_viewer_cannot_read_backup_status(client: TestClient, db: Engine, monkeypatch, tmp_path: Path) -> None:
    status = tmp_path / "status.json"
    _write_status(status)
    monkeypatch.setenv("NMR_BACKUP_STATUS_PATH", str(status))
    _insert_user(db, "reader", "viewer")
    headers = _login(client, "reader")
    response = client.get("/api/ops/backup", headers=headers)
    assert response.status_code == 403


_MARKERS = ("CURSOR_AGENT", "cursor.com/agents", "<picture", "pytest")


def _assert_no_internal_markers(payload: object) -> None:
    raw = json.dumps(payload)
    for marker in _MARKERS:
        assert marker not in raw
    assert "<" not in raw


def _poison_build_env(monkeypatch) -> None:
    monkeypatch.setenv("NMR_GIT_SHA", "9331ab6c0ffee1234567890abcdef")
    monkeypatch.setenv(
        "NMR_GIT_SUBJECT",
        "<!-- CURSOR_AGENT_PR_BODY_BEGIN --> https://cursor.com/agents/bc_test",
    )
    monkeypatch.setenv(
        "NMR_GIT_BODY",
        "<picture><div>pytest -q backend/tests</div></picture>",
    )
    monkeypatch.setenv("NMR_GIT_COMMITTED_AT", "2026-09-06T15:31:00+00:00")


def _clear_build_env(monkeypatch) -> None:
    for name in ("NMR_GIT_SHA", "NMR_GIT_SUBJECT", "NMR_GIT_BODY", "NMR_GIT_COMMITTED_AT"):
        monkeypatch.delenv(name, raising=False)


def test_viewer_cannot_read_system_info(client: TestClient, db: Engine, monkeypatch) -> None:
    _poison_build_env(monkeypatch)
    _insert_user(db, "reader", "viewer")
    headers = _login(client, "reader")
    response = client.get("/api/ops/build", headers=headers)
    assert response.status_code == 403
    _assert_no_internal_markers(response.json())


def test_editor_cannot_read_system_info(client: TestClient, db: Engine, monkeypatch) -> None:
    _poison_build_env(monkeypatch)
    _insert_user(db, "books", "editor")
    headers = _login(client, "books")
    response = client.get("/api/ops/build", headers=headers)
    assert response.status_code == 403


def test_owner_system_info_has_no_commit_text(
    client: TestClient, db: Engine, monkeypatch, tmp_path: Path
) -> None:
    _poison_build_env(monkeypatch)
    status = tmp_path / "status.json"
    status.write_text(
        json.dumps(
            {
                "last_success_at": "2026-09-06T15:30:01Z",
                "last_success_id": "20260906T153001Z",
                "stale": False,
                "last_error": "<picture>pytest CURSOR_AGENT https://cursor.com/agents/bc_test",
                "replicas": {"icloud": "<div>pytest</div>"},
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("NMR_BACKUP_STATUS_PATH", str(status))
    _insert_user(db, "house", "owner")
    headers = _login(client, "house")
    response = client.get("/api/ops/build", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"version", "build_date", "database", "backup"}
    assert body["version"] == "9331ab6"
    assert body["build_date"] == "2026-09-06T15:31:00Z"
    assert body["database"] == "ok"
    assert body["backup"] == {"status": "ok", "last_success_at": "2026-09-06T15:30:01Z"}
    _assert_no_internal_markers(body)


def test_admin_system_info_has_no_commit_text(client: TestClient, db: Engine, monkeypatch) -> None:
    _poison_build_env(monkeypatch)
    _insert_user(db, "houseadmin", "admin")
    headers = _login(client, "houseadmin")
    response = client.get("/api/ops/build", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["version"] == "9331ab6"
    assert body["database"] == "ok"
    assert "subject" not in body
    assert "body" not in body
    _assert_no_internal_markers(body)


def test_bootstrap_admin_reads_system_info(client: TestClient, monkeypatch) -> None:
    _poison_build_env(monkeypatch)
    headers = _login(client, "admin", "AdminPassword123!")
    response = client.get("/api/ops/build", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["version"] == "9331ab6"
    assert "subject" not in body
    assert "body" not in body
    _assert_no_internal_markers(body)


def test_system_info_ignores_git_commit_message(client: TestClient, db: Engine, monkeypatch) -> None:
    _clear_build_env(monkeypatch)
    _insert_user(db, "house", "owner")
    headers = _login(client, "house")
    response = client.get("/api/ops/build", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"version", "build_date", "database", "backup"}
    assert body["database"] == "ok"
    assert body["backup"]["status"] in {"ok", "stale", "none"}
    version = body["version"]
    assert version == "0.1.0" or (
        len(version) == 7 and all(ch in "0123456789abcdef" for ch in version)
    )
    _assert_no_internal_markers(body)


def test_last_error_without_a_pin_failure_stays_ok(monkeypatch, tmp_path: Path) -> None:
    path = tmp_path / "status.json"
    path.write_text(
        json.dumps(
            {
                "last_success_at": "2026-09-06T15:30:01Z",
                "stale": False,
                "last_error": "an old note that is not a pin failure",
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "app.domain.build_info.get_settings",
        lambda: SimpleNamespace(backup_status_path=str(path)),
    )
    assert _backup_status() == {"status": "ok", "last_success_at": "2026-09-06T15:30:01Z"}


def test_pin_failure_before_any_success_is_a_stale_alarm(monkeypatch, tmp_path: Path) -> None:
    path = tmp_path / "status.json"
    path.write_text(
        json.dumps(
            {
                "last_success_at": None,
                "stale": True,
                "pin_reason": "pin_ownership",
                "last_error": "backup recipient accepted record is not root-owned",
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "app.domain.build_info.get_settings",
        lambda: SimpleNamespace(backup_status_path=str(path)),
    )
    assert _backup_status() == {"status": "stale", "last_success_at": None}


def test_pin_failure_after_a_recent_success_stays_a_stale_alarm(monkeypatch, tmp_path: Path) -> None:
    path = tmp_path / "status.json"
    path.write_text(
        json.dumps(
            {
                "last_success_at": "2026-09-06T15:30:01Z",
                "stale": False,
                "pin_reason": "pin_mismatch",
                "last_error": "recipient cert does not match the root-owned backup pin",
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "app.domain.build_info.get_settings",
        lambda: SimpleNamespace(backup_status_path=str(path)),
    )
    assert _backup_status() == {"status": "stale", "last_success_at": "2026-09-06T15:30:01Z"}


def test_editor_cannot_read_backup_status(client: TestClient, db: Engine, monkeypatch, tmp_path: Path) -> None:
    status = tmp_path / "status.json"
    _write_status(status)
    monkeypatch.setenv("NMR_BACKUP_STATUS_PATH", str(status))
    _insert_user(db, "books", "editor")
    headers = _login(client, "books")
    response = client.get("/api/ops/backup", headers=headers)
    assert response.status_code == 403
