"""Catalog-driven privacy sweep for every registered MCP tool.

Each name in REGISTERED_TOOLS must have either a synthetic success fixture or
an explicit expected refusal. An unmapped tool fails. A success-mapped tool
that refuses fails. Raw synthetic payee, memo, person, and account markers
must not appear in masked text, structured content, error messages, or
recorded telemetry.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import jsonschema
import privacy_gate
import pytest
from mcp.shared.memory import create_connected_server_and_client_session

from catalog import REGISTERED_TOOLS, TOOL_CATALOG
from privacy_catalog_support import (
    CENTS,
    TOOL_PRIVACY_CASES,
    assert_customer_bands,
    assert_no_markers,
    install_catalog_server,
    result_blob,
    walk_personal_cents,
)
from test_langfuse_tracing import _RecordingLangfuse

_SCHEMA_TOOLS = {
    spec["name"] for spec in TOOL_CATALOG if spec.get("outputSchema") is not None
}


class _Recorder(_RecordingLangfuse):
    def dump(self) -> str:
        return json.dumps(self.observations, default=str)


def test_every_registered_tool_has_a_privacy_case() -> None:
    registered = list(REGISTERED_TOOLS)
    catalog_names = [spec["name"] for spec in TOOL_CATALOG]
    assert catalog_names == registered[:-1]
    assert registered[-1] == "send_feedback"
    assert len(registered) == 53
    missing = sorted(set(registered) - set(TOOL_PRIVACY_CASES))
    extra = sorted(set(TOOL_PRIVACY_CASES) - set(registered))
    assert missing == [], f"unmapped registered tools: {missing}"
    assert extra == [], f"privacy cases for unknown tools: {extra}"
    successes = 0
    refusals = 0
    refused = set()
    for name, case in TOOL_PRIVACY_CASES.items():
        kind = case.get("expect")
        assert kind in {"success", "refusal"}, f"{name} must expect success or refusal"
        assert "arguments" in case, f"{name} is missing call arguments"
        if kind == "success":
            successes += 1
        else:
            refusals += 1
            refused.add(name)
            assert isinstance(case.get("body"), dict), f"{name} refusal needs an expected body"
    assert successes >= 1, "a blanket denial cannot satisfy the catalog sweep"
    assert refused == {
        "update_transaction",
        "dismiss_duplicate_pair",
        "stop_scheduled",
        "categorize_rows",
        "forecast_what_if",
        "apply_owner_answers",
    }
    for name in (
        "delete_transaction",
        "match_scheduled_occurrence",
        "skip_scheduled_occurrence",
        "unmatch_scheduled_occurrence",
        "unskip_scheduled_occurrence",
        "clear_posted",
        "reconcile_statement",
    ):
        assert TOOL_PRIVACY_CASES[name]["expect"] == "success", name


@pytest.fixture()
def customer_catalog(tmp_path, monkeypatch):
    recorder = _Recorder()
    server = install_catalog_server(
        monkeypatch, tmp_path, personal=False, error_mode=False, recorder=recorder
    )
    return server, recorder


@pytest.fixture()
def customer_catalog_errors(tmp_path, monkeypatch):
    recorder = _Recorder()
    server = install_catalog_server(
        monkeypatch, tmp_path, personal=False, error_mode=True, recorder=recorder
    )
    return server, recorder


@pytest.fixture()
def personal_catalog(tmp_path, monkeypatch):
    recorder = _Recorder()
    server = install_catalog_server(
        monkeypatch, tmp_path, personal=True, error_mode=False, recorder=recorder
    )
    return server, recorder


async def _call(session, name: str, arguments: dict[str, Any]):
    return await session.call_tool(name, arguments)


async def _issued_handles(session) -> list[str]:
    listed = await session.call_tool("list_transactions", {"account_id": 1})
    assert listed.isError is False, listed.content[0].text
    body = json.loads(listed.content[0].text)
    handles = [
        entry["id"]
        for entry in body["entries"]
        if isinstance(entry.get("id"), str) and entry["id"].isdigit() is False
    ]
    assert len(handles) >= 2, body
    return handles


async def _exercise(server, recorder, *, personal: bool, error_mode: bool) -> None:
    schemas: dict[str, Any] = {}
    blobs: list[str] = []
    payloads: list[Any] = []
    async with create_connected_server_and_client_session(server.server) as session:
        listed = await session.list_tools()
        blobs.append(listed.model_dump_json())
        schemas = {tool.name: tool.outputSchema for tool in listed.tools}
        handles: list[str] = []
        flags = getattr(server, "_privacy_catalog_flags", None)
        if error_mode and isinstance(flags, dict):
            flags["error_mode"] = False
        handles = await _issued_handles(session)
        if error_mode and isinstance(flags, dict):
            flags["error_mode"] = True
        for name in REGISTERED_TOOLS:
            case = TOOL_PRIVACY_CASES[name]
            arguments = dict(case["arguments"])
            setup = case.get("setup")
            if setup == "issued_handle":
                arguments["id"] = handles[0]
            elif setup == "issued_occurrence":
                arguments["occurrence_id"] = handles[0]
            elif setup == "issued_handles":
                arguments["occurrence_id"] = handles[0]
                arguments["bank_entry_id"] = handles[1]
            result = await _call(session, name, arguments)
            blob = result_blob(result)
            blobs.append(blob)
            payloads.append(json.loads(result.content[0].text))
            if result.structuredContent is not None:
                payloads.append(result.structuredContent)
            if error_mode:
                # Local catalog text never leaves the process. A morning-snapshot
                # backend failure is a closed unknown shell, not an MCP error.
                if name == "get_server_capabilities":
                    assert result.isError is False, blob
                elif name == "morning_snapshot":
                    body = json.loads(result.content[0].text)
                    assert result.isError is False, blob
                    assert body.get("available", {}).get("status") == "unknown", body
                else:
                    assert result.isError is True, f"{name} error path succeeded: {blob}"
                continue
            if case["expect"] == "success":
                assert result.isError is False, f"{name} unexpectedly refused: {blob}"
                if name in _SCHEMA_TOOLS:
                    assert result.structuredContent is not None, name
                    jsonschema.validate(
                        instance=result.structuredContent, schema=schemas[name]
                    )
                    assert json.loads(result.content[0].text) == result.structuredContent
            else:
                assert result.isError is True, f"{name} unexpectedly succeeded: {blob}"
                body = json.loads(result.content[0].text)
                expected = case["body"]
                assert body["status"] == expected["status"], (name, body)
                assert body["code"] == expected["code"], (name, body)
                if "detail" in expected:
                    assert body.get("detail") == expected["detail"], (name, body)
    seen = "\n".join(blobs + [recorder.dump(), server.server.instructions or ""])
    assert_no_markers(seen)
    if personal:
        allowed = set(privacy_gate._EXACT_MONEY_KEYS)
        for payload in payloads:
            walk_personal_cents(payload, None, allowed)
        assert any(cents in seen for cents in CENTS), (
            "personal sweep saw no exact cents; approved fields were not exercised"
        )
    else:
        assert_customer_bands(seen)


def test_customer_catalog_success_and_refusal_mask_markers(customer_catalog) -> None:
    server, recorder = customer_catalog
    asyncio.run(_exercise(server, recorder, personal=False, error_mode=False))


def test_customer_catalog_error_path_masks_markers(customer_catalog_errors) -> None:
    server, recorder = customer_catalog_errors
    asyncio.run(_exercise(server, recorder, personal=False, error_mode=True))


def test_personal_catalog_keeps_cents_on_approved_fields_only(personal_catalog) -> None:
    server, recorder = personal_catalog
    asyncio.run(_exercise(server, recorder, personal=True, error_mode=False))


def test_capability_mask_does_not_poison_later_tool_egress(customer_catalog) -> None:
    """Catalog field names must not become vault secrets that block later tools."""
    server, recorder = customer_catalog

    async def _run() -> None:
        async with create_connected_server_and_client_session(server.server) as session:
            caps = await session.call_tool("get_server_capabilities", {})
            assert caps.isError is False, caps.content[0].text
            body = json.loads(caps.content[0].text)
            assert body["tools"] == list(REGISTERED_TOOLS)
            assert body["name"] == "nmr-v2-mcp"
            sent = await session.call_tool(
                "send_package_to_accountant", {"account_id": 1, "month": "2026-10"}
            )
            assert sent.isError is False, sent.content[0].text
            blob = result_blob(caps) + result_blob(sent) + recorder.dump()
            assert_no_markers(blob)

    asyncio.run(_run())
