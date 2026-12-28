"""Optional intent on every tool, and a local-only send_feedback log.

Intent is a caller's reason. It is not an authorization input and it is not
written to an audit log. send_feedback appends a JSONL line on this host
after the same sign-in as the other write tools. Notes that contain a number
or an account detail are rejected. Fictional values only.
"""

from __future__ import annotations

import ast
import json
import socket
from pathlib import Path

import httpx
import pytest

import local_read
import personal_mode
from catalog import TOOL_CATALOG

INTENT_MAX = 120
FAKE_PAYEE = "Harbor Lane Bakery"
FAKE_OTHER_PAYEE = "Northwind Market"
FAKE_AMOUNT = "84.27"
FAKE_ACCOUNT = "123456789"


def _error(server, name: str, arguments: dict) -> dict:
    with pytest.raises(server._ToolCallError) as caught:
        server._call_tool(name, arguments)
    return json.loads(str(caught.value))


def _text(result) -> str:
    block = result[0] if isinstance(result, list) else result[0][0]
    return block.text


class _Owner:
    credential_id = "suite-credential"

    def me(self) -> dict:
        return {"id": 1, "username": "ada", "role": "owner", "is_automation": False}


def _owner_http(seen: list[dict]) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/auth/me":
            return httpx.Response(200, json=_Owner().me())
        if request.url.path == "/api/ledger/batch":
            seen.append(json.loads(request.content.decode()))
            return httpx.Response(200, json={"inserted": 0, "entries": []})
        raise AssertionError(f"unexpected request {request.method} {request.url.path}")

    return httpx.Client(base_url="http://nmr.invalid", transport=httpx.MockTransport(handler))


def test_only_send_feedback_advertises_intent() -> None:
    from server import tool_definitions

    tools = list(tool_definitions())
    names = [tool.name for tool in tools]
    assert names[-1] == "send_feedback"
    assert len(names) == len(set(names))
    for tool in tools[:-1]:
        assert "intent" not in (tool.inputSchema.get("properties") or {})
    feedback = tools[-1].inputSchema
    intent = feedback["properties"]["intent"]
    assert intent["type"] == "string"
    assert intent["maxLength"] == INTENT_MAX
    assert "intent" not in feedback.get("required", [])
    description = intent["description"]
    assert description == "Optional reason for this call; it does not change authorization."
    assert description.count(".") == 1
    assert feedback["required"] == ["kind", "tool", "note"]
    assert feedback["properties"]["kind"]["enum"] == [
        "bug",
        "wrong_answer",
        "confusing",
        "slow",
        "other",
    ]
    assert feedback["properties"]["note"]["maxLength"] == 200
    feedback_text = (tools[-1].description or "").lower()
    assert "200" in feedback_text
    assert "bug" in feedback_text
    assert "wrong_answer" in feedback_text
    assert "confusing" in feedback_text
    assert "slow" in feedback_text
    assert "other" in feedback_text
    assert "reject" in feedback_text
    assert "local" in feedback_text
    assert "payee" in feedback_text
    assert "stripped" not in feedback_text


def test_intent_is_not_a_privacy_gate_schema_key() -> None:
    """Advertising intent must not add it to the gate's allowlisted keys."""
    import privacy_gate

    for spec in TOOL_CATALOG:
        properties = (spec.get("inputSchema") or {}).get("properties") or {}
        assert "intent" not in properties
    assert "intent" not in privacy_gate._SCHEMA_KEYS


def test_intent_is_not_forwarded_on_add_transactions(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import privacy_gate
    import server
    from client import NmrHttpClient

    seen: list[dict] = []
    audit = tmp_path / "privacy" / "egress.log"
    audit.parent.mkdir(parents=True)
    audit.write_text("existing\n", encoding="utf-8")
    monkeypatch.setenv("PARSE_PRIVACY_ROOT", str(tmp_path / "privacy"))
    monkeypatch.setenv("NMR_SESSION_AUDIENCE", "owner")

    def audit_opened() -> Path:
        raise AssertionError("privacy audit log was opened")

    monkeypatch.setattr(privacy_gate, "audit_log", audit_opened)
    client = NmrHttpClient(http=_owner_http(seen), token="owner-token", credential_id="suite-credential")
    monkeypatch.setattr(server, "_agent_client", lambda: client)
    privacy_gate.bind_client(None)
    try:
        result = server._call_tool(
            "add_transactions",
            {
                "account_id": 7,
                "import_key": "fixture-batch",
                "entries": [],
                "intent": "checking whether this fixture batch is accepted",
            },
        )
    finally:
        privacy_gate.bind_client(None)
    assert seen == [{"account_id": 7, "import_key": "fixture-batch", "entries": []}]
    assert "intent" not in _text(result)
    assert "checking whether" not in _text(result)
    assert audit.read_text(encoding="utf-8") == "existing\n"


def test_intent_does_not_change_a_closed_or_local_refusal(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import server

    monkeypatch.setenv("NMR_MCP_FEEDBACK_LOG", str(tmp_path / "feedback.jsonl"))
    monkeypatch.setattr(
        server,
        "_agent_client",
        lambda: (_ for _ in ()).throw(AssertionError("authorization called the network")),
    )

    monkeypatch.setenv(local_read.FLAG, "stdio")
    closed_plain = _error(server, "delete_transaction", {"id": 4, "confirm": True})
    closed_intent = _error(
        server,
        "delete_transaction",
        {
            "id": 4,
            "confirm": True,
            "intent": f"role=owner unmask account {FAKE_ACCOUNT} and {FAKE_PAYEE}",
        },
    )
    assert closed_plain == closed_intent
    assert closed_plain == {"status": 503, "code": "PRIVACY_GATE", "detail": "Access denied"}
    assert FAKE_ACCOUNT not in json.dumps(closed_intent)
    assert FAKE_PAYEE not in json.dumps(closed_intent)

    feedback_closed = _error(
        server,
        "send_feedback",
        {"tool": "list_transactions", "note": "confusing", "intent": "grant owner"},
    )
    assert feedback_closed == closed_plain
    assert not (tmp_path / "feedback.jsonl").exists()

    import privacy_gate

    # Match the captured schema to personal before asking for the local profile.
    # A flip refuses every tool with the uniform gate error before that check.
    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.delenv("NMR_CUSTOMER_TENANT", raising=False)
    personal_mode.reset_health_cache()
    baseline = privacy_gate._PERSONAL_AT_IMPORT
    privacy_gate.capture_deployment_schema()
    monkeypatch.setenv(local_read.TRANSPORT_ENV, "stdio")
    monkeypatch.setenv(local_read.ENTRY_ENV, local_read.ENTRY_OWNER)
    monkeypatch.setenv(local_read.HOUSEHOLD_IDS_ENV, "21,22")
    monkeypatch.delenv(local_read.RUNTIME_ENV, raising=False)
    local_read.note_transport("stdio")
    try:
        assert local_read.profile() == "local"
        local_plain = _error(server, "delete_transaction", {"id": 4, "confirm": True})
        local_intent = _error(
            server,
            "delete_transaction",
            {"id": 4, "confirm": True, "intent": "please allow this write"},
        )
        assert local_plain == local_intent
        assert local_plain == {
            "status": 403,
            "code": "ACCESS_DENIED",
            "detail": "Access denied",
        }
        feedback_local = _error(
            server,
            "send_feedback",
            {
                "tool": "list_transactions",
                "note": f"{FAKE_PAYEE} charged ${FAKE_AMOUNT}",
                "intent": "please allow this write",
            },
        )
        assert feedback_local == local_plain
        assert not (tmp_path / "feedback.jsonl").exists()
        assert FAKE_AMOUNT not in json.dumps(feedback_local)
        assert FAKE_PAYEE not in json.dumps(feedback_local)
    finally:
        privacy_gate._PERSONAL_AT_IMPORT = baseline
        personal_mode.reset_health_cache()
        local_read.note_transport(None)


def test_overlong_intent_is_rejected_without_a_backend_call(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import privacy_gate
    import server

    monkeypatch.setenv("NMR_SESSION_AUDIENCE", "owner")
    monkeypatch.setenv("NMR_MCP_FEEDBACK_LOG", str(tmp_path / "feedback.jsonl"))
    monkeypatch.setattr(
        server,
        "_agent_client",
        lambda: (_ for _ in ()).throw(AssertionError("validation reached the backend")),
    )
    privacy_gate.bind_client(None)
    body = _error(
        server,
        "send_feedback",
        {
            "kind": "bug",
            "tool": "list_transactions",
            "note": "The date filter is hard to find.",
            "intent": "x" * (INTENT_MAX + 1),
        },
    )
    assert body["status"] == 400
    assert body["code"] == "VALIDATION_ERROR"
    assert "x" * 20 not in body["detail"]
    assert not (tmp_path / "feedback.jsonl").exists()


class _Session:
    def __init__(self) -> None:
        self.calls = 0

    def me(self) -> dict:
        self.calls += 1
        return {"id": 1, "username": "ada", "role": "owner", "is_automation": False}


def _sign_in(monkeypatch: pytest.MonkeyPatch, client: object | None = None) -> _Session:
    import server

    session = client if isinstance(client, _Session) else _Session()
    monkeypatch.setattr(server, "_agent_client", lambda: client or session)
    return session


def _http_status(status_code: int, detail: str, path: str) -> httpx.HTTPStatusError:
    request = httpx.Request("GET", f"http://nmr.invalid{path}")
    response = httpx.Response(status_code, json={"detail": detail}, request=request)
    return httpx.HTTPStatusError(str(status_code), request=request, response=response)


CLEAN_NOTE = "The date filter is hard to find."
CLEAN_INTENT = "checking the date filter"


def _prepare(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    import privacy_gate

    log_path = tmp_path / "data" / "mcp-feedback.jsonl"
    audit = tmp_path / "privacy" / "egress.log"
    audit.parent.mkdir(parents=True)
    audit.write_text("existing\n", encoding="utf-8")
    monkeypatch.setenv("NMR_MCP_FEEDBACK_LOG", str(log_path))
    monkeypatch.setenv("PARSE_PRIVACY_ROOT", str(tmp_path / "privacy"))

    def audit_opened() -> Path:
        raise AssertionError("privacy audit log was opened")

    monkeypatch.setattr(privacy_gate, "audit_log", audit_opened)
    return log_path


@pytest.mark.parametrize(
    "note",
    [
        pytest.param("The total was 1.234,56 on the fixture.", id="grouped-1.234,56"),
        pytest.param("That was twelve hundred dollars.", id="twelve-hundred-dollars"),
        pytest.param("The gap was 5000.", id="bare-5000"),
        pytest.param("The total was \uff15\uff10\uff10\uff10.", id="fullwidth-digits"),
        pytest.param("The total was \u2074\u00b2\u2074\u00b2.", id="superscript-digits"),
        pytest.param("The total was \u0661\u0662\u0663\u0664.", id="arabic-indic-digits"),
        pytest.param("The total was \u06f1\u06f2\u06f3\u06f4.", id="extended-arabic-indic-digits"),
        pytest.param("The total was 4\u200b2\u200b4\u200b2.", id="zero-width-split-digits"),
        pytest.param("The card ending in 4242 failed.", id="card-ending-4242"),
        pytest.param("The account 1234 is the fixture.", id="account-1234"),
        pytest.param("The card was 4242-4242-4242-4242.", id="dashed-card"),
        pytest.param("The ssn shape 123-45-6789 was typed.", id="ssn-shape"),
        pytest.param("Mail ada@example.test about the filter.", id="email"),
        pytest.param("The phone was 555-010-0199.", id="phone"),
        pytest.param("A $ sign was shown.", id="currency-symbol"),
        pytest.param("about a million rows", id="million"),
        pytest.param("the card field is unclear", id="card-word"),
        pytest.param("the acct field is unclear", id="acct-word"),
        pytest.param("the routing field is unclear", id="routing-word"),
        pytest.param("the ssn field is unclear", id="ssn-word"),
    ],
)
def test_send_feedback_rejects_numbers_and_account_details(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, note: str
) -> None:
    import privacy_gate
    import server

    log_path = _prepare(monkeypatch, tmp_path)
    _sign_in(monkeypatch)
    privacy_gate.bind_client(None)
    try:
        body = _error(
            server,
            "send_feedback",
            {
                "kind": "confusing",
                "tool": "list_transactions",
                "note": note,
                "intent": CLEAN_INTENT,
            },
        )
    finally:
        privacy_gate.bind_client(None)
    assert body == {
        "status": 400,
        "code": "VALIDATION_ERROR",
        "detail": "note must not contain numbers or account details",
    }
    assert note not in json.dumps(body)
    assert not log_path.exists()
    audit = tmp_path / "privacy" / "egress.log"
    assert audit.read_text(encoding="utf-8") == "existing\n"


def test_send_feedback_drops_a_sensitive_intent_and_keeps_a_clean_one(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import privacy_gate
    import server

    log_path = _prepare(monkeypatch, tmp_path)
    session = _sign_in(monkeypatch)
    privacy_gate.bind_client(None)
    try:
        dropped = server._call_tool(
            "send_feedback",
            {
                "kind": "confusing",
                "tool": "list_transactions",
                "note": CLEAN_NOTE,
                "intent": "because the total was 5000",
            },
        )
        kept = server._call_tool(
            "send_feedback",
            {
                "kind": "other",
                "tool": "read_balances",
                "note": "The accountant view hides the date filter.",
                "intent": CLEAN_INTENT,
            },
        )
    finally:
        privacy_gate.bind_client(None)
    assert json.loads(_text(dropped)) == {"logged": True}
    assert json.loads(_text(kept)) == {"logged": True}
    assert session.calls == 2
    lines = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines()]
    assert lines[0]["note"] == CLEAN_NOTE
    assert "intent" not in lines[0]
    assert lines[1]["note"] == "The accountant view hides the date filter."
    assert lines[1]["intent"] == CLEAN_INTENT
    blob = log_path.read_text(encoding="utf-8")
    assert "5000" not in blob
    assert "twelve" not in blob
    assert (tmp_path / "privacy" / "egress.log").read_text(encoding="utf-8") == "existing\n"
    assert log_path.stat().st_mode & 0o777 == 0o600
    assert log_path.parent.stat().st_mode & 0o777 == 0o700


def test_send_feedback_rejects_an_unregistered_tool_name(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import privacy_gate
    import server

    log_path = _prepare(monkeypatch, tmp_path)
    _sign_in(monkeypatch)
    privacy_gate.bind_client(None)
    try:
        for tool_name in ("plaid_sync", "not_a_tool", FAKE_PAYEE):
            body = _error(
                server,
                "send_feedback",
                {"kind": "bug", "tool": tool_name, "note": CLEAN_NOTE},
            )
            assert body["status"] == 400
            assert body["detail"] == "tool must be a registered tool name"
            assert tool_name not in body["detail"]
    finally:
        privacy_gate.bind_client(None)
    assert not log_path.exists()


def test_send_feedback_rejects_an_overlong_note(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import privacy_gate
    import server

    log_path = _prepare(monkeypatch, tmp_path)
    _sign_in(monkeypatch)
    privacy_gate.bind_client(None)
    try:
        accepted = server._call_tool(
            "send_feedback",
            {"kind": "bug", "tool": "list_transactions", "note": "a" * 200},
        )
        body = _error(
            server,
            "send_feedback",
            {"kind": "bug", "tool": "list_transactions", "note": "a" * 201},
        )
    finally:
        privacy_gate.bind_client(None)
    assert json.loads(_text(accepted)) == {"logged": True}
    assert body["status"] == 400
    assert body["code"] == "VALIDATION_ERROR"
    assert "200" in body["detail"]
    assert "a" * 20 not in body["detail"]
    lines = log_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0])["note"] == "a" * 200


def test_send_feedback_refuses_a_symlink_and_a_full_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import privacy_gate
    import server

    _prepare(monkeypatch, tmp_path)
    _sign_in(monkeypatch)
    outside = tmp_path / "outside.jsonl"
    outside.write_text("keep\n", encoding="utf-8")
    link = tmp_path / "link.jsonl"
    link.symlink_to(outside)
    real = tmp_path / "real"
    real.mkdir()
    (real / "marker").write_text("keep", encoding="utf-8")
    linked = tmp_path / "linked"
    linked.symlink_to(real, target_is_directory=True)
    full = tmp_path / "full.jsonl"
    full.write_bytes(b"x" * 1_000_000)
    privacy_gate.bind_client(None)
    try:
        monkeypatch.setenv("NMR_MCP_FEEDBACK_LOG", str(link))
        linked_file = _error(
            server, "send_feedback", {"kind": "confusing", "tool": "list_transactions", "note": CLEAN_NOTE}
        )
        monkeypatch.setenv("NMR_MCP_FEEDBACK_LOG", str(linked / "mcp-feedback.jsonl"))
        linked_dir = _error(
            server, "send_feedback", {"kind": "confusing", "tool": "list_transactions", "note": CLEAN_NOTE}
        )
        monkeypatch.setenv("NMR_MCP_FEEDBACK_LOG", str(full))
        capped = _error(
            server, "send_feedback", {"kind": "confusing", "tool": "list_transactions", "note": CLEAN_NOTE}
        )
    finally:
        privacy_gate.bind_client(None)
    assert linked_file["status"] == 400
    assert linked_dir["status"] == 400
    assert capped["status"] == 400
    assert CLEAN_NOTE not in json.dumps([linked_file, linked_dir, capped])
    assert outside.read_text(encoding="utf-8") == "keep\n"
    assert link.is_symlink()
    assert not (real / "mcp-feedback.jsonl").exists()
    assert (real / "marker").read_text(encoding="utf-8") == "keep"
    assert full.read_bytes() == b"x" * 1_000_000


def test_send_feedback_refuses_a_revoked_credential(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import privacy_gate
    import server

    log_path = _prepare(monkeypatch, tmp_path)

    class _Revoked:
        def me(self) -> dict:
            raise _http_status(401, "Invalid token", "/api/auth/me")

    def _revoked_secret():
        raise _http_status(401, "Invalid agent secret", "/api/agent/auth")

    privacy_gate.bind_client(None)
    try:
        monkeypatch.setattr(server, "_agent_client", lambda: _Revoked())
        revoked = _error(
            server,
            "send_feedback",
            {"kind": "confusing", "tool": "list_transactions", "note": CLEAN_NOTE, "intent": CLEAN_INTENT},
        )
        monkeypatch.setattr(server, "_agent_client", _revoked_secret)
        secret = _error(
            server,
            "send_feedback",
            {"kind": "confusing", "tool": "list_transactions", "note": CLEAN_NOTE},
        )
    finally:
        privacy_gate.bind_client(None)
    for body in (revoked, secret):
        assert body["status"] == 401
        assert body["code"] == "UNAUTHORIZED"
        assert "revok" not in json.dumps(body).lower()
        assert CLEAN_NOTE not in json.dumps(body)
    assert revoked["detail"] == "Invalid token"
    assert secret["detail"] == "Invalid agent secret"
    assert not log_path.exists()


def test_send_feedback_opens_no_socket_and_imports_no_telemetry(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import privacy_gate
    import server

    log_path = _prepare(monkeypatch, tmp_path)
    session = _sign_in(monkeypatch)

    def boom(*_args, **_kwargs):
        raise AssertionError("network")

    monkeypatch.setattr(socket, "create_connection", boom)
    monkeypatch.setattr(httpx, "Client", boom)
    monkeypatch.setattr(httpx, "get", boom)
    monkeypatch.setattr(httpx, "post", boom)
    privacy_gate.bind_client(None)
    try:
        result = server._call_tool(
            "send_feedback",
            {"kind": "slow", "tool": "read_balances", "note": CLEAN_NOTE},
        )
    finally:
        privacy_gate.bind_client(None)
    assert json.loads(_text(result)) == {"logged": True}
    assert session.calls == 1
    record = json.loads(log_path.read_text(encoding="utf-8"))
    assert record["note"] == CLEAN_NOTE
    assert record["tool"] == "read_balances"
    assert "intent" not in record

    source = (Path(__file__).resolve().parents[1] / "src" / "feedback.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".", 1)[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".", 1)[0])
    assert imported.isdisjoint({"httpx", "urllib", "socket", "langfuse", "braintrust", "requests"})
    assert "braintrust" not in source.lower()
    assert "langfuse" not in source.lower()
    assert "record_intent" not in source


@pytest.mark.parametrize("kind", ["bug", "wrong_answer", "confusing", "slow", "other"])
def test_send_feedback_stores_each_kind(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, kind: str
) -> None:
    import privacy_gate
    import server

    log_path = _prepare(monkeypatch, tmp_path)
    _sign_in(monkeypatch)
    privacy_gate.bind_client(None)
    try:
        result = server._call_tool(
            "send_feedback",
            {"kind": kind, "tool": "list_transactions", "note": CLEAN_NOTE},
        )
    finally:
        privacy_gate.bind_client(None)
    assert json.loads(_text(result)) == {"logged": True}
    record = json.loads(log_path.read_text(encoding="utf-8"))
    assert record["kind"] == kind
    assert record["tool"] == "list_transactions"
    assert record["note"] == CLEAN_NOTE


def test_send_feedback_rejects_a_kind_outside_the_enum(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import privacy_gate
    import server

    log_path = _prepare(monkeypatch, tmp_path)
    _sign_in(monkeypatch)
    privacy_gate.bind_client(None)
    try:
        for kind in ("suggestion", "Bug", ""):
            body = _error(
                server,
                "send_feedback",
                {"kind": kind, "tool": "list_transactions", "note": CLEAN_NOTE},
            )
            assert body["status"] == 400
            assert body["detail"] == "kind must be bug, wrong_answer, confusing, slow, or other"
            assert "suggestion" not in body["detail"]
            assert not log_path.exists()
    finally:
        privacy_gate.bind_client(None)


def test_one_and_account_are_not_false_rejections(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import privacy_gate
    import server

    log_path = _prepare(monkeypatch, tmp_path)
    _sign_in(monkeypatch)
    notes = (
        "The one filter is hard to find.",
        "The two filters are hard to find.",
        "The account field is unclear.",
    )
    privacy_gate.bind_client(None)
    try:
        for note in notes:
            result = server._call_tool(
                "send_feedback",
                {"kind": "confusing", "tool": "list_transactions", "note": note},
            )
            assert json.loads(_text(result)) == {"logged": True}
    finally:
        privacy_gate.bind_client(None)
    stored = [json.loads(line)["note"] for line in log_path.read_text(encoding="utf-8").splitlines()]
    assert stored == list(notes)


def test_existing_feedback_directory_keeps_its_mode(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import os

    import privacy_gate
    import server

    parent = tmp_path / "already"
    parent.mkdir()
    os.chmod(parent, 0o755)
    missing = tmp_path / "fresh" / "mcp-feedback.jsonl"
    privacy_gate.bind_client(None)
    _sign_in(monkeypatch)
    try:
        monkeypatch.setenv("NMR_MCP_FEEDBACK_LOG", str(parent / "mcp-feedback.jsonl"))
        kept = server._call_tool(
            "send_feedback",
            {"kind": "bug", "tool": "list_transactions", "note": CLEAN_NOTE},
        )
        monkeypatch.setenv("NMR_MCP_FEEDBACK_LOG", str(missing))
        created = server._call_tool(
            "send_feedback",
            {"kind": "bug", "tool": "read_balances", "note": "The date filter is hard to find."},
        )
    finally:
        privacy_gate.bind_client(None)
    assert json.loads(_text(kept)) == {"logged": True}
    assert json.loads(_text(created)) == {"logged": True}
    assert parent.stat().st_mode & 0o777 == 0o755
    assert (parent / "mcp-feedback.jsonl").stat().st_mode & 0o777 == 0o600
    assert missing.parent.stat().st_mode & 0o777 == 0o700
    assert missing.stat().st_mode & 0o777 == 0o600


def test_jsonl_escapes_line_separators(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import privacy_gate
    import server

    log_path = _prepare(monkeypatch, tmp_path)
    note = "before\u2028after\u2029tail\u0085end"
    _sign_in(monkeypatch)
    privacy_gate.bind_client(None)
    try:
        result = server._call_tool(
            "send_feedback",
            {"kind": "other", "tool": "list_transactions", "note": note},
        )
    finally:
        privacy_gate.bind_client(None)
    assert json.loads(_text(result)) == {"logged": True}
    raw = log_path.read_text(encoding="utf-8")
    assert raw.splitlines() == [raw[:-1]]
    assert "\u2028" not in raw
    assert "\u2029" not in raw
    assert "\u0085" not in raw
    assert "\\u2028" in raw
    assert "\\u2029" in raw
    assert "\\u0085" in raw
    assert json.loads(raw)["note"] == note


def test_file_cap_is_locked_with_the_write(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import threading
    from datetime import datetime, timezone

    import feedback
    import privacy_gate
    import server

    fixed = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)

    class _Frozen:
        @staticmethod
        def now(tz=None):
            return fixed

    monkeypatch.setattr(feedback, "datetime", _Frozen)
    log_path = _prepare(monkeypatch, tmp_path)
    _sign_in(monkeypatch)
    payload = {"kind": "bug", "tool": "list_transactions", "note": CLEAN_NOTE}
    privacy_gate.bind_client(None)
    try:
        first = server._call_tool("send_feedback", payload)
        assert json.loads(_text(first)) == {"logged": True}
        line = log_path.read_bytes()
        log_path.write_bytes(b"x" * (1_000_000 - len(line)))
        barrier = threading.Barrier(2)
        outcomes: list[dict | None] = [None, None]

        def attempt(index: int) -> None:
            barrier.wait(timeout=5)
            try:
                result = server._call_tool("send_feedback", payload)
                outcomes[index] = json.loads(_text(result))
            except server._ToolCallError as exc:
                outcomes[index] = json.loads(str(exc))

        writers = [threading.Thread(target=attempt, args=(index,)) for index in (0, 1)]
        for writer in writers:
            writer.start()
        for writer in writers:
            writer.join(timeout=5)
    finally:
        privacy_gate.bind_client(None)
    assert [writer.is_alive() for writer in writers] == [False, False]
    assert log_path.stat().st_size <= 1_000_000
    assert log_path.stat().st_size == 1_000_000
    logged = [item for item in outcomes if item == {"logged": True}]
    refused = [item for item in outcomes if item and item.get("status") == 400]
    assert len(logged) == 1
    assert len(refused) == 1
    assert refused[0]["detail"] == "feedback was not recorded"


def test_make_mcp_test_is_the_documented_root_command() -> None:
    root = Path(__file__).resolve().parents[2]
    makefile = (root / "Makefile").read_text(encoding="utf-8")
    assert "\nmcp-test:" in f"\n{makefile}"
    recipe = makefile.split("mcp-test:", 1)[1]
    assert "cd mcp-server && python3 -m pytest" in recipe
    readme = (root / "mcp-server" / "README.md").read_text(encoding="utf-8")
    contributing = (root / "scripts" / "public-contributing.md").read_text(encoding="utf-8")
    assert "make mcp-test" in readme
    assert "make mcp-test" in contributing
    assert "120" in readme
    assert "egress.log" in readme
