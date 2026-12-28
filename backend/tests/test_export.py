"""NMR-281: signed JSON/PDF export. Same numbers as GET /api/snapshot."""

from datetime import date
from decimal import Decimal
from io import BytesIO

from fastapi.testclient import TestClient
from pypdf import PdfReader
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.auth.password import hash_password
from app.domain.export import canonical_bytes, verify_signed_export

PASSWORD = "RolePassword123!"
AS_OF = date(2026, 8, 15)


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


def _seed_account(engine: Engine, name: str, account_type: str, owner: str = "admin") -> int:
    with engine.begin() as conn:
        account_id = conn.execute(
            text(
                """
                INSERT INTO accounts (name, type, active)
                VALUES (:name, :type, true)
                RETURNING id
                """
            ),
            {"name": name, "type": account_type},
        ).scalar_one()
        user_id = conn.execute(
            text("SELECT id FROM users WHERE username = :username"),
            {"username": owner},
        ).scalar_one()
        conn.execute(
            text("INSERT INTO user_accounts (user_id, account_id) VALUES (:user_id, :account_id)"),
            {"user_id": user_id, "account_id": account_id},
        )
    return account_id


def _seed_books(client: TestClient, db: Engine) -> tuple[int, int]:
    checking = _seed_account(db, "Checking", "checking")
    savings = _seed_account(db, "Ally Savings", "savings")
    headers = _admin_headers(client)
    statement = client.post(
        "/api/statements",
        headers=headers,
        json={
            "account_id": checking,
            "period_end": "2026-08-01",
            "ending_balance": "1000.00",
        },
    )
    assert statement.status_code == 200, statement.text
    spent = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": checking,
            "amount": "-50.00",
            "occurred_on": "2026-08-02",
            "payee": "Wawa",
            "status": "cleared",
            "splits": [{"category": "Personal", "amount": "50.00"}],
        },
    )
    assert spent.status_code == 200, spent.text
    income = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": checking,
            "amount": "3000.00",
            "occurred_on": "2026-08-03",
            "payee": "Paycheck",
            "status": "cleared",
        },
    )
    assert income.status_code == 200, income.text
    assigned = client.put(
        "/api/envelopes",
        headers=headers,
        json={
            "account_id": checking,
            "month": "2026-08",
            "category": "Groceries",
            "assigned": "400.00",
        },
    )
    assert assigned.status_code == 200, assigned.text
    savings_stmt = client.post(
        "/api/statements",
        headers=headers,
        json={
            "account_id": savings,
            "period_end": "2026-08-01",
            "ending_balance": "2500.00",
        },
    )
    assert savings_stmt.status_code == 200, savings_stmt.text
    return checking, savings


def test_export_json_matches_snapshot_and_envelopes_for_selected_accounts(
    client: TestClient, db: Engine
) -> None:
    checking, savings = _seed_books(client, db)
    headers = _admin_headers(client)
    snapshot = client.get(
        "/api/snapshot",
        headers=headers,
        params={"as_of": AS_OF.isoformat(), "account_id": [checking]},
    )
    assert snapshot.status_code == 200, snapshot.text
    envelopes = client.get(
        "/api/envelopes",
        headers=headers,
        params={"account_id": checking, "month": "2026-08"},
    )
    assert envelopes.status_code == 200, envelopes.text

    exported = client.post(
        "/api/export",
        headers=headers,
        json={
            "account_ids": [checking],
            "as_of": AS_OF.isoformat(),
            "format": "json",
        },
    )
    assert exported.status_code == 200, exported.text
    assert exported.headers["content-type"].startswith("application/json")
    body = exported.json()
    assert body["schema"] == "nmr.export.v1"
    assert body["account_ids"] == [checking]
    assert savings not in body["account_ids"]
    assert [row["id"] for row in body["accounts"]] == [checking]
    assert Decimal(str(body["accounts"][0]["available"])) == Decimal(
        str(snapshot.json()["accounts"][0]["available"])
    )
    assert Decimal(str(body["accounts"][0]["projected"])) == Decimal(
        str(snapshot.json()["accounts"][0]["projected"])
    )
    assert Decimal(str(body["accounts"][0]["ready_to_assign"])) == Decimal(
        str(envelopes.json()["ready_to_assign"])
    )
    assert body["accounts"][0]["envelopes"] == envelopes.json()["envelopes"]
    assert body["generated_by"]["username"] == "admin"
    assert body["generated_at"]
    assert body["checksum"]
    assert body["signature"]
    assert verify_signed_export(body) is True


def test_export_omits_savings_unless_selected(client: TestClient, db: Engine) -> None:
    checking, savings = _seed_books(client, db)
    headers = _admin_headers(client)
    checking_only = client.post(
        "/api/export",
        headers=headers,
        json={"account_ids": [checking], "as_of": AS_OF.isoformat(), "format": "json"},
    ).json()
    names = {row["name"] for row in checking_only["accounts"]}
    assert names == {"Checking"}
    assert Decimal(str(checking_only["accounts"][0]["available"])) != Decimal("2500.00")

    both = client.post(
        "/api/export",
        headers=headers,
        json={"account_ids": [checking, savings], "as_of": AS_OF.isoformat(), "format": "json"},
    ).json()
    assert {row["name"] for row in both["accounts"]} == {"Checking", "Ally Savings"}


def test_viewer_cannot_generate_export(client: TestClient, db: Engine) -> None:
    checking, _savings = _seed_books(client, db)
    _insert_user(db, "reader", "viewer")
    _link(db, "reader", checking)
    headers = _login(client, "reader")
    listed = client.get("/api/snapshot", headers=headers, params={"account_id": checking})
    assert listed.status_code == 200
    exported = client.post(
        "/api/export",
        headers=headers,
        json={"account_ids": [checking], "as_of": AS_OF.isoformat(), "format": "json"},
    )
    assert exported.status_code == 403


def test_editor_cannot_generate_export(client: TestClient, db: Engine) -> None:
    checking, _savings = _seed_books(client, db)
    _insert_user(db, "books", "editor")
    _link(db, "books", checking)
    headers = _login(client, "books")
    exported = client.post(
        "/api/export",
        headers=headers,
        json={"account_ids": [checking], "as_of": AS_OF.isoformat(), "format": "json"},
    )
    assert exported.status_code == 403


def _agent_headers(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/agent/auth",
        json={"agent_secret": "test-agent-shared-secret-32chars"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _grant_automation(engine: Engine, account_id: int) -> None:
    with engine.begin() as conn:
        auto_id = conn.execute(text("SELECT id FROM users WHERE is_automation = true")).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO user_accounts (user_id, account_id)
                VALUES (:user_id, :account_id)
                ON CONFLICT DO NOTHING
                """
            ),
            {"user_id": auto_id, "account_id": account_id},
        )


def test_automation_token_can_export_pdf_matching_snapshot(
    client: TestClient, db: Engine
) -> None:
    checking, savings = _seed_books(client, db)
    _grant_automation(db, checking)
    _grant_automation(db, savings)
    headers = _agent_headers(client)

    me = client.get("/api/auth/me", headers=headers)
    assert me.status_code == 200, me.text
    assert me.json()["username"] == "automation"
    assert me.json()["role"] == "viewer"

    snapshot = client.get(
        "/api/snapshot",
        headers=headers,
        params={"as_of": AS_OF.isoformat(), "account_id": [checking]},
    )
    assert snapshot.status_code == 200, snapshot.text

    document = client.post(
        "/api/export",
        headers=headers,
        json={"account_ids": [checking], "as_of": AS_OF.isoformat(), "format": "json"},
    )
    assert document.status_code == 200, document.text
    body = document.json()
    assert body["generated_by"]["username"] == "automation"
    assert body["generated_by"]["role"] == "viewer"
    assert body["account_ids"] == [checking]
    assert savings not in body["account_ids"]
    assert body["date_from"] is None
    assert body["date_to"] is None
    assert body["cashflow"]["from"] == AS_OF.isoformat()
    assert body["cashflow"]["to"] == "2026-08-31"
    assert Decimal(str(body["accounts"][0]["available"])) == Decimal(
        str(snapshot.json()["accounts"][0]["available"])
    )
    assert Decimal(str(body["accounts"][0]["projected"])) == Decimal(
        str(snapshot.json()["accounts"][0]["projected"])
    )
    assert body["accounts"][0]["envelopes"] == snapshot.json()["accounts"][0]["envelopes"]

    pdf = client.post(
        "/api/export",
        headers=headers,
        json={"account_ids": [checking], "as_of": AS_OF.isoformat(), "format": "pdf"},
    )
    assert pdf.status_code == 200, pdf.text
    assert pdf.headers["content-type"].startswith("application/pdf")
    assert pdf.content.startswith(b"%PDF")
    text_layer = _pdf_text(pdf.content)
    assert body["accounts"][0]["available"] in text_layer
    assert "CURRENT BALANCE" in text_layer


def test_owner_can_generate_export(client: TestClient, db: Engine) -> None:
    checking = _seed_account(db, "Checking", "checking")
    _insert_user(db, "house", "owner")
    _link(db, "house", checking)
    headers = _login(client, "house")
    exported = client.post(
        "/api/export",
        headers=headers,
        json={"account_ids": [checking], "as_of": AS_OF.isoformat(), "format": "json"},
    )
    assert exported.status_code == 200, exported.text
    assert exported.json()["generated_by"]["username"] == "house"


def test_export_rejects_unlinked_account(client: TestClient, db: Engine) -> None:
    checking = _seed_account(db, "Checking", "checking")
    foreign = _seed_account(db, "Other", "checking")
    _insert_user(db, "house", "owner")
    _link(db, "house", checking)
    headers = _login(client, "house")
    exported = client.post(
        "/api/export",
        headers=headers,
        json={"account_ids": [foreign], "as_of": AS_OF.isoformat(), "format": "json"},
    )
    assert exported.status_code == 403


def test_tampered_export_fails_verify(client: TestClient, db: Engine) -> None:
    checking, _savings = _seed_books(client, db)
    headers = _admin_headers(client)
    body = client.post(
        "/api/export",
        headers=headers,
        json={"account_ids": [checking], "as_of": AS_OF.isoformat(), "format": "json"},
    ).json()
    assert verify_signed_export(body) is True
    body["accounts"][0]["available"] = "0.00"
    assert verify_signed_export(body) is False
    assert canonical_bytes(body)


def _pdf_text(raw: bytes) -> str:
    reader = PdfReader(BytesIO(raw))
    return "\n".join((page.extract_text() or "") for page in reader.pages)


def test_export_pdf_is_paper_theme_and_same_payload_numbers(
    client: TestClient, db: Engine
) -> None:
    checking, _savings = _seed_books(client, db)
    headers = _admin_headers(client)
    json_body = client.post(
        "/api/export",
        headers=headers,
        json={"account_ids": [checking], "as_of": AS_OF.isoformat(), "format": "json"},
    ).json()
    rendered = client.post("/api/export/pdf", headers=headers, json=json_body)
    assert rendered.status_code == 200, rendered.text
    assert rendered.headers["content-type"].startswith("application/pdf")
    assert rendered.content.startswith(b"%PDF")
    reader = PdfReader(BytesIO(rendered.content))
    assert len(reader.pages) == 1
    text_layer = _pdf_text(rendered.content)
    available = json_body["accounts"][0]["available"]
    rta = json_body["accounts"][0]["ready_to_assign"]
    assert available in text_layer
    assert "CURRENT BALANCE" in text_layer
    assert "SAFE TO SPEND" in text_layer
    assert "Projected cash flow" in text_layer
    assert "Checking" in text_layer
    assert "Groceries" in text_layer
    assert json_body["checksum"] in text_layer
    assert "HMAC-signed" in text_layer
    assert "Available" not in text_layer
    assert "Ready to assign" not in text_layer.lower()
    assert rta not in text_layer

    oneshot = client.post(
        "/api/export",
        headers=headers,
        json={"account_ids": [checking], "as_of": AS_OF.isoformat(), "format": "pdf"},
    )
    assert oneshot.status_code == 200, oneshot.text
    oneshot_reader = PdfReader(BytesIO(oneshot.content))
    assert len(oneshot_reader.pages) == 1
    oneshot_text = _pdf_text(oneshot.content)
    assert available in oneshot_text
    assert "CURRENT BALANCE" in oneshot_text
    assert rta not in oneshot_text


def test_optional_ledger_window_is_account_scoped(client: TestClient, db: Engine) -> None:
    checking, savings = _seed_books(client, db)
    headers = _admin_headers(client)
    client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": savings,
            "amount": "10.00",
            "occurred_on": "2026-08-04",
            "payee": "Interest",
            "status": "cleared",
        },
    )
    body = client.post(
        "/api/export",
        headers=headers,
        json={
            "account_ids": [checking],
            "as_of": AS_OF.isoformat(),
            "date_from": "2026-08-01",
            "date_to": "2026-08-31",
            "format": "json",
        },
    ).json()
    payees = {row["payee"] for row in body["ledger"]}
    assert "Wawa" in payees
    assert "Paycheck" in payees
    assert "Interest" not in payees
    assert all(row["account_id"] == checking for row in body["ledger"])


def test_export_pdf_remaining_includes_overspent_envelope(
    client: TestClient, db: Engine
) -> None:
    checking, _savings = _seed_books(client, db)
    headers = _admin_headers(client)
    overspent = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": checking,
            "amount": "-450.00",
            "occurred_on": "2026-08-10",
            "payee": "Costco",
            "status": "cleared",
            "splits": [{"category": "Groceries", "amount": "450.00"}],
        },
    )
    assert overspent.status_code == 200, overspent.text

    snapshot = client.get(
        "/api/snapshot",
        headers=headers,
        params={"as_of": AS_OF.isoformat(), "account_id": [checking]},
    )
    assert snapshot.status_code == 200, snapshot.text
    groceries = next(
        row
        for row in snapshot.json()["accounts"][0]["envelopes"]
        if row["category"] == "Groceries"
    )
    assert Decimal(str(groceries["remaining"])) < Decimal("0")

    exported = client.post(
        "/api/export",
        headers=headers,
        json={"account_ids": [checking], "as_of": AS_OF.isoformat(), "format": "json"},
    )
    assert exported.status_code == 200, exported.text
    body = exported.json()
    export_groceries = next(
        row for row in body["accounts"][0]["envelopes"] if row["category"] == "Groceries"
    )
    assert export_groceries == groceries
    assert Decimal(str(body["accounts"][0]["available"])) == Decimal(
        str(snapshot.json()["accounts"][0]["available"])
    )

    pdf = client.post(
        "/api/export",
        headers=headers,
        json={"account_ids": [checking], "as_of": AS_OF.isoformat(), "format": "pdf"},
    )
    assert pdf.status_code == 200, pdf.text
    text_layer = _pdf_text(pdf.content)
    assert "Groceries" in text_layer
    assert str(groceries["remaining"]) in text_layer
    assert str(groceries["assigned"]) in text_layer
    assert str(groceries["spent"]) in text_layer


def test_export_pdf_heroes_sum_selected_accounts(client: TestClient, db: Engine) -> None:
    checking, savings = _seed_books(client, db)
    headers = _admin_headers(client)
    body = client.post(
        "/api/export",
        headers=headers,
        json={"account_ids": [checking, savings], "as_of": AS_OF.isoformat(), "format": "json"},
    ).json()
    assert [row["name"] for row in body["accounts"]] == ["Checking", "Ally Savings"]
    household = sum(Decimal(str(row["available"])) for row in body["accounts"])
    checking_only = Decimal(str(body["accounts"][0]["available"]))
    assert household > checking_only
    assert Decimal(str(body["cashflow"]["points"][0]["projected"])) == household

    pdf = client.post(
        "/api/export",
        headers=headers,
        json={"account_ids": [checking, savings], "as_of": AS_OF.isoformat(), "format": "pdf"},
    )
    assert pdf.status_code == 200, pdf.text
    text_layer = _pdf_text(pdf.content)
    assert "Accounts 2" in text_layer
    assert str(household) in text_layer
    assert "Checking" in text_layer
    assert "Ally Savings" in text_layer


def test_export_pdf_skips_transfer_keeps_merchant_overspend(
    client: TestClient, db: Engine
) -> None:
    checking, savings = _seed_books(client, db)
    headers = _admin_headers(client)
    moved = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": checking,
            "amount": "-525.00",
            "occurred_on": "2026-08-12",
            "payee": "Transfer to Ally Savings",
            "status": "cleared",
            "transfer_account_id": savings,
            "splits": [{"category": "Transfer", "amount": "525.00"}],
        },
    )
    assert moved.status_code == 200, moved.text
    groceries = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": checking,
            "amount": "-450.00",
            "occurred_on": "2026-08-10",
            "payee": "Costco",
            "status": "cleared",
            "splits": [{"category": "Groceries", "amount": "450.00"}],
        },
    )
    assert groceries.status_code == 200, groceries.text

    body = client.post(
        "/api/export",
        headers=headers,
        json={"account_ids": [checking, savings], "as_of": AS_OF.isoformat(), "format": "json"},
    ).json()
    transfer = next(
        row
        for row in body["accounts"][0]["envelopes"]
        if row["category"] == "Transfer"
    )
    groceries_row = next(
        row
        for row in body["accounts"][0]["envelopes"]
        if row["category"] == "Groceries"
    )
    assert Decimal(str(transfer["remaining"])) < Decimal("0")
    assert Decimal(str(groceries_row["remaining"])) < Decimal("0")

    pdf = client.post(
        "/api/export",
        headers=headers,
        json={"account_ids": [checking, savings], "as_of": AS_OF.isoformat(), "format": "pdf"},
    )
    assert pdf.status_code == 200, pdf.text
    text_layer = _pdf_text(pdf.content)
    assert "Groceries" in text_layer
    assert str(groceries_row["remaining"]) in text_layer
    assert "Transfer" not in text_layer
    assert str(transfer["remaining"]) not in text_layer


def test_export_has_no_write_surface_for_outsider() -> None:
    from pathlib import Path

    src = Path(__file__).resolve().parents[1] / "app"
    blob = "\n".join(path.read_text() for path in src.rglob("*.py"))
    assert "/api/share" not in blob
    assert "public_registration" in blob
    assert "signed export" in blob.lower() or "nmr.export.v1" in blob
