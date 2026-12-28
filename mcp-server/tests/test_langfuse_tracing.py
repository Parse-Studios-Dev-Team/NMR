"""Langfuse tool tracing: privacy-safe records, fail-open when unset or down."""

from __future__ import annotations

import json
from typing import Any

import pytest

import tracing
from server import _ToolCallError, _call_tool, _tool_call_result


@pytest.fixture(autouse=True)
def _reset_tracing(monkeypatch, tmp_path):
    monkeypatch.delenv("NMRV2_LANGFUSE_PUBLIC_KEY", raising=False)
    monkeypatch.delenv("NMRV2_LANGFUSE_SECRET_KEY", raising=False)
    monkeypatch.delenv("NMRV2_LANGFUSE_HOST", raising=False)
    monkeypatch.delenv("NMRV2_PROJECT_ID", raising=False)
    monkeypatch.delenv("NMR_GIT_SHA", raising=False)
    monkeypatch.delenv("NMR_TRACE_AGENT", raising=False)
    monkeypatch.delenv("LANGFUSE_RELEASE", raising=False)
    monkeypatch.delenv("GITHUB_SHA", raising=False)
    # Point away from the lab projects file so tests never load real keys.
    monkeypatch.setenv("LANGFUSE_PROJECTS_ENV", str(tmp_path / "no-langfuse-projects.env"))
    tracing.reset_for_tests()
    yield
    tracing.reset_for_tests()


def test_safe_counts_keep_row_totals_and_drop_money_and_names() -> None:
    payload = {
        "entries": [{"id": 1, "payee": "Harbor Lane", "amount": "-84.27"}, {"id": 2}],
        "accounts": [{"name": "Maple Ridge Checking"}],
        "total": 2,
        "has_more": False,
        "limit": 50,
        "available": "1906.28",
        "ending_balance": "2001.00",
        "ready_to_assign": "120.00",
        "amount": "-84.27",
        "payee": "Harbor Lane",
    }
    counts = tracing.safe_counts(payload)
    assert counts == {"entries_count": "0-5", "accounts_count": "0-5", "total": "0-5", "has_more": "0-5", "limit": "26-50"}
    assert "available" not in counts
    assert "amount" not in counts
    assert "payee" not in counts
    assert "ending_balance" not in counts


def test_mask_drops_payloads_amounts_and_sentences() -> None:
    masked = tracing.mask(
        data={
            "tool": "list_transactions",
            "status": "ok",
            "error_class": "HTTPStatusError",
            "error_code": "ACCESS_DENIED",
            "http_status": 403,
            "duration_ms": 12,
            "entries_count": 2,
            "payee": "Harbor Lane",
            "amount": -84.27,
            "detail": "payee ZELLE TO JANE QUILL is locked",
            "input": {"account_id": 1, "memo": "cake for Jane"},
            "output": {"entries": [{"payee": "Harbor Lane"}]},
        }
    )
    assert masked["tool"] == "list_transactions"
    assert masked["status"] == "ok"
    assert masked["error_class"] == "HTTPStatusError"
    assert masked["error_code"] == "ACCESS_DENIED"
    assert masked["http_status"] == 403
    assert masked["duration_ms"] == 12
    assert masked["entries_count"] == "0-5"
    assert "payee" not in masked
    assert "amount" not in masked
    assert "detail" not in masked
    assert "input" not in masked
    assert "output" not in masked
    assert tracing.mask(data="cake for Jane Quill party") is None
    assert tracing.mask(data=None) is None


def test_unconfigured_client_is_none_and_spans_still_record() -> None:
    assert tracing.get_client() is None
    seen: list[dict[str, Any]] = []
    token = tracing._record_hook.set(seen.append)
    try:
        with tracing.tool_span("list_transactions") as span:
            span.finish_ok({"entries": [{"payee": "Harbor Lane", "amount": "-1.00"}], "total": 1})
        assert seen == [span.record]
        assert span.record["tool"] == "list_transactions"
        assert span.record["status"] == "ok"
        assert span.record["entries_count"] == "0-5"
        assert span.record["total"] == "0-5"
        assert "payee" not in span.record
        assert "amount" not in json.dumps(span.record)
    finally:
        tracing._record_hook.reset(token)


def test_missing_langfuse_sdk_is_fail_open(monkeypatch) -> None:
    monkeypatch.setenv("NMRV2_LANGFUSE_PUBLIC_KEY", "pk-test")
    monkeypatch.setenv("NMRV2_LANGFUSE_SECRET_KEY", "sk-test")
    monkeypatch.setenv("NMRV2_LANGFUSE_HOST", "http://127.0.0.1:9")

    import builtins

    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "langfuse" or name.startswith("langfuse."):
            raise ImportError("forced missing sdk")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    assert tracing.get_client() is None
    with tracing.tool_span("get_auth_status") as span:
        span.finish_ok({"ok": True})
    assert span.record["status"] == "ok"
    assert span.record["ok"] == "0-5"


class _DownLangfuse:
    """Stands in for a configured client whose export path is down."""

    def start_as_current_observation(self, **kwargs):
        del kwargs
        raise OSError("langfuse down")

    def flush(self) -> None:
        raise OSError("langfuse down")


def test_down_host_does_not_raise(monkeypatch) -> None:
    monkeypatch.setattr(tracing, "get_client", lambda: _DownLangfuse())
    with tracing.tool_span("list_categories") as span:
        span.finish_ok({"categories": [{"name": "Groceries"}, {"name": "Rent"}]})
    tracing.flush(wait=0.2)
    assert span.record["categories_count"] == "0-5"
    assert "Groceries" not in json.dumps(span.record)
    assert "Rent" not in json.dumps(span.record)


def test_unknown_tool_records_error_code_not_detail(monkeypatch) -> None:
    import privacy_gate
    monkeypatch.setenv("NMR_SESSION_AUDIENCE", "owner")

    class _Owner:
        def me(self):
            return {"id": "suite", "username": "suite", "role": "owner"}

    privacy_gate.bind_client(_Owner())
    seen: list[dict[str, Any]] = []
    token = tracing._record_hook.set(seen.append)
    try:
        with tracing.tool_span("not-a-real-tool") as span:
            with pytest.raises(_ToolCallError) as caught:
                _call_tool("not-a-real-tool", {})
        body = json.loads(str(caught.value))
        assert body == {"status": 501, "code": "NOT_IMPLEMENTED", "detail": "not implemented"}
        assert seen
        record = seen[-1]
        assert record["status"] == "error"
        assert record["error_code"] == "NOT_IMPLEMENTED"
        assert record["http_status"] == 501
        assert record["tool"] == "unknown_tool"
        assert "detail" not in record
        assert "not implemented" not in json.dumps(record)
        assert span.record["error_code"] == "NOT_IMPLEMENTED"
    finally:
        privacy_gate.bind_client(None)
        tracing._record_hook.reset(token)


def test_load_env_file_sets_only_nmrv2_names(tmp_path, monkeypatch) -> None:
    env_file = tmp_path / "langfuse-projects.env"
    env_file.write_text(
        "NMRV2_LANGFUSE_PUBLIC_KEY=pk-from-file\n"
        "NMRV2_LANGFUSE_SECRET_KEY=sk-from-file\n"
        "NMRV2_LANGFUSE_HOST=http://localhost:3300\n"
        "NMRV2_PROJECT_ID=parse-nmr-v2-lab\n"
        "PARSE_VAULT_KEY=should-not-load\n"
        "NMR_LANGFUSE_PUBLIC_KEY=pk-other-project\n"
    )
    monkeypatch.setenv("LANGFUSE_PROJECTS_ENV", str(env_file))
    monkeypatch.delenv("PARSE_VAULT_KEY", raising=False)
    monkeypatch.delenv("NMR_LANGFUSE_PUBLIC_KEY", raising=False)
    tracing.load_nmrv2_env_from_file()
    assert tracing.os.environ["NMRV2_LANGFUSE_PUBLIC_KEY"] == "pk-from-file"
    assert tracing.os.environ["NMRV2_PROJECT_ID"] == "parse-nmr-v2-lab"
    assert "PARSE_VAULT_KEY" not in tracing.os.environ
    assert "NMR_LANGFUSE_PUBLIC_KEY" not in tracing.os.environ


def test_load_env_file_does_not_override_existing(tmp_path, monkeypatch) -> None:
    env_file = tmp_path / "langfuse-projects.env"
    env_file.write_text("NMRV2_LANGFUSE_PUBLIC_KEY=pk-from-file\n")
    monkeypatch.setenv("NMRV2_LANGFUSE_PUBLIC_KEY", "pk-already-set")
    tracing.load_nmrv2_env_from_file(env_file)
    assert tracing.os.environ["NMRV2_LANGFUSE_PUBLIC_KEY"] == "pk-already-set"


def test_session_id_is_stable_and_includes_louis_and_date() -> None:
    first = tracing.session_id()
    second = tracing.session_id()
    assert first == second
    assert first.startswith("louis-")
    assert first.isascii() and " " not in first


def test_tool_call_result_success_records_counts_only(monkeypatch) -> None:
    import privacy_gate
    # Owner session: the tool body stays exact. The trace still drops payee and amount.
    monkeypatch.setenv("NMR_SESSION_AUDIENCE", "owner")

    class _Owner:
        def me(self):
            return {"id": "suite", "username": "suite", "role": "owner"}

    privacy_gate.bind_client(_Owner())
    seen: list[dict[str, Any]] = []
    token = tracing._record_hook.set(seen.append)
    try:
        with tracing.tool_span("list_transactions"):
            result = _tool_call_result(
                "list_transactions",
                {"entries": [{"payee": "Harbor Lane", "amount": "-84.27"}], "total": 1},
            )
        text = result[0].text if isinstance(result, list) else result[0][0].text
        assert "Harbor Lane" in text  # the MCP client still receives the tool body
        assert seen and seen[-1]["entries_count"] == "0-5"
        assert seen[-1]["total"] == "0-5"
        assert "Harbor Lane" not in json.dumps(seen[-1])
        assert "84.27" not in json.dumps(seen[-1])
    finally:
        privacy_gate.bind_client(None)
        tracing._record_hook.reset(token)



@pytest.mark.parametrize(("count", "bucket"), [
    (0, "0-5"), (1, "0-5"), (2, "0-5"), (5, "0-5"), (6, "6-10"),
    (10, "6-10"), (11, "11-25"), (25, "11-25"), (26, "26-50"),
    (50, "26-50"), (51, "51-100"), (100, "51-100"),
    (101, "101-500"), (500, "101-500"), (501, "500+"),
])
def test_counts_are_bucketed_at_extraction_and_mask_boundary(count, bucket):
    assert tracing.safe_counts({"total": count, "entries": [None] * count}) == {
        "total": bucket, "entries_count": bucket,
    }
    assert tracing.mask(data={"total": count, "entries_count": [None] * count}) == {
        "total": bucket, "entries_count": bucket,
    }
    assert tracing.mask(data={"total": bucket}) == {"total": bucket}


@pytest.mark.parametrize("legacy", ["0", "1", "2-5"])
def test_legacy_exact_count_labels_fold_into_the_lowest_band(legacy):
    assert tracing.count_bucket(legacy) == "0-5"
    assert tracing.mask(data={"total": legacy, "entries_count": legacy}) == {
        "total": "0-5", "entries_count": "0-5",
    }


def test_zero_and_one_entry_lists_export_the_lowest_count_band(monkeypatch):
    """A list of 0 or 1 rows is the band 0-5 in metadata, input, and output."""
    fake = _RecordingLangfuse()
    monkeypatch.setattr(tracing, "get_client", lambda: fake)
    for count in (0, 1):
        with tracing.tool_span("list_transactions") as span:
            span.finish_ok({"entries": [{}] * count, "total": count, "count": count})
        assert span.record["entries_count"] == "0-5"
        assert span.record["total"] == "0-5"
        assert span.record["count"] == "0-5"
        exported = fake.observations[-1]
        for side in ("metadata", "input", "output"):
            body = exported[side]
            assert body["entries_count"] == "0-5"
            assert body["total"] == "0-5"
            assert body["count"] == "0-5"
            blob = json.dumps(body)
            assert '"0"' not in blob
            assert '"1"' not in blob


def test_metadata_allowlist_and_route_ids_query_are_sanitized():
    meta = {
        "environment": "local-lab", "module": "privacy_gate", "function": "mask_result",
        "route_template": "/api/accounts/123456/transactions?payee=FakePrivateName",
        "backend_phase": "response", "guard_name": "guard.mask_outbound",
        "guard_result": "pass", "duration_ms": 5, "reason_code": "GUARD_PASSED",
        "error_code": "PRIVACY_GATE_BLOCKED", "unlisted": "short",
        "unlisted_count": 123, "unlisted_rows": [1, 2],
        "payload": {"total": 123}, "amount": 12345, "score": 0.93,
    }
    expected = {k: v for k, v in meta.items() if k in {
        "environment", "module", "function", "backend_phase", "guard_name",
        "guard_result", "duration_ms", "reason_code", "error_code",
    }}
    expected["route_template"] = "/api/accounts/{account_id}/transactions"
    assert tracing.mask(data=meta) == expected
    assert tracing.mask(data={"route_template": expected["route_template"]}) == {
        "route_template": expected["route_template"],
    }
    assert tracing.mask(data={"route_template": "/private/FakePrivateName"}) == {}
    assert tracing.mask(data={"total": "123", "entries_count": -1}) == {}
    assert tracing.safe_counts({"FakePrivateName": [1], "unlisted_count": 123}) == {}
    assert tracing.mask(data={"error_code": "FakePrivateName"}) == {"error_code": "REQUEST_FAILED"}
    assert tracing.mask(data={"guard_result": "FakePrivateName", "reason_code": "secret"}) == {}


class _RecordingLangfuse:
    def __init__(self, failure=None):
        self.observations = []
        self.stack = []
        self.failure = failure

    def start_as_current_observation(self, **kwargs):
        from contextlib import contextmanager
        from types import SimpleNamespace

        if self.failure == "start" and kwargs["name"].startswith("guard."):
            raise OSError("fake private telemetry failure")
        parent = self.stack[-1] if self.stack else None
        record = {**kwargs, "parent": parent}
        self.observations.append(record)

        def update(**attrs):
            if self.failure == "update":
                raise OSError("fake private telemetry failure")
            record.update(attrs)

        @contextmanager
        def cm():
            self.stack.append(record)
            try:
                yield SimpleNamespace(update=update)
            finally:
                self.stack.pop()
                if self.failure == "exit":
                    raise OSError("fake private telemetry failure")
        return cm()


def _fake_gated_call(monkeypatch, fake, *, failing_guard=None, error=None):
    import server
    import privacy_gate
    monkeypatch.setenv("NMR_PRIVACY_GATE", "on")
    monkeypatch.setattr(tracing, "get_client", lambda: fake)
    monkeypatch.setattr(server, "_agent_client", lambda: object())
    monkeypatch.setattr(server, "get_auth_status", lambda client: {"ok": True, "total": 17})
    for function in ("unmask_arguments", "prime", "mask_result"):
        def run(*args, _function=function):
            if _function == failing_guard:
                raise error
            return args[0] if args else None
        monkeypatch.setattr(privacy_gate, function, run)
    return server


def test_real_tool_call_emits_three_child_guards_with_safe_location_metadata(monkeypatch):
    import asyncio
    fake = _RecordingLangfuse()
    server = _fake_gated_call(monkeypatch, fake)
    result = asyncio.run(server.call_tool("get_auth_status", {}))
    assert result
    root, *guards = fake.observations
    assert root["name"] == "mcp:get_auth_status"
    assert [g["name"] for g in guards] == [
        "guard.restore_inbound", "guard.prime", "guard.mask_outbound",
    ]
    for guard, function in zip(guards, ["unmask_arguments", "prime", "mask_result"]):
        assert guard["parent"] is root
        assert guard["as_type"] == "span"
        assert guard["input"]["agent"] == "louis"
        assert guard["output"]["agent"] == "louis"
        meta = guard["metadata"]
        assert meta["module"] == "privacy_gate"
        assert meta["function"] == function
        assert meta["guard_name"] == guard["name"]
        assert meta["guard_result"] == "pass"
        assert meta["reason_code"] == "GUARD_PASSED"
        assert isinstance(meta["duration_ms"], int) and meta["duration_ms"] >= 0
        assert meta["environment"] == "local-lab"
    assert root["metadata"]["total"] == "11-25"
    assert root["metadata"]["ok"] == "0-5"
    assert tracing.current_span() is None


@pytest.mark.parametrize("function,name", [
    ("unmask_arguments", "guard.restore_inbound"),
    ("prime", "guard.prime"), ("mask_result", "guard.mask_outbound"),
])
@pytest.mark.parametrize("kind,result,reason", [
    ("privacy_gate_blocked", "blocked", "PRIVACY_GATE_BLOCKED"),
    ("privacy_gate_unavailable", "error", "PRIVACY_GATE_UNAVAILABLE"),
    (None, "error", "GUARD_ERROR"),
])
def test_guard_failure_has_stable_result_reason_without_error_body(monkeypatch, function, name, kind, result, reason):
    import asyncio
    import privacy_gate
    fake = _RecordingLangfuse()
    error = (privacy_gate.GateError({"error": kind, "reason": "FakePrivateName"})
             if kind else ValueError("FakePrivateName"))
    server = _fake_gated_call(monkeypatch, fake, failing_guard=function, error=error)
    with pytest.raises(Exception):
        asyncio.run(server.call_tool("get_auth_status", {}))
    guard = next(g for g in fake.observations if g["name"] == name)
    assert guard["metadata"]["guard_result"] == result
    assert guard["metadata"]["reason_code"] == reason
    assert "FakePrivateName" not in json.dumps(guard["metadata"])
    assert tracing.current_span() is None


@pytest.mark.parametrize("failure", ["start", "update", "exit"])
def test_guard_telemetry_failure_does_not_break_tool_call(monkeypatch, failure):
    import asyncio
    fake = _RecordingLangfuse(failure=failure)
    server = _fake_gated_call(monkeypatch, fake)
    assert asyncio.run(server.call_tool("get_auth_status", {}))
    assert tracing.current_span() is None


def test_guard_telemetry_failure_does_not_swallow_gate_block(monkeypatch):
    import asyncio
    import privacy_gate
    fake = _RecordingLangfuse(failure="exit")
    server = _fake_gated_call(monkeypatch, fake, failing_guard="mask_result",
        error=privacy_gate.GateError({"error": "privacy_gate_blocked"}))
    with pytest.raises(server._ToolCallError) as caught:
        asyncio.run(server.call_tool("get_auth_status", {}))
    assert json.loads(str(caught.value))["code"] == "PRIVACY_GATE_BLOCKED"


def test_gate_off_records_skipped_guards_without_running_them(monkeypatch):
    import asyncio
    fake = _RecordingLangfuse()
    server = _fake_gated_call(monkeypatch, fake)
    # NMR-540: NMR_PRIVACY_GATE=off does not unmask. Only a confirmed owner skips the gate.
    monkeypatch.setenv("NMR_SESSION_AUDIENCE", "owner")

    class _Owner:
        def me(self):
            return {"id": "suite", "username": "suite", "role": "owner"}

    monkeypatch.setattr(server, "_agent_client", lambda: _Owner())
    def forbidden(*args):
        raise AssertionError("disabled privacy guard ran")
    for function in ("unmask_arguments", "prime", "mask_result"):
        monkeypatch.setattr(server.privacy_gate, function, forbidden)
    assert asyncio.run(server.call_tool("get_auth_status", {}))
    guards = fake.observations[1:]
    assert [g["name"] for g in guards] == ["guard.restore_inbound", "guard.prime", "guard.mask_outbound"]
    assert all(g["metadata"]["guard_result"] == "skipped" for g in guards)
    assert all(g["metadata"]["reason_code"] == "PRIVACY_GATE_DISABLED" for g in guards)


@pytest.mark.parametrize("method,route,name", [
    ("GET", "/api/ledger/123456", "ledger.read"),
    ("PATCH", "/api/ledger/123456", "ledger.write"),
    ("GET", "/api/accounts/123456/transactions", "ledger.read"),
    ("GET", "/api/envelopes", "envelopes"),
    ("GET", "/api/projection", "projection"),
    ("POST", "/api/ledger/categorize", "categorize"),
    ("GET", "/api/categories", "categorize"),
    ("POST", "/api/scheduled", "scheduled"),
    ("GET", "/api/reconciliation", "reconciliation/export"),
    ("POST", "/api/export/month-package", "reconciliation/export"),
])
def test_backend_http_child_spans_have_templates_method_status(monkeypatch, method, route, name):
    import httpx
    from client import NmrHttpClient
    fake = _RecordingLangfuse()
    monkeypatch.setattr(tracing, "get_client", lambda: fake)
    http = httpx.Client(base_url="http://fake-nmr", transport=httpx.MockTransport(
        lambda request: httpx.Response(200, json={"payee": "FakePrivateName", "amount": "123.45"})))
    client = NmrHttpClient(http, "fake-token")
    with tracing.tool_span("get_snapshot"):
        response = client._request(method, route, params={"payee": "FakePrivateName"})
    assert response.status_code == 200
    root, child = fake.observations
    assert child["name"] == name and child["parent"] is root
    meta = child["metadata"]
    assert "123456" not in meta["route_template"]
    assert meta["http_method"] == method and meta["http_status"] == 200
    assert meta["duration_ms"] >= 0 and meta["error_code"] == "NONE"
    assert "FakePrivateName" not in json.dumps(meta) and "123.45" not in json.dumps(meta)


@pytest.mark.parametrize("code", ["MAX_ENTRIES", "CONFIRM_REQUIRED", "MONTH_CLOSE_REFUSED", "FORBIDDEN", "NOT_FOUND"])
def test_backend_error_span_records_structured_code_not_detail(monkeypatch, code):
    import httpx
    from client import NmrHttpClient
    fake = _RecordingLangfuse()
    monkeypatch.setattr(tracing, "get_client", lambda: fake)
    http = httpx.Client(base_url="http://fake-nmr", transport=httpx.MockTransport(
        lambda request: httpx.Response(422, json={"status": 422, "code": code, "detail": "FakePrivateName 123.45"})))
    with tracing.tool_span("categorize_rows"):
        NmrHttpClient(http, "fake-token")._request("POST", "/api/ledger/categorize", json={"payee": "FakePrivateName"})
    child = fake.observations[1]
    assert child["metadata"]["http_status"] == 422
    assert child["metadata"]["error_code"] == code
    assert child["level"] == "ERROR"
    assert "FakePrivateName" not in json.dumps(child["metadata"])
    assert "detail" not in child["metadata"]


def test_auth_http_is_child_span_and_catalog_miss_is_501(monkeypatch):
    import asyncio
    import httpx
    import server
    fake = _RecordingLangfuse()
    monkeypatch.setattr(tracing, "get_client", lambda: fake)
    monkeypatch.setenv("NMR_PRIVACY_GATE", "off")
    monkeypatch.setattr(server.privacy_gate, "masks_session", lambda client=None: False)
    monkeypatch.setenv("NMR_AGENT_USER_SECRET", "fake-secret")
    real_client = httpx.Client
    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200, json={"access_token": "fake-token", "token_type": "bearer", "credential_id": "env:current"}
        )
    )
    monkeypatch.setattr(server.httpx, "Client", lambda **kw: real_client(**kw, transport=transport))
    with tracing.tool_span("get_auth_status"):
        assert server._agent_client().token == "fake-token"
    auth = fake.observations[1]
    assert auth["name"] == "auth" and auth["parent"] is fake.observations[0]
    assert auth["metadata"]["route_template"] == "/api/agent/auth"
    assert auth["metadata"]["http_method"] == "POST"
    assert auth["metadata"]["http_status"] == 200
    with pytest.raises(server._ToolCallError):
        asyncio.run(server.call_tool("not-a-real-tool", {}))
    catalog = next(g for g in fake.observations if g["name"] == "catalog")
    assert catalog["metadata"]["http_status"] == 501
    assert catalog["metadata"]["error_code"] == "NOT_IMPLEMENTED"


@pytest.mark.parametrize("component", ["mask", "safe_counts", "get_client", "flush"])
def test_tracing_internal_failure_does_not_break_tool(monkeypatch, component):
    import asyncio
    fake = _RecordingLangfuse()
    server = _fake_gated_call(monkeypatch, fake)
    def down(*args, **kwargs):
        raise OSError("fake private telemetry failure")
    monkeypatch.setattr(tracing, component, down)
    assert asyncio.run(server.call_tool("get_auth_status", {}))
    assert tracing.current_span() is None


def test_trace_identity_does_not_export_unknown_tool_or_non_sha(monkeypatch):
    fake = _RecordingLangfuse()
    monkeypatch.setattr(tracing, "get_client", lambda: fake)
    monkeypatch.setenv("NMR_GIT_SHA", "FakePrivateName")
    with tracing.tool_span("FakePrivateName") as span:
        pass
    assert fake.observations[0]["name"] == "mcp:unknown_tool"
    assert span.record["tool"] == "unknown_tool"
    assert "commit" not in tracing._trace_metadata()
    assert "FakePrivateName" not in json.dumps(span.record)


def test_backend_method_uses_real_wrapper_and_preserves_http_error(monkeypatch):
    import asyncio
    import httpx
    import server
    from client import NmrHttpClient
    fake = _RecordingLangfuse()
    monkeypatch.setattr(tracing, "get_client", lambda: fake)
    monkeypatch.setenv("NMR_PRIVACY_GATE", "off")
    monkeypatch.setattr(server.privacy_gate, "masks_session", lambda client=None: False)
    http = httpx.Client(base_url="http://fake-nmr", transport=httpx.MockTransport(
        lambda request: httpx.Response(403, json={"detail": "FakePrivateName 123.45"})))
    monkeypatch.setattr(server, "_agent_client", lambda: NmrHttpClient(http, "fake-token"))
    with pytest.raises(server._ToolCallError) as caught:
        asyncio.run(server.call_tool("update_transaction", {"id": 123456, "memo": "FakePrivateName"}))
    assert json.loads(str(caught.value))["code"] == "FORBIDDEN"
    root, *children = fake.observations
    assert [g["name"] for g in children] == [
        "guard.restore_inbound", "guard.prime", "ledger.write", "guard.mask_outbound",
    ]
    backend = children[2]
    assert backend["metadata"]["http_status"] == 403
    assert backend["metadata"]["error_code"] == "FORBIDDEN"
    assert all(g["parent"] is root for g in children)
    assert children[-1]["metadata"]["guard_result"] == "skipped"
    for observation in fake.observations:
        assert "FakePrivateName" not in json.dumps(observation["metadata"])
        assert "123.45" not in json.dumps(observation["metadata"])


def test_backend_network_exception_is_preserved_without_error_text(monkeypatch):
    import httpx
    from client import NmrHttpClient
    fake = _RecordingLangfuse()
    monkeypatch.setattr(tracing, "get_client", lambda: fake)
    def down(request):
        raise httpx.ConnectError("FakePrivateName", request=request)
    http = httpx.Client(base_url="http://fake-nmr", transport=httpx.MockTransport(down))
    with tracing.tool_span("list_categories"):
        with pytest.raises(httpx.ConnectError):
            NmrHttpClient(http, "fake-token").list_categories()
    child = fake.observations[1]
    assert child["metadata"]["error_code"] == "REQUEST_FAILED"
    assert child["level"] == "ERROR"
    assert "FakePrivateName" not in json.dumps(child["metadata"])


@pytest.mark.parametrize("status,code", [(500, ["FakePrivateName"]), (302, None)])
def test_backend_error_status_never_records_success_code(monkeypatch, status, code):
    import httpx
    from client import NmrHttpClient
    fake = _RecordingLangfuse()
    monkeypatch.setattr(tracing, "get_client", lambda: fake)
    http = httpx.Client(base_url="http://fake-nmr", transport=httpx.MockTransport(
        lambda request: httpx.Response(status, json={"code": code, "detail": "FakePrivateName"})))
    with tracing.tool_span("list_categories"):
        with pytest.raises(httpx.HTTPStatusError):
            NmrHttpClient(http, "fake-token").list_categories()
    child = fake.observations[1]
    assert child["metadata"]["status"] == "error"
    assert child["metadata"]["http_status"] == status
    assert child["metadata"]["error_code"] == "REQUEST_FAILED"
    assert "FakePrivateName" not in json.dumps(child["metadata"])


@pytest.mark.parametrize("field,fallback", [
    ("tool", "unknown_tool"), ("error_class", "UnknownError"), ("finding_id", "unknown"),
])
@pytest.mark.parametrize("fake_value", ["OakmontFabrication", "Vendor-3", "Text-1", "memo.private:fake"])
def test_n1_mask_rejects_identifier_shaped_client_tokens(field, fallback, fake_value):
    assert tracing.mask(data={field: fake_value}) == {field: fallback}
    assert tracing.mask(data={field: fallback}) == {field: fallback}


def test_n1_allowlisted_identifiers_and_all_catalog_tools_survive():
    from catalog import REGISTERED_TOOLS
    for tool in REGISTERED_TOOLS:
        assert tracing.mask(data={"tool": tool}) == {"tool": tool}
    assert tracing.mask(data={"error_class": "HTTPStatusError", "finding_id": "MCP-D48-N1"}) == {
        "error_class": "HTTPStatusError", "finding_id": "MCP-D48-N1",
    }


def test_n1_live_metadata_writes_are_sanitized_before_finish(monkeypatch):
    fake = _RecordingLangfuse()
    monkeypatch.setattr(tracing, "get_client", lambda: fake)
    with tracing.tool_span("get_auth_status") as span:
        span.metadata["tool"] = "OakmontFabrication"
        span.metadata.update(error_class="Vendor-3", finding_id="Text-1", unlisted="private")
        span.observation.update(metadata=dict(span.metadata))
        assert fake.observations[0]["metadata"] == {
            "tool": "unknown_tool", "error_class": "UnknownError", "finding_id": "unknown",
        }
        assert "private" not in json.dumps(dict(span.metadata))
        span.metadata = {"tool": "Text-1", "finding_id": "MCP-D48-N1"}
        assert span.metadata == {"tool": "unknown_tool", "finding_id": "MCP-D48-N1"}
        assert span.metadata.setdefault("error_class", "OakmontFabrication") == "UnknownError"
        span.metadata |= {"error_class": "Text-1", "unlisted": "private"}
        assert span.metadata["error_class"] == "UnknownError" and "unlisted" not in span.metadata
    assert span.record["tool"] == "get_auth_status"
    assert "OakmontFabrication" not in json.dumps(span.record)
    assert "Text-1" not in json.dumps(span.record)


@pytest.mark.parametrize("operation", ["setitem", "update"])
def test_ecc9_unbound_dict_mutators_cannot_touch_live_metadata(monkeypatch, operation):
    from collections.abc import MutableMapping
    fake = _RecordingLangfuse()
    monkeypatch.setattr(tracing, "get_client", lambda: fake)
    with tracing.tool_span("list_transactions") as span:
        assert isinstance(span.metadata, MutableMapping) and not isinstance(span.metadata, dict)
        with pytest.raises(TypeError):
            if operation == "setitem":
                dict.__setitem__(span.metadata, "tool", "FakePrivateName")
            else:
                dict.update(span.metadata, {"tool": "FakePrivateName", "memo": "FakePrivateName"})
        span.observation.update(metadata=dict(span.metadata))
        assert "FakePrivateName" not in json.dumps(fake.observations[0]["metadata"])


def test_ecc9_private_metadata_replacement_and_read_backstop(monkeypatch):
    fake = _RecordingLangfuse()
    monkeypatch.setattr(tracing, "get_client", lambda: fake)
    with tracing.tool_span("list_transactions") as span:
        raw = {"tool": "FakePrivateName", "error_class": "FakePrivateName", "memo": "FakePrivateName"}
        setattr(span, "_metadata", raw)
        span.observation.update(metadata=dict(span.metadata))
        assert "FakePrivateName" not in json.dumps(dict(span.metadata))
        assert "FakePrivateName" not in json.dumps(fake.observations[0]["metadata"])
        # Even a deliberate bypass of __setattr__ must be safe when read/exported.
        object.__setattr__(span, "_metadata", raw)
        assert "FakePrivateName" not in json.dumps(dict(span.metadata))
        # Poisoning a wrapper's private backing mapping must not poison its reads.
        span.metadata._data.update(raw)
        assert "FakePrivateName" not in json.dumps(dict(span.metadata))
        assert "FakePrivateName" not in json.dumps(span.metadata.copy())


def test_ecc9_observation_update_is_an_export_boundary(monkeypatch):
    fake = _RecordingLangfuse()
    monkeypatch.setattr(tracing, "get_client", lambda: fake)
    with tracing.tool_span("list_transactions") as span:
        span.observation.update(
            metadata={"tool": "FakePrivateName", "memo": "FakePrivateName", "total": 37},
            input={"payee": "FakePrivateName"}, output="FakePrivateName",
            name="FakePrivateName", status_message="FakePrivateName",
            events=[{"memo": "FakePrivateName"}], level="FakePrivateName",
        )
        record = fake.observations[0]
        assert record["metadata"]["total"] == "26-50"
        assert isinstance(record["input"], dict) and record["input"]
        assert isinstance(record["output"], dict) and record["output"]
        assert record["input"].get("payee") is None
        assert record["output"].get("payee") is None
        assert record["name"] == "mcp:list_transactions"
        assert "FakePrivateName" not in json.dumps({k:v for k,v in record.items() if k != "parent"})


def test_ecc9_observation_facade_does_not_expose_raw_event_score_or_otel_methods(monkeypatch):
    from types import SimpleNamespace
    exports = []
    raw = SimpleNamespace(**{name: lambda *a, **kw: exports.append((a, kw)) for name in (
        "update", "create_event", "score", "set_attribute", "set_attributes",
        "update_name", "set_status", "add_event", "record_exception",
    )})
    with tracing.tool_span("list_transactions") as span:
        span.observation = raw
        assert not hasattr(span.observation, "_SafeObservation__send")
        assert not hasattr(span.observation, "__dict__")
        for name in ("create_event", "score", "set_attribute", "set_attributes",
                     "update_name", "set_status", "add_event", "record_exception"):
            assert not callable(getattr(span.observation, name, None))
        span.observation.update(metadata={"memo": "FakePrivateName"}, input="FakePrivateName")
        assert "FakePrivateName" not in json.dumps(exports)


class _ScoringSdk(_RecordingLangfuse):
    def __init__(self):
        super().__init__()
        self.scores = []

    def score_current_span(self, **kwargs):
        self.scores.append(("span", kwargs))

    def score_current_trace(self, **kwargs):
        self.scores.append(("trace", kwargs))

    def create_score(self, **kwargs):
        self.scores.append(("create", kwargs))


def _install_scoring_sdk(monkeypatch):
    import sys
    from contextlib import nullcontext
    from types import SimpleNamespace
    sdk = _ScoringSdk()
    monkeypatch.setenv("NMRV2_LANGFUSE_PUBLIC_KEY", "pk-test")
    monkeypatch.setenv("NMRV2_LANGFUSE_SECRET_KEY", "sk-test")
    monkeypatch.setitem(sys.modules, "langfuse", SimpleNamespace(
        Langfuse=lambda **kwargs: sdk, propagate_attributes=lambda **kwargs: nullcontext(),
    ))
    return sdk


@pytest.mark.parametrize("helper", ["score_current_span", "score_current_trace", "score", "create_score"])
def test_0933_client_score_helpers_sanitize_even_when_client_was_cached_before_span(monkeypatch, helper):
    sdk = _install_scoring_sdk(monkeypatch)
    client = tracing.get_client()
    assert client is not sdk
    with tracing.tool_span("list_transactions"):
        getattr(client, helper)(name="FakePrivateName", value=0.91, comment="FakePrivateName",
            score_id="FakePrivateName", trace_id="FakePrivateName", session_id="FakePrivateName",
            environment="FakePrivateName", config_id="FakePrivateName",
            metadata={"memo": "FakePrivateName", "total": 37})
    assert len(sdk.scores) == 1
    _, score = sdk.scores[0]
    assert score == {"name": "unknown_score", "value": "high", "comment": "redacted",
                     "data_type": "CATEGORICAL", "metadata": {"total": "26-50"}}
    assert "FakePrivateName" not in json.dumps(sdk.scores)


@pytest.mark.parametrize("value,label", [(0, "low"), (0.5, "med"), (1, "high"), ("med", "med")])
def test_0933_score_categories_and_static_labels(monkeypatch, value, label):
    sdk = _install_scoring_sdk(monkeypatch)
    with tracing.tool_span("list_transactions"):
        tracing.get_client().score_current_span(name="workflow_quality", value=value, comment="GUARD_PASSED")
    assert sdk.scores[0][1]["value"] == label
    assert sdk.scores[0][1]["name"] == "workflow_quality"
    assert sdk.scores[0][1]["comment"] == "GUARD_PASSED"


@pytest.mark.parametrize("value", [-1, 2, float("nan"), float("inf"), "FakePrivateName", "8412.27"])
def test_0933_invalid_score_values_are_rejected_without_sending_payload(monkeypatch, value):
    sdk = _install_scoring_sdk(monkeypatch)
    with tracing.tool_span("list_transactions"):
        with pytest.raises(ValueError, match="^unsupported_score_value$"):
            tracing.get_client().create_score(name="FakePrivateName", value=value, comment="FakePrivateName")
    assert sdk.scores == []


@pytest.mark.parametrize("helper", ["score_current_span", "score_current_trace", "score", "create_score"])
def test_0933_scores_require_an_active_tool_context(monkeypatch, helper):
    sdk = _install_scoring_sdk(monkeypatch)
    with pytest.raises(RuntimeError, match="^score_requires_tool_span$"):
        getattr(tracing.get_client(), helper)(name="FakePrivateName", value=1, comment="FakePrivateName")
    assert sdk.scores == []



def test_0933_missing_sdk_score_helper_is_explicitly_blocked(monkeypatch):
    sdk = _install_scoring_sdk(monkeypatch)
    sdk.score_current_span = None
    with tracing.tool_span("list_transactions"):
        with pytest.raises(RuntimeError, match="^score_helper_unavailable$"):
            tracing.get_client().score_current_span(name="workflow_quality", value="med")
    assert sdk.scores == []


def test_0933_client_cannot_start_an_unsanitized_raw_observation(monkeypatch):
    sdk = _install_scoring_sdk(monkeypatch)
    client = tracing.get_client()
    with client.start_as_current_observation(name="FakePrivateName", input="FakePrivateName",
                                           metadata={"payee": "FakePrivateName", "total": 37}) as observation:
        assert type(observation) is tracing._SafeObservation
        assert not callable(getattr(observation, "score", None))
        observation.update(output="FakePrivateName", metadata={"memo": "FakePrivateName"})
    assert sdk.observations[0]["name"] == "unknown_observation"
    assert "FakePrivateName" not in json.dumps(sdk.observations)


def test_sdk_mcp_export_sets_service_name_and_masks_io(monkeypatch):
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    exporter = InMemorySpanExporter()
    monkeypatch.setenv("NMRV2_LANGFUSE_PUBLIC_KEY", "pk-mcp-sdk")
    monkeypatch.setenv("NMRV2_LANGFUSE_SECRET_KEY", "sk-mcp-sdk")
    monkeypatch.setenv("NMRV2_LANGFUSE_HOST", "http://127.0.0.1:9")
    tracing.reset_for_tests()
    tracing.set_span_exporter_for_tests(exporter)
    with tracing.tool_span("list_transactions") as span:
        span.finish_ok({
            "payee": "CanaryPayeeZX91",
            "amount": "-18473.41",
            "memo": "birthday cake",
            "entries": [1, 2, 3],
        })
    tracing.flush(wait=5)
    spans = [span for span in exporter.get_finished_spans() if span.name == "mcp:list_transactions"]
    assert len({span.context.span_id for span in spans}) == 1
    exported = spans[-1]
    assert exported.resource.attributes["service.name"] == "parse-studios-nmr-v2-mcp"
    blob = repr(exported.attributes).encode()
    assert b"CanaryPayeeZX91" not in blob
    assert b"-18473.41" not in blob
    assert b"birthday cake" not in blob
    raw_input = exported.attributes["langfuse.observation.input"]
    raw_output = exported.attributes["langfuse.observation.output"]
    assert raw_input not in (None, "null", "")
    assert raw_output not in (None, "null", "")
    assert json.loads(raw_input)["agent"] == "louis"
    assert json.loads(raw_output)["entries_count"] == "0-5"
    agent = exported.attributes.get("langfuse.observation.metadata.agent")
    assert agent == '"louis"' or exported.attributes.get("user.id") == "louis"


_CANARY_PAYEE = "CanaryPayeeZX91"
_CANARY_AMOUNT = "-18473.41"
_CANARY_ACCOUNT = "acct_CanaryAcct88421"
_CANARY_HOUSEHOLD = "hh_CanaryHouse88421"
_CANARY_DATE = "2099-04-17"
_CANARIES = (_CANARY_PAYEE, _CANARY_AMOUNT, "18473.41", _CANARY_ACCOUNT, _CANARY_HOUSEHOLD, _CANARY_DATE)


def _span_blob(span) -> str:
    """Every exported field a privacy canary could hide in."""
    return "\n".join([
        span.name,
        repr(dict(span.attributes)),
        repr(dict(span.resource.attributes)),
        repr(list(span.events)),
        repr(span.status),
    ])


def _install_memory_exporter(monkeypatch):
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    exporter = InMemorySpanExporter()
    monkeypatch.setenv("NMRV2_LANGFUSE_PUBLIC_KEY", "pk-mcp-sdk")
    monkeypatch.setenv("NMRV2_LANGFUSE_SECRET_KEY", "sk-mcp-sdk")
    monkeypatch.setenv("NMRV2_LANGFUSE_HOST", "http://127.0.0.1:9")
    tracing.reset_for_tests()
    tracing.set_span_exporter_for_tests(exporter)
    return exporter


def _finished(exporter, name: str):
    return [span for span in exporter.get_finished_spans() if span.name == name]


def test_observation_level_maps_ok_and_error():
    assert tracing.observation_level("ok") == "DEFAULT"
    assert tracing.observation_level("error") == "ERROR"
    assert tracing.observation_level(_CANARY_PAYEE) == "DEFAULT"


def test_tool_body_duration_excludes_client_setup_and_rounds_to_nearest_ms(monkeypatch):
    """Setup time is not tool latency. 37.6ms of tool body is 38ms."""
    class _Clock:
        def __init__(self) -> None:
            self.t = 0.0

        def __call__(self) -> float:
            return self.t

    clock = _Clock()

    def slow_client():
        clock.t = 5.0
        return None

    monkeypatch.setattr(tracing.time, "perf_counter", clock)
    monkeypatch.setattr(tracing, "get_client", slow_client)
    with tracing.tool_span("list_transactions") as span:
        clock.t = 5.0376
        span.finish_ok({"entries": [{}], "total": 1, "payee": _CANARY_PAYEE, "amount": _CANARY_AMOUNT})
    assert span.record["duration_ms"] == 38
    assert span.record["entries_count"] == "0-5"
    assert _CANARY_PAYEE not in json.dumps(span.record)
    assert _CANARY_AMOUNT not in json.dumps(span.record)


def test_caller_label_is_allowlisted_agent_and_tags_the_record(monkeypatch):
    monkeypatch.setenv("NMR_TRACE_AGENT", "coordinator")
    tracing.reset_for_tests()
    assert tracing.caller_label() == "coordinator"
    assert tracing.session_id().startswith("coordinator-")
    fake = _RecordingLangfuse()
    monkeypatch.setattr(tracing, "get_client", lambda: fake)
    with tracing.tool_span("list_transactions") as span:
        span.finish_ok({"total": 1})
    assert span.record["agent"] == "coordinator"
    assert span.record["tool"] == "list_transactions"
    assert fake.observations[0]["name"] == "mcp:list_transactions"
    blob = json.dumps(fake.observations)
    assert "coordinator" in blob
    assert _CANARY_PAYEE not in blob


@pytest.mark.parametrize("raw", [_CANARY_PAYEE, "staff", "louis@example.test", "user-17"])
def test_unknown_caller_label_falls_back_to_louis_and_is_dropped(monkeypatch, raw):
    monkeypatch.setenv("NMR_TRACE_AGENT", raw)
    tracing.reset_for_tests()
    assert tracing.caller_label() == "louis"
    assert tracing.session_id().startswith("louis-")
    assert raw not in tracing.session_id()


def test_one_backend_route_is_on_the_tool_span(monkeypatch):
    fake = _RecordingLangfuse()
    monkeypatch.setattr(tracing, "get_client", lambda: fake)
    route = f"/api/accounts/{_CANARY_ACCOUNT}/transactions?payee={_CANARY_PAYEE}"
    with tracing.tool_span("list_transactions") as span:
        with tracing.backend_span("ledger.read", route=route, method="GET") as child:
            child.finish_ok({"payee": _CANARY_PAYEE, "amount": _CANARY_AMOUNT, "id": _CANARY_ACCOUNT})
    assert span.record["route_template"] == "/api/accounts/{account_id}/transactions"
    assert span.record["tool"] == "list_transactions"
    assert span.record["status"] == "ok"
    dumped = json.dumps({"root": span.record, "observations": fake.observations})
    for canary in _CANARIES:
        assert canary not in dumped
    child_meta = fake.observations[1]["metadata"]
    assert child_meta["route_template"] == "/api/accounts/{account_id}/transactions"
    assert child_meta["http_method"] == "GET"


def test_mixed_backend_routes_stay_on_the_child_spans(monkeypatch):
    fake = _RecordingLangfuse()
    monkeypatch.setattr(tracing, "get_client", lambda: fake)
    with tracing.tool_span("get_snapshot") as span:
        with tracing.backend_span("auth", route="/api/agent/auth", method="POST"):
            pass
        with tracing.backend_span(
            "ledger.read",
            route=f"/api/accounts/{_CANARY_ACCOUNT}/transactions",
            method="GET",
        ):
            pass
    assert "route_template" not in span.record
    assert fake.observations[1]["metadata"]["route_template"] == "/api/agent/auth"
    assert fake.observations[2]["metadata"]["route_template"] == "/api/accounts/{account_id}/transactions"
    assert _CANARY_ACCOUNT not in json.dumps(span.record)


def test_exported_tool_span_has_filterable_langfuse_attributes(monkeypatch):
    monkeypatch.setenv("NMR_GIT_SHA", "abc1234def")
    monkeypatch.setenv("NMR_TRACE_AGENT", "louis")
    exporter = _install_memory_exporter(monkeypatch)
    with tracing.tool_span("list_transactions") as span:
        span.finish_ok({"entries": [{}, {}], "total": 2})
    tracing.flush(wait=1)
    matches = _finished(exporter, "mcp:list_transactions")
    assert len({item.context.span_id for item in matches}) == 1
    exported = matches[-1]
    assert exported.attributes["langfuse.observation.type"] == "tool"
    assert exported.attributes["user.id"] == "louis"
    assert exported.attributes["session.id"] == tracing.session_id()
    assert exported.attributes["session.id"].startswith("louis-")
    tags = exported.attributes["langfuse.trace.tags"]
    assert "louis" in tags
    assert exported.attributes["langfuse.trace.name"] == "mcp:list_transactions"
    assert exported.attributes["langfuse.observation.level"] == "DEFAULT"
    assert json.loads(exported.attributes["langfuse.observation.metadata.tool"]) == "list_transactions"
    assert json.loads(exported.attributes["langfuse.observation.metadata.status"]) == "ok"
    assert json.loads(exported.attributes["langfuse.observation.metadata.agent"]) == "louis"
    assert json.loads(exported.attributes["langfuse.observation.metadata.duration_ms"]) == span.record["duration_ms"]
    assert isinstance(span.record["duration_ms"], int) and span.record["duration_ms"] >= 0
    assert exported.end_time > exported.start_time
    assert exported.resource.attributes["service.name"] == "parse-studios-nmr-v2-mcp"
    assert exported.resource.attributes["service.version"] == "abc1234def"
    assert exported.attributes["langfuse.version"] == "abc1234def"
    assert exported.attributes["langfuse.release"] == "abc1234def"


def test_exported_error_span_records_class_code_and_level_not_the_message(monkeypatch):
    exporter = _install_memory_exporter(monkeypatch)
    message = f"{_CANARY_PAYEE} {_CANARY_AMOUNT} {_CANARY_ACCOUNT} {_CANARY_DATE}"
    with pytest.raises(ValueError, match="CanaryPayeeZX91"):
        with tracing.tool_span("list_transactions"):
            raise ValueError(message)
    tracing.flush(wait=1)
    exported = _finished(exporter, "mcp:list_transactions")[-1]
    assert exported.attributes["langfuse.observation.level"] == "ERROR"
    assert exported.attributes["langfuse.observation.status_message"] == "ValueError"
    meta_status = json.loads(exported.attributes["langfuse.observation.metadata.status"])
    meta_class = json.loads(exported.attributes["langfuse.observation.metadata.error_class"])
    assert meta_status == "error"
    assert meta_class == "ValueError"
    for canary in _CANARIES:
        assert canary not in _span_blob(exported)

    tracing.reset_for_tests()
    exporter.clear()
    tracing.set_span_exporter_for_tests(exporter)
    monkeypatch.setenv("NMRV2_LANGFUSE_PUBLIC_KEY", "pk-mcp-sdk")
    monkeypatch.setenv("NMRV2_LANGFUSE_SECRET_KEY", "sk-mcp-sdk")
    monkeypatch.setenv("NMRV2_LANGFUSE_HOST", "http://127.0.0.1:9")

    class CanaryPayeeError(Exception):
        pass

    with tracing.tool_span("update_transaction") as span:
        span.finish_error(
            "CanaryPayeeError",
            error_code="NOT_FOUND",
            http_status=404,
            payload={"detail": message, "payee": _CANARY_PAYEE, "amount": _CANARY_AMOUNT, "id": _CANARY_HOUSEHOLD},
        )
    tracing.flush(wait=1)
    exported = _finished(exporter, "mcp:update_transaction")[-1]
    assert json.loads(exported.attributes["langfuse.observation.metadata.error_class"]) == "UnknownError"
    assert json.loads(exported.attributes["langfuse.observation.metadata.error_code"]) == "NOT_FOUND"
    assert json.loads(exported.attributes["langfuse.observation.metadata.status"]) == "error"
    assert exported.attributes["langfuse.observation.level"] == "ERROR"
    assert exported.attributes["langfuse.observation.status_message"] == "UnknownError"
    for canary in (*_CANARIES, "CanaryPayeeError"):
        assert canary not in _span_blob(exported)


def test_exported_spans_drop_canary_payee_amount_id_and_unlisted_release(monkeypatch):
    monkeypatch.setenv("NMR_TRACE_AGENT", _CANARY_PAYEE)
    monkeypatch.setenv("NMR_GIT_SHA", _CANARY_PAYEE)
    monkeypatch.setenv("LANGFUSE_RELEASE", _CANARY_PAYEE)
    monkeypatch.setenv("GITHUB_SHA", _CANARY_ACCOUNT)
    exporter = _install_memory_exporter(monkeypatch)
    route = f"/api/accounts/{_CANARY_ACCOUNT}/balance?on={_CANARY_DATE}"
    with tracing.tool_span("get_snapshot") as span:
        span.metadata["memo"] = _CANARY_PAYEE
        span.metadata["user_id"] = _CANARY_HOUSEHOLD
        span.metadata["tags"] = [_CANARY_PAYEE]
        with tracing.backend_span("ledger.read", route=route, method="GET") as child:
            child.finish_ok({
                "payee": _CANARY_PAYEE,
                "amount": _CANARY_AMOUNT,
                "account_id": _CANARY_ACCOUNT,
                "household_id": _CANARY_HOUSEHOLD,
                "occurred_on": _CANARY_DATE,
                "entries": [{}],
            })
        span.finish_ok({
            "payee": _CANARY_PAYEE,
            "amount": _CANARY_AMOUNT,
            "id": _CANARY_ACCOUNT,
            "household_id": _CANARY_HOUSEHOLD,
            "occurred_on": _CANARY_DATE,
            "memo": "birthday cake",
            "entries": [{}],
            "total": 1,
        })
    tracing.flush(wait=1)
    finished = exporter.get_finished_spans()
    assert finished
    for exported in finished:
        blob = _span_blob(exported)
        for canary in (*_CANARIES, "birthday cake"):
            assert canary not in blob
        assert exported.attributes.get("user.id") == "louis"
        tags = exported.attributes.get("langfuse.trace.tags")
        assert tags is not None and "louis" in tags and _CANARY_PAYEE not in tags
    root = _finished(exporter, "mcp:get_snapshot")[-1]
    assert json.loads(root.attributes["langfuse.observation.metadata.tool"]) == "get_snapshot"
    assert json.loads(root.attributes["langfuse.observation.metadata.entries_count"]) == "0-5"
    assert root.resource.attributes["service.name"] == "parse-studios-nmr-v2-mcp"
    assert root.resource.attributes["service.version"] == "unversioned"
    assert root.attributes["langfuse.version"] == "unversioned"
    assert root.attributes["langfuse.release"] == "unversioned"
    assert json.loads(root.attributes["langfuse.observation.metadata.route_template"]) == "/api/accounts/{account_id}/balance"
    child = _finished(exporter, "ledger.read")[-1]
    assert json.loads(child.attributes["langfuse.observation.metadata.route_template"]) == "/api/accounts/{account_id}/balance"
    assert child.attributes["langfuse.observation.type"] == "span"
    assert root.end_time > root.start_time


def test_exported_span_timing_covers_the_tool_body(monkeypatch):
    import time

    exporter = _install_memory_exporter(monkeypatch)
    with tracing.tool_span("list_categories"):
        time.sleep(0.05)
    tracing.flush(wait=1)
    exported = _finished(exporter, "mcp:list_categories")[-1]
    elapsed_ms = (exported.end_time - exported.start_time) / 1_000_000
    assert elapsed_ms >= 40
    assert exported.attributes["langfuse.observation.type"] == "tool"
    recorded = json.loads(exported.attributes["langfuse.observation.metadata.duration_ms"])
    assert isinstance(recorded, int) and recorded >= 40
