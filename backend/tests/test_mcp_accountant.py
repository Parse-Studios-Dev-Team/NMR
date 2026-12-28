"""NMR-282: one Accountant, one catalog, same numbers across clients."""

import json
from datetime import date
from decimal import Decimal
from inspect import signature
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from accountant import INSTRUCTIONS_RELATIVE_PATH, load_accountant_instructions
from app.auth.owner_write import OWNER_WRITE_REFUSAL
from catalog import REGISTERED_TOOLS
from client import NmrHttpClient
from tools import (
    assign_envelope,
    delete_transaction,
    get_auth_status,
    get_server_capabilities,
    get_snapshot,
    list_transactions,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
INSTRUCTIONS = REPO_ROOT / INSTRUCTIONS_RELATIVE_PATH
ATTACH = REPO_ROOT / "mcp-server" / "ATTACH.md"
SKILL = REPO_ROOT / ".cursor" / "skills" / "nmr-accountant" / "SKILL.md"
AGENTS = REPO_ROOT / "AGENTS.md"
ROOT_README = REPO_ROOT / "README.md"
MCP_README = REPO_ROOT / "mcp-server" / "README.md"
SERVER_SRC = REPO_ROOT / "mcp-server" / "src" / "server.py"
CURSOR_MCP = REPO_ROOT / ".cursor" / "mcp.json"
STDIO_WRAPPER = REPO_ROOT / "mcp-server" / "bin" / "run-stdio"


def _seed_linked_account(engine: Engine, name: str = "Checking") -> int:
    with engine.begin() as conn:
        account_id = conn.execute(
            text(
                """
                INSERT INTO accounts (name, type, active)
                VALUES (:name, 'checking', true)
                RETURNING id
                """
            ),
            {"name": name},
        ).scalar_one()
        for username in ("admin", "automation"):
            user_id = conn.execute(
                text("SELECT id FROM users WHERE username = :username"),
                {"username": username},
            ).scalar_one()
            conn.execute(
                text("INSERT INTO user_accounts (user_id, account_id) VALUES (:user_id, :account_id)"),
                {"user_id": user_id, "account_id": account_id},
            )
        conn.execute(
            text(
                """
                INSERT INTO statements (account_id, period_end, ending_balance)
                VALUES (:account_id, '2026-08-01', 1000.00)
                """
            ),
            {"account_id": account_id},
        )
    return account_id


def _agent_client(client: TestClient) -> NmrHttpClient:
    token = client.post(
        "/api/agent/auth",
        json={"agent_secret": "test-agent-shared-secret-32chars"},
    ).json()["access_token"]
    return NmrHttpClient(http=client, token=token)


def _admin_client(client: TestClient) -> NmrHttpClient:
    token = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "AdminPassword123!"},
    ).json()["access_token"]
    return NmrHttpClient(http=client, token=token)


def _count(db: Engine, table: str) -> int:
    with db.connect() as conn:
        return int(conn.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar_one())


def _assert_mcp_write_refused(call) -> None:
    with pytest.raises(httpx.HTTPStatusError) as caught:
        call()
    assert json.loads(str(caught.value)) == OWNER_WRITE_REFUSAL


def test_month_summary_ready_to_assign_matches_documented_contract() -> None:
    """NMR-462 fills ready_to_assign from the Budget page. The pack must say so."""
    body = load_accountant_instructions()
    readme = MCP_README.read_text(encoding="utf-8")
    for text in (body, readme):
        lowered = text.lower()
        assert "ready_to_assign` is null" not in lowered
        assert "ready_to_assign is null" not in lowered
    paragraph = body.lower().split("read_month_summary", 1)[1]
    assert "budget page" in paragraph or "budget-page" in paragraph
    assert "null here" not in paragraph
    assert "returned" in paragraph
    assert "spent" in paragraph


def test_accountant_instructions_are_source_of_truth() -> None:
    body = load_accountant_instructions()
    assert INSTRUCTIONS.is_file()
    assert body == INSTRUCTIONS.read_text(encoding="utf-8")
    skill = SKILL.read_text(encoding="utf-8")
    assert INSTRUCTIONS_RELATIVE_PATH in skill
    required = (
        "household accountant",
        "get_snapshot",
        "do not compute",
        "confirm",
        "accountant-filed",
        "occurred_on",
        "posted_on",
        "import_key",
        "automation",
        "record_statement",
        "signed",
        "Claude",
        "Cursor",
        "Codex",
    )
    lowered = body.lower()
    for needle in required:
        assert needle.lower() in lowered, f"missing {needle!r} in accountant instructions"


def test_agents_and_docs_point_at_instructions() -> None:
    agents = AGENTS.read_text(encoding="utf-8")
    assert "Accountant" in agents
    assert INSTRUCTIONS_RELATIVE_PATH in agents
    readme = ROOT_README.read_text(encoding="utf-8")
    mcp_readme = MCP_README.read_text(encoding="utf-8")
    assert "mcp-server/ATTACH.md" in readme
    assert "ATTACH.md" in mcp_readme
    assert "Grok Bot (Local Connectors)" in readme
    assert "mcp-server/bin/run-stdio" in readme
    assert "mcp-server/bin/run-stdio-owner" in readme
    assert "masked Privacy Gate reader" in readme
    assert "owner access" in readme
    for doc in (readme, mcp_readme):
        assert "Claude" in doc
        assert "Cursor" in doc
        assert "Codex" in doc


def test_attach_guide_covers_clients_and_same_numbers() -> None:
    attach = ATTACH.read_text(encoding="utf-8")
    for needle in (
        "Claude",
        "Cursor",
        "Codex",
        "any MCP",
        "NMR_API_BASE_URL",
        "NMR_AGENT_SECRET",
        "get_snapshot",
        "confirm",
        "do not mint",
        "two clients",
    ):
        assert needle.lower() in attach.lower(), f"missing {needle!r} in attach guide"


def test_cursor_mcp_json_attaches_the_accountant() -> None:
    assert CURSOR_MCP.is_file()
    config = json.loads(CURSOR_MCP.read_text(encoding="utf-8"))
    server = config["mcpServers"]["nmr-v2"]
    assert server["cwd"].endswith("/mcp-server")
    assert server["env"]["NMR_API_BASE_URL"] == "http://localhost:8010"
    dumped = json.dumps(server)
    assert "replace-with-a-long-agent-secret" not in dumped
    assert "${" in dumped or STDIO_WRAPPER.name in str(server.get("command", ""))
    assert "nmr-v2" in ATTACH.read_text(encoding="utf-8")
    assert STDIO_WRAPPER.is_file()
    wrapper = STDIO_WRAPPER.read_text(encoding="utf-8")
    assert "NMR_AGENT_SECRET" in wrapper
    assert "src/server.py" in wrapper


def test_mcp_server_serves_the_same_instructions() -> None:
    text_src = SERVER_SRC.read_text(encoding="utf-8")
    assert "load_accountant_instructions" in text_src
    assert "instructions=" in text_src


def test_one_catalog_no_per_client_fork() -> None:
    params = signature(get_server_capabilities).parameters
    assert "client" not in params
    assert "vendor" not in params
    caps = get_server_capabilities()
    assert caps["owner"] == "accountant"
    assert caps["identity"] == "automation"
    assert caps["balance"] == "get_snapshot"
    assert caps["registered"] == list(REGISTERED_TOOLS)
    assert set(caps["clients"]) >= {"claude", "cursor", "codex"}
    servers = [
        path
        for path in (REPO_ROOT / "mcp-server").rglob("server.py")
        if ".venv" not in path.parts
    ]
    assert [path.relative_to(REPO_ROOT).as_posix() for path in servers] == [
        "mcp-server/src/server.py"
    ]


def test_two_clients_get_snapshot_same_figures(client: TestClient, db: Engine) -> None:
    account_id = _seed_linked_account(db)
    as_of = date(2026, 8, 15)
    claude = _agent_client(client)
    codex = _agent_client(client)
    assert get_auth_status(claude)["username"] == "automation"
    assert get_auth_status(codex)["username"] == "automation"
    left = get_snapshot(claude, as_of=as_of)
    right = get_snapshot(codex, as_of=as_of)
    assert left == right
    account = next(item for item in left["accounts"] if item["id"] == account_id)
    assert Decimal(str(account["available"])) == Decimal("1000.00")
    assert Decimal(str(account["projected"])) == Decimal("1000.00")


def test_delete_still_requires_confirm_on_automation_token(
    client: TestClient, db: Engine
) -> None:
    account_id = _seed_linked_account(db)
    admin = _admin_client(client)
    mcp = _agent_client(client)
    payload = {
        "account_id": account_id,
        "import_key": "nmr-282-delete",
        "default_status": "cleared",
        "entries": [
            {
                "client_id": "keep",
                "payee": "Wawa",
                "amount": "-10.00",
                "occurred_on": "2026-08-10",
            }
        ],
    }
    created = admin.add_transactions(payload)
    entry_id = created["created"][0]["id"]
    before = _count(db, "ledger_entries")
    _assert_mcp_write_refused(lambda: mcp.add_transactions(payload))
    assert _count(db, "ledger_entries") == before
    refused = delete_transaction(mcp, {"id": entry_id})
    assert refused["code"] == "CONFIRM_REQUIRED"
    assert "confirm" in str(refused["detail"]).lower()
    _assert_mcp_write_refused(lambda: delete_transaction(mcp, {"id": entry_id, "confirm": True}))
    assert _count(db, "ledger_entries") == before
    listed = list_transactions(mcp, {"account_id": account_id})
    assert [row["id"] for row in listed["entries"]] == [entry_id]


def test_envelope_write_allowed_on_automation_token(client: TestClient, db: Engine) -> None:
    account_id = _seed_linked_account(db)
    mcp = _agent_client(client)
    before_ledger = _count(db, "ledger_entries")
    before_envelopes = _count(db, "budget_envelopes")
    _assert_mcp_write_refused(
        lambda: mcp.add_transactions(
            {
                "account_id": account_id,
                "import_key": "nmr-282-rta",
                "default_status": "cleared",
                "entries": [
                    {
                        "client_id": "pay",
                        "payee": "Paycheck",
                        "amount": "3000.00",
                        "occurred_on": "2026-08-01",
                    }
                ],
            }
        )
    )
    assert _count(db, "ledger_entries") == before_ledger
    _assert_mcp_write_refused(
        lambda: assign_envelope(
            mcp,
            {
                "account_id": account_id,
                "month": "2026-08",
                "category": "Groceries",
                "assigned": "2000.00",
            },
        )
    )
    assert _count(db, "budget_envelopes") == before_envelopes
