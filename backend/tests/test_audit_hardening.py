"""Audit hardening: provenance stamping, append-only audit_log, server-only approvals."""

import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.domain.ledger import AuditRejected, _write_audit


def _admin_id(conn) -> int:
    return conn.execute(text("SELECT id FROM users WHERE username = 'admin'")).scalar_one()


def test_trigger_stamps_provenance(engine, db) -> None:
    with engine.begin() as conn:
        uid = _admin_id(conn)
        conn.execute(text("SET LOCAL application_name = 'pytest-audit'"))
        _write_audit(conn, uid, "update", 1, {"amount": "1.00"})
        row = conn.execute(
            text("SELECT db_role, application_name FROM audit_log ORDER BY id DESC LIMIT 1")
        ).mappings().one()
    assert row["db_role"]
    assert row["application_name"] == "pytest-audit"


def test_audit_log_is_append_only(engine, db) -> None:
    with engine.begin() as conn:
        _write_audit(conn, _admin_id(conn), "update", 1, {"amount": "1.00"})
    for stmt in ("UPDATE audit_log SET action = 'x'", "DELETE FROM audit_log"):
        with pytest.raises(DBAPIError, match="append-only"):
            with engine.begin() as conn:
                conn.execute(text(stmt))


def test_raw_sql_forged_approval_rejected(engine, db) -> None:
    with pytest.raises(DBAPIError, match="approval record"):
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO audit_log (user_id, action, entity, entity_id, payload) "
                    "VALUES (:u, 'update', 'ledger_entry', 1, CAST(:p AS jsonb))"
                ),
                {"u": _admin_id(conn), "p": json.dumps({"approved_by": "the owner"})},
            )


def test_raw_sql_recategorize_rejected(engine, db) -> None:
    with pytest.raises(DBAPIError, match="recategorize"):
        with engine.begin() as conn:
            conn.execute(
                text("INSERT INTO audit_log (action, entity, entity_id) VALUES ('recategorize', 'ledger_entry', 1)")
            )


def test_write_audit_rejects_client_approval_and_recategorize(engine, db) -> None:
    with engine.begin() as conn:
        uid = _admin_id(conn)
        with pytest.raises(AuditRejected):
            _write_audit(conn, uid, "update", 1, {"approved_by": "the owner"})
        with pytest.raises(AuditRejected):
            _write_audit(conn, uid, "recategorize", 1, {})


def test_server_approval_sets_approved_by_once(engine, db) -> None:
    with engine.begin() as conn:
        uid = _admin_id(conn)
        appr = conn.execute(
            text("INSERT INTO approvals (approver_user_id, action) VALUES (:u, 'update') RETURNING id"),
            {"u": uid},
        ).scalar_one()
        _write_audit(conn, uid, "update", 1, {"amount": "2.00"}, approval_id=appr)
        row = conn.execute(
            text("SELECT payload, approval_id FROM audit_log ORDER BY id DESC LIMIT 1")
        ).mappings().one()
        assert row["payload"]["approved_by"] == "admin"
        assert row["approval_id"] == appr
        with pytest.raises(AuditRejected, match="already used"):
            _write_audit(conn, uid, "update", 1, {}, approval_id=appr)


@pytest.mark.parametrize(
    "body,status",
    [({"approved_by": "the owner"}, 400), ({"items": [{"approved_by_user_id": 1}]}, 400), ({"action": "recategorize"}, 403)],
)
def test_api_rejects_client_supplied_approval(client: TestClient, body, status) -> None:
    response = client.post("/api/auth/login", json={"username": "admin", "password": "x", **body})
    assert response.status_code == status
