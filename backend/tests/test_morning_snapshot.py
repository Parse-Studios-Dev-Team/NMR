"""NMR-543: one read-only morning snapshot matches the per-field endpoints.

An owner password session keeps exact cents and real category names.
Every other session, including an agent token, gets bands and distinct
Category-N tokens. The envelope list is not padded.
"""

import base64
import json
import re
from datetime import date
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

import privacy_gate
import server
from app.auth.owner_write import OWNER_WRITE_REFUSAL
from client import NmrHttpClient
import tools
from tools import morning_snapshot, present_morning_snapshot

_CENTS = re.compile(r"\d+\.\d{2}")
_CATEGORY_TOKEN = re.compile(r"^Category-\d+$")
_HANDLE_FLOOR = 2**30

PASSWORD = "EditorPassword123!"
TODAY = date(2026, 9, 10)


def _freeze(monkeypatch) -> None:
    def frozen() -> date:
        return TODAY

    for target in (
        "app.domain.balance.business_today",
        "app.domain.budget_math.business_today",
        "app.domain.projection.business_today",
        "app.domain.safe_to_assign.business_today",
        "app.domain.floor.business_today",
        "app.domain.floor_line.business_today",
        "app.routers.accounts.business_today",
        "app.routers.morning_snapshot.business_today",
    ):
        monkeypatch.setattr(target, frozen)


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
                VALUES (12, '2026-08-31', 1000.00)
                """
            )
        )


def _louis_session(client: TestClient) -> dict:
    """Login body. credential_id is the field the backend issued, not a JWT decode."""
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
    issued = client.post(
        f"/api/admin/users/{created.json()['id']}/agent-credential",
        headers=_admin_headers(client),
    )
    assert issued.status_code == 200, issued.text
    authed = client.post("/api/agent/auth", json={"agent_secret": issued.json()["agent_secret"]})
    assert authed.status_code == 200, authed.text
    return authed.json()


def _louis(client: TestClient) -> dict[str, str]:
    body = _louis_session(client)
    return {"Authorization": f"Bearer {body['access_token']}"}


def _mcp_from_login(http: TestClient, body: dict) -> NmrHttpClient:
    return NmrHttpClient(http=http, token=body["access_token"], credential_id=body["credential_id"])


def _book(client: TestClient, headers: dict[str, str]) -> None:
    paycheck = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": 12,
            "amount": "500.00",
            "occurred_on": "2026-09-01",
            "posted_on": "2026-09-01",
            "payee": "Demo Pay",
            "status": "cleared",
            "splits": [{"category": "Income", "amount": "500.00"}],
        },
    )
    assert paycheck.status_code == 200, paycheck.text
    groceries = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": 12,
            "amount": "-80.00",
            "occurred_on": "2026-09-02",
            "posted_on": "2026-09-02",
            "payee": "Demo Market",
            "status": "cleared",
            "splits": [{"category": "Groceries", "amount": "80.00"}],
        },
    )
    assert groceries.status_code == 200, groceries.text
    bill = client.post(
        "/api/ledger",
        headers=headers,
        json={
            "account_id": 12,
            "amount": "-200.00",
            "occurred_on": "2026-09-20",
            "payee": "Demo Electric",
            "status": "planned",
            "splits": [{"category": "Utilities", "amount": "200.00"}],
        },
    )
    assert bill.status_code == 200, bill.text
    assigned = client.put(
        "/api/envelopes",
        headers=headers,
        json={
            "account_id": 12,
            "month": "2026-09",
            "category": "Groceries",
            "assigned": "50.00",
        },
    )
    assert assigned.status_code == 200, assigned.text


def _louis_password(client: TestClient) -> dict[str, str]:
    token = client.post(
        "/api/auth/login",
        json={"username": "louis", "password": PASSWORD},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _assert_editor_agent_writes_refused(
    client: TestClient, louis: dict[str, str], db: Engine
) -> None:
    """Account 13 and envelopes stay refused, and a password editor cannot write 11 or 12.

    The snapshot tests compare the owner's books, so this helper adds no row.
    """
    before = _ledger_ids(db)
    with db.connect() as conn:
        envelopes = int(conn.execute(text("SELECT COUNT(*) FROM budget_envelopes")).scalar_one())
    ledger = client.post(
        "/api/ledger",
        headers=louis,
        json={
            "account_id": 13,
            "amount": "500.00",
            "occurred_on": "2026-09-01",
            "posted_on": "2026-09-01",
            "payee": "Demo Pay",
            "status": "cleared",
            "splits": [{"category": "Income", "amount": "500.00"}],
        },
    )
    assert ledger.status_code == 403, ledger.text
    assert ledger.json() == OWNER_WRITE_REFUSAL

    password = _louis_password(client)
    probes: list[int] = []
    with db.begin() as conn:
        for account_id in (11, 12):
            entry_id = conn.execute(
                text(
                    """
                    INSERT INTO ledger_entries (account_id, amount, occurred_on, payee, status, source)
                    VALUES (:account_id, -1.00, '2026-09-01', 'Password Probe', 'planned', 'manual')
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
                    "amount": "-4.00",
                    "occurred_on": "2026-09-02",
                    "payee": "Password Post",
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
    finally:
        with db.begin() as conn:
            for entry_id in probes:
                conn.execute(text("DELETE FROM ledger_entries WHERE id = :id"), {"id": entry_id})

    assigned = client.put(
        "/api/envelopes",
        headers=louis,
        json={
            "account_id": 13,
            "month": "2026-09",
            "category": "Groceries",
            "assigned": "50.00",
        },
    )
    assert assigned.status_code == 403, assigned.text
    assert assigned.json() == OWNER_WRITE_REFUSAL
    assert _ledger_ids(db) == before
    with db.connect() as conn:
        assert int(conn.execute(text("SELECT COUNT(*) FROM budget_envelopes")).scalar_one()) == envelopes


def _ledger_ids(db: Engine) -> list[int]:
    with db.connect() as conn:
        rows = conn.execute(text("SELECT id FROM ledger_entries ORDER BY id")).scalars().all()
    return [int(row) for row in rows]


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


def test_owner_morning_snapshot_matches_balance_envelopes_and_projection(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _freeze(monkeypatch)
    _seed_household(db)
    louis = _louis(client)
    headers = _owner(client, db)
    _book(client, headers)
    _assert_editor_agent_writes_refused(client, louis, db)
    before = _ledger_ids(db)

    snapshot = client.get("/api/accounts/12/morning-snapshot", headers=headers)
    assert snapshot.status_code == 200, snapshot.text
    body = snapshot.json()
    assert _ledger_ids(db) == before

    balance = client.get("/api/accounts/12/balance", headers=headers)
    assert balance.status_code == 200, balance.text
    envelopes = client.get(
        "/api/envelopes",
        headers=headers,
        params={"account_id": 12, "month": "2026-09"},
    )
    assert envelopes.status_code == 200, envelopes.text
    projection = client.get("/api/projection", headers=headers, params={"account_id": 12})
    assert projection.status_code == 200, projection.text

    balance_body = balance.json()
    envelope_body = envelopes.json()
    projection_body = projection.json()
    assert body["account_id"] == 12
    assert body["as_of"] == TODAY.isoformat()
    assert body["month"] == "2026-09"
    assert body["available"] == balance_body["available"]
    assert body["projected"] == balance_body["projected"]
    assert Decimal(body["available"]) == Decimal("1420.00")
    assert body["ready_to_assign"] == envelope_body["ready_to_assign"]
    assert body["held_for_next_rent"] == envelope_body["held_for_next_rent"]
    assert body["safe_to_assign"] == envelope_body["safe_to_assign"]
    assert body["low_point"] == projection_body["summary"]["low_point"]
    assert body["low_point"]["date"]
    assert body["low_point"]["projected"]

    by_category = {row["category"]: row for row in envelope_body["envelopes"]}
    groceries = by_category["Groceries"]
    assert Decimal(groceries["remaining"]) < 0
    snap_groceries = next(row for row in body["envelopes"] if row["category"] == "Groceries")
    assert snap_groceries["assigned"] == groceries["assigned"]
    assert snap_groceries["spent"] == groceries["spent"]
    assert snap_groceries["remaining"] == groceries["remaining"]
    assert Decimal(snap_groceries["over"]) == -Decimal(groceries["remaining"])
    assert set(snap_groceries) == {"category", "assigned", "spent", "remaining", "over"}

    for row in body["envelopes"]:
        source = by_category[row["category"]]
        assert row["assigned"] == source["assigned"]
        assert row["spent"] == source["spent"]
        assert row["remaining"] == source["remaining"]
        remaining = Decimal(source["remaining"])
        expected_over = -remaining if remaining < 0 else Decimal("0.00")
        assert Decimal(row["over"]) == expected_over

    louis_view = client.get("/api/mcp/accounts/12/morning-snapshot", headers=louis)
    assert louis_view.status_code == 200, louis_view.text
    masked = louis_view.json()
    blob = json.dumps(masked)
    assert "1420.00" not in blob
    _assert_no_exact_leak(blob, "Demo Market", "Demo Pay", "Demo Electric")
    assert masked["available"] == {"status": privacy_gate._amount_band(body["available"])}
    assert masked["low_point"]["date"] == body["low_point"]["date"]
    assert masked["low_point"]["status"] == privacy_gate._amount_band(body["low_point"]["projected"])
    _assert_masked_envelopes(masked, body)
    again = client.get("/api/mcp/accounts/12/morning-snapshot", headers=louis)
    assert again.status_code == 200, again.text
    assert again.json()["envelopes"][0]["category"] == masked["envelopes"][0]["category"]


def test_morning_snapshot_refuses_business_account_13(client: TestClient, db: Engine, monkeypatch) -> None:
    _freeze(monkeypatch)
    _seed_household(db)
    headers = _louis(client)
    refused = client.get("/api/mcp/accounts/13/morning-snapshot", headers=headers)
    assert refused.status_code == 403
    assert refused.json()["detail"] == "Access denied"
    missing = client.get("/api/mcp/accounts/99/morning-snapshot", headers=headers)
    assert missing.status_code == 403


def test_morning_snapshot_allows_personal_savings(client: TestClient, db: Engine, monkeypatch) -> None:
    _freeze(monkeypatch)
    _seed_household(db)
    headers = _louis(client)
    allowed = client.get("/api/mcp/accounts/11/morning-snapshot", headers=headers)
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["account_id"] == 11


class _GateBlocked(Exception):
    def __init__(self, kinds: list[str]) -> None:
        self.kinds = kinds


class _FakeEgress:
    EgressBlocked = _GateBlocked

    @staticmethod
    def mask_outbound(scope, payload, runs_root=None, rows=None, purpose="", keep=None, cells=None):
        del scope, runs_root, rows, purpose, keep, cells

        def walk(obj):
            if isinstance(obj, dict):
                return {
                    key: ("Vendor-1" if key == "payee" and isinstance(value, str) else walk(value))
                    for key, value in obj.items()
                }
            if isinstance(obj, list):
                return [walk(item) for item in obj]
            return obj

        return walk(payload)


def _assert_no_exact_leak(blob: str, *payees: str) -> None:
    for payee in payees:
        assert payee not in blob
    assert "payee" not in blob
    assert "entry_id" not in blob
    assert _CENTS.search(blob) is None


def _assert_masked_envelopes(masked: dict, exact: dict) -> None:
    """Non-owners see distinct category tokens, a count band, and no real names."""
    real = [row["category"] for row in exact["envelopes"] if isinstance(row, dict)]
    assert real
    blob = json.dumps(masked)
    for name in real:
        assert name not in blob
    rows = masked["envelopes"]
    assert len(rows) == len(real)
    seen: list[str | int] = []
    categories: list[str] = []
    for row in rows:
        assert set(row) == {"id", "category", "status"}
        ident = row["id"]
        if isinstance(ident, str):
            assert not ident.isdigit()
        else:
            assert type(ident) is int and ident >= _HANDLE_FLOOR
        assert _CATEGORY_TOKEN.fullmatch(row["category"])
        assert row["status"] == "masked"
        folded = row["category"].casefold()
        for name in real:
            assert name.casefold() not in folded
        seen.append(row["id"])
        categories.append(row["category"])
    assert len(set(seen)) == len(seen)
    assert len(set(categories)) == len(set(real))
    assert masked["envelope_count"] == {"status": privacy_gate._count_range(len(real))}
    assert masked["envelope_count"]["status"] != str(len(real))


def test_mcp_morning_snapshot_returns_bands_and_statuses(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _freeze(monkeypatch)
    _seed_household(db)
    session = _louis_session(client)
    headers = {"Authorization": f"Bearer {session['access_token']}"}
    owner = _owner(client, db)
    _book(client, owner)
    _assert_editor_agent_writes_refused(client, headers, db)
    http = client.get("/api/accounts/12/morning-snapshot", headers=owner)
    assert http.status_code == 200, http.text
    exact = http.json()
    assert _CENTS.search(exact["available"])
    masked = morning_snapshot(_mcp_from_login(client, session), {"account_id": 12})
    assert masked["date"] == exact["as_of"]
    assert masked["month"] == exact["month"]
    assert masked["available"] == {"status": privacy_gate._amount_band(exact["available"])}
    assert masked["projected"] == {"status": privacy_gate._amount_band(exact["projected"])}
    assert masked["low_point"]["date"] == exact["low_point"]["date"]
    assert masked["low_point"]["status"] == privacy_gate._amount_band(exact["low_point"]["projected"])
    assert masked["floor"]["status"] in {"floor_ok", "below_floor"}
    _assert_masked_envelopes(masked, exact)
    _assert_no_exact_leak(json.dumps(masked), "Demo Market", "Demo Pay", "Demo Electric")
    reduced = present_morning_snapshot(exact)
    _assert_masked_envelopes(reduced, exact)
    _assert_no_exact_leak(json.dumps(reduced), "Demo Market", "Demo Pay", "Demo Electric")


def test_masked_mcp_morning_snapshot_leaks_no_payee_cent_or_row_id(
    client: TestClient, db: Engine, monkeypatch, tmp_path
) -> None:
    _freeze(monkeypatch)
    _seed_household(db)
    session = _louis_session(client)
    headers = {"Authorization": f"Bearer {session['access_token']}"}
    owner = _owner(client, db)
    _book(client, owner)
    _assert_editor_agent_writes_refused(client, headers, db)
    http_client = _mcp_from_login(client, session)
    monkeypatch.delenv("NMR_SESSION_AUDIENCE", raising=False)
    monkeypatch.setenv("PARSE_PRIVACY_ROOT", str(tmp_path / "privacy"))
    monkeypatch.delenv("PARSE_VAULT_KEY_FILE", raising=False)
    monkeypatch.setattr(privacy_gate, "egress", lambda: _FakeEgress)
    monkeypatch.setenv(
        "NMR_HANDLE_KEYS",
        "k1:" + base64.b64encode(b"\x33" * 32).decode("ascii"),
    )
    monkeypatch.setenv("NMR_HANDLE_ACTIVE_KEY_ID", "k1")
    privacy_gate.bind_client(http_client)
    try:
        shaped = morning_snapshot(http_client, {"account_id": 12})
        result = server._tool_call_result("morning_snapshot", shaped)
    finally:
        privacy_gate.bind_client(None)
    text = result[0].text
    seen = json.loads(text)
    assert seen["available"]["status"] == shaped["available"]["status"]
    shaped_day = str(shaped["low_point"]["date"])
    assert seen["low_point"]["date"] == shaped_day[:7]
    if len(shaped_day) > 7:
        assert shaped_day not in text
    assert seen["floor"]["status"] == shaped["floor"]["status"]
    assert seen["envelopes"] == shaped["envelopes"]
    _assert_no_exact_leak(text, "Demo Market", "Demo Pay", "Demo Electric")


def _automation_headers(client: TestClient, db: Engine) -> dict[str, str]:
    with db.begin() as conn:
        auto_id = conn.execute(text("SELECT id FROM users WHERE is_automation = true")).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO user_accounts (user_id, account_id)
                VALUES (:user_id, 11), (:user_id, 12)
                ON CONFLICT (user_id, account_id) DO NOTHING
                """
            ),
            {"user_id": auto_id},
        )
    authed = client.post("/api/agent/auth", json={"agent_secret": "test-agent-shared-secret-32chars"})
    assert authed.status_code == 200, authed.text
    return {"Authorization": f"Bearer {authed.json()['access_token']}"}


def test_automation_token_morning_snapshot_is_masked(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _freeze(monkeypatch)
    _seed_household(db)
    _book(client, _owner(client, db))
    headers = _automation_headers(client, db)
    response = client.get("/api/mcp/accounts/12/morning-snapshot", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    blob = json.dumps(body)
    _assert_no_exact_leak(blob)
    assert isinstance(body["available"], dict)
    assert isinstance(body["available"]["status"], str)
    assert _CENTS.search(body["available"]["status"]) is None
    assert body["envelopes"]
    assert {row["status"] for row in body["envelopes"]} == {"masked"}
    assert all(_CATEGORY_TOKEN.fullmatch(row["category"]) for row in body["envelopes"])
    assert len({row["category"] for row in body["envelopes"]}) == len(body["envelopes"])
    assert body["envelope_count"]["status"] == privacy_gate._count_range(len(body["envelopes"]))
    token = headers["Authorization"].removeprefix("Bearer ")
    tool = morning_snapshot(NmrHttpClient(http=client, token=token), {"account_id": 12})
    tool_blob = json.dumps(tool)
    assert tool.get("code") != "REQUEST_FAILED"
    assert tool.get("status") != 500
    _assert_no_exact_leak(tool_blob)
    assert len(tool["envelopes"]) == len(body["envelopes"])
    assert {row["status"] for row in tool["envelopes"]} == {"masked"}


class _SnapshotClient:
    def __init__(self, body: dict, caller_id: str) -> None:
        self.body = body
        self.caller_id = caller_id

    def get_morning_snapshot(self, account_id: int) -> dict:
        del account_id
        return json.loads(json.dumps(self.body))


_PARTIAL = {
    "account_id": 12,
    "as_of": "2026-09-10",
    "month": "2026-09",
    "available": {"status": "1000-5000"},
    "projected": "1420.00",
    "envelopes": [
        {
            "category": "Groceries",
            "remaining": "-30.00",
            "id": 7,
            "payee": "Demo Market",
        }
    ],
    "low_point": {"date": "2026-09-20", "projected": "900.00", "id": 8},
    "ready_to_assign": "450.00",
    "held_for_next_rent": "10.00",
    "safe_to_assign": {"amount": "400.00", "floor": "50.00"},
    "payee": "Demo Market",
    "entry_id": 99,
}

_BANDED = {
    "account_id": 12,
    "as_of": "2026-09-10",
    "month": "2026-09",
    "available": {"status": "1000-5000"},
    "projected": {"status": "1000-5000"},
    "envelopes": [
        {"category": "Groceries", "remaining": "-30.00", "payee": "Demo Market", "id": 7},
        {"category": "Utilities", "remaining": "10.00", "id": 8},
    ],
    "low_point": {"date": "2026-09-20", "status": "500-1000"},
    "ready_to_assign": {"status": "100-500"},
    "held_for_next_rent": "0-10",
    "safe_to_assign": {"amount": "100-500", "floor": "50-100"},
    "payee": "Demo Electric",
    "entry_id": 42,
}


def _assert_tool_hides_partial(masked: dict, *names: str) -> None:
    blob = json.dumps(masked)
    for name in names:
        assert name not in blob
    _assert_no_exact_leak(blob, "Demo Market", "Demo Electric")
    assert "entry_id" not in blob
    assert "payee" not in blob
    rows = masked["envelopes"]
    assert rows
    assert len(rows) == len({row["category"] for row in rows})
    for row in rows:
        assert set(row) == {"id", "category", "status"}
        assert _CATEGORY_TOKEN.fullmatch(row["category"])
        assert row["status"] == "masked"
        assert row["id"] not in {7, 8, 42, 99}


def test_tool_masks_partially_banded_and_fully_banded_bodies() -> None:
    partial = morning_snapshot(_SnapshotClient(_PARTIAL, "partial"), {"account_id": 12})
    _assert_tool_hides_partial(partial, "Groceries")
    assert partial["projected"] == {"status": privacy_gate._amount_band("1420.00")}
    assert "1420.00" not in json.dumps(partial)
    banded = morning_snapshot(_SnapshotClient(_BANDED, "banded"), {"account_id": 12})
    _assert_tool_hides_partial(banded, "Groceries", "Utilities")
    assert banded["available"] == {"status": "1000-5000"}
    assert banded["held_for_next_rent"] == {"status": "0-10"}
    assert banded["floor"]["status"] == "unknown"


def test_category_token_tables_are_per_caller() -> None:
    tools._category_tokens.clear()
    groceries = {
        "account_id": 1,
        "as_of": "2026-09-10",
        "month": "2026-09",
        "available": "10.00",
        "projected": "10.00",
        "envelopes": [{"category": "Groceries", "remaining": "-1.00"}],
        "low_point": {"date": "2026-09-20", "projected": "1.00"},
        "ready_to_assign": "1.00",
        "held_for_next_rent": "1.00",
        "safe_to_assign": {"amount": "1.00", "floor": "1.00"},
    }
    utilities = json.loads(json.dumps(groceries))
    utilities["envelopes"] = [{"category": "Utilities", "remaining": "-2.00"}]
    present_morning_snapshot(groceries, caller="alice")
    present_morning_snapshot(utilities, caller="bob")
    alice = tools._category_tokens["alice"]
    bob = tools._category_tokens["bob"]
    assert alice["Groceries"] == "Category-1"
    assert bob["Utilities"] == "Category-1"
    assert "Utilities" not in alice
    assert "Groceries" not in bob
    assert "Groceries" not in tools._category_tokens
    assert "Utilities" not in tools._category_tokens


def test_empty_and_nonempty_windows_match(
    client: TestClient, db: Engine, monkeypatch
) -> None:
    _freeze(monkeypatch)
    _seed_household(db)
    headers = _louis(client)
    owner = _owner(client, db)
    _book(client, owner)
    _assert_editor_agent_writes_refused(client, headers, db)
    empty = client.get("/api/mcp/accounts/11/morning-snapshot", headers=headers)
    full = client.get("/api/mcp/accounts/12/morning-snapshot", headers=headers)
    assert empty.status_code == 200, empty.text
    assert full.status_code == 200, full.text
    empty_body = empty.json()
    full_body = full.json()
    exact = client.get("/api/accounts/12/morning-snapshot", headers=owner)
    assert exact.status_code == 200, exact.text
    assert exact.json()["envelopes"]
    assert len(exact.json()["envelopes"]) < 10

    def slot_shape(body: dict) -> list[dict[str, str]]:
        return [
            {"category": row["category"], "status": row["status"]}
            for row in body["envelopes"]
        ]

    assert empty_body["envelopes"] == []
    assert len(full_body["envelopes"]) == len(exact.json()["envelopes"])
    assert all(_CATEGORY_TOKEN.fullmatch(row["category"]) for row in full_body["envelopes"])
    assert empty_body["envelope_count"]["status"] == "0-10"
    assert full_body["envelope_count"]["status"] == privacy_gate._count_range(
        len(full_body["envelopes"])
    )
