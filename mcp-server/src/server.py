"""NMR-V2 MCP server. One catalog — do not port the v1 tool list."""

from __future__ import annotations

import importlib
import json
import os
import sys
from datetime import date
from typing import Any

import httpx
import jsonschema
from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import TextContent, Tool

import feedback
import local_read
import output_schemas
import partial_gate
import personal_mode
import privacy_gate
import tracing
from accountant import load_accountant_instructions
from catalog import REGISTERED_TOOLS, TOOL_CATALOG
from client import NmrHttpClient, api_error_payload, error_code, raise_for_api_status, tool_error, trace_response
from tools import (
    add_transactions,
    assign_envelope,
    budget_guard_rebalance,
    clear_posted,
    close_month,
    delete_transaction,
    dismiss_duplicate_pair,
    get_auth_status,
    get_ready_to_assign,
    get_server_capabilities,
    morning_snapshot,
    get_snapshot,
    list_categories,
    list_category_rules,
    create_category_rule,
    explain_category,
    apply_rules,
    categorize_rows,
    suggest_category,
    suggest_month_plan,
    list_envelopes,
    list_envelope_history,
    list_scheduled,
    apply_projection,
    forecast_what_if,
    forward_runway,
    get_transaction,
    list_transactions,
    read_balances,
    read_month_summary,
    read_transactions,
    stop_scheduled,
    match_scheduled_occurrence,
    skip_scheduled_occurrence,
    unmatch_scheduled_occurrence,
    unskip_scheduled_occurrence,
    answer_cpa_followup,
    export_month_package,
    get_reconciliation,
    merge_categories,
    privacy_status,
    reconcile_statement,
    record_statement,
    remove_import_batch,
    send_package_to_accountant,
    update_transaction,
    upsert_scheduled,
    create_client_account,
    import_bank_feed,
    apply_owner_answers,
    ask_owner,
    voice_query,
)


def _api_base_url() -> str:
    """Same default as /health. Unset NMR_API_BASE_URL is http://localhost:8010."""
    return personal_mode.api_base_url()


def _automation_caller(client: object) -> bool:
    """True when the signed-in MCP caller is the shared automation reader."""
    me = getattr(client, "me", None)
    if not callable(me):
        return False
    try:
        profile = me()
    except Exception:
        return False
    return isinstance(profile, dict) and bool(profile.get("is_automation"))


def _agent_client() -> NmrHttpClient:
    base_url = _api_base_url()
    secret = os.environ.get("NMR_AGENT_USER_SECRET") or os.environ.get("NMR_AGENT_SECRET")
    if not secret:
        raise RuntimeError("NMR_AGENT_USER_SECRET or NMR_AGENT_SECRET is required")
    http = httpx.Client(base_url=base_url, timeout=30.0)
    with tracing.backend_span("auth", route="/api/agent/auth", method="POST",
                              module="server", function="_agent_client") as span:
        response = http.post("/api/agent/auth", json={"agent_secret": secret})
        trace_response(span, response, method="POST", route="/api/agent/auth")
        raise_for_api_status(response)
    body = response.json()
    token = body["access_token"]
    credential_id = body.get("credential_id")
    if not isinstance(credential_id, str) or not credential_id.strip():
        raise RuntimeError("agent login did not return a credential id")
    return NmrHttpClient(http=http, token=token, credential_id=credential_id.strip())


def _instructions() -> str:
    text = load_accountant_instructions()
    return text + privacy_gate.gate_instructions() if privacy_gate.enabled() else text


def _import_instructions() -> str:
    """Catalog text frozen before /health. Import must not call the backend.

    ``main`` replaces this with ``_instructions`` after the health snapshot.
    """
    text = load_accountant_instructions()
    if not privacy_gate.enabled():
        return text
    extra = (
        privacy_gate._PERSONAL_GATE_INSTRUCTIONS
        if personal_mode._env_personal()
        else privacy_gate.GATE_INSTRUCTIONS
    )
    return text + extra


server = Server("nmr-v2-mcp", instructions=_import_instructions())


def apply_health_instructions() -> None:
    """Replace the import-time catalog with the backend's /health label."""
    server.instructions = _instructions()


_OUTPUT_SCHEMA_ATTRS = {
    "read_transactions": "READ_TRANSACTIONS_OUTPUT",
    "read_month_summary": "READ_MONTH_SUMMARY_OUTPUT",
    "read_balances": "READ_BALANCES_OUTPUT",
    "list_transactions": "LIST_TRANSACTIONS_OUTPUT",
    "get_reconciliation": "GET_RECONCILIATION_OUTPUT",
    "privacy_status": "PRIVACY_STATUS_OUTPUT",
    "reconcile_statement": "RECONCILE_STATEMENT_OUTPUT",
}


def adopt_backend_schema() -> None:
    """Rebuild output schemas from /health and point the catalog at them.

    The import-time schema follows env so collection does not call the
    backend. ``main`` adopts the backend label before it serves tools.
    """
    personal_mode.note_schema_personal(privacy_gate._personal_deployment())
    rebuilt = importlib.reload(output_schemas)
    for spec in TOOL_CATALOG:
        attr = _OUTPUT_SCHEMA_ATTRS.get(spec["name"])
        if attr is not None:
            spec["outputSchema"] = getattr(rebuilt, attr)


_PERSONAL_CATALOG_TEXT = (
    (
        "At most two sentences for voice. Dollar ranges, no payee names, no exact cents.",
        "At most two sentences for voice. Money fields are exact cents. No payee names.",
    ),
    (
        "Dollar amounts in this tool are ranges for every caller.",
        "Dollar amounts on money fields in this tool are exact cents. Other numbers stay ranges.",
    ),
    (
        "Returns dollar ranges and statuses.",
        "Returns exact cents on money fields, and statuses.",
    ),
    (
        "Exact cents and real names are returned only to an owner password session "
        "on GET /api/accounts/{account_id}/morning-snapshot.",
        "Money fields are exact cents. Real names stay on an owner password session "
        "on GET /api/accounts/{account_id}/morning-snapshot.",
    ),
    (
        "amount ranges",
        "exact cents on money fields",
    ),
)


def _personal_catalog_text(value: Any) -> Any:
    """Copy catalog text so the customer strings stay on the module."""
    if isinstance(value, str):
        for old, new in _PERSONAL_CATALOG_TEXT:
            value = value.replace(old, new)
        return value
    if isinstance(value, list):
        return [_personal_catalog_text(item) for item in value]
    if isinstance(value, dict):
        return {key: _personal_catalog_text(item) for key, item in value.items()}
    return value


def tool_definitions() -> list[Tool]:
    personal = privacy_gate._personal_deployment()
    tools: list[Tool] = []
    for spec in TOOL_CATALOG:
        description = spec["description"]
        output_schema = spec.get("outputSchema")
        if personal:
            description = _personal_catalog_text(description)
            if output_schema is not None:
                output_schema = _personal_catalog_text(output_schema)
        kwargs: dict[str, Any] = {
            "name": spec["name"],
            "description": description,
            "inputSchema": spec["inputSchema"],
        }
        if output_schema is not None:
            kwargs["outputSchema"] = output_schema
        tools.append(Tool(**kwargs))
    if not any(tool.name == "send_feedback" for tool in tools):
        tools.append(
            Tool(
                name="send_feedback",
                description=feedback.feedback_description(),
                inputSchema=feedback.feedback_schema(),
            )
        )
    return tools





@server.list_tools()
async def list_tools() -> list[Tool]:
    return tool_definitions()


def _output_schema(name: str) -> dict[str, Any] | None:
    for tool in tool_definitions():
        if tool.name == name:
            return tool.outputSchema
    return None


class _ToolCallError(Exception):
    """Tool failure whose message is the JSON body returned to the client."""


def _tool_failure(payload: dict[str, Any]) -> bool:
    """True when the tool body is a failure, including a returned HTTP 400.

    A successful import can include an errors count. That field is not a failure.
    """
    status_code = payload.get("status")
    if isinstance(status_code, int) and status_code >= 400:
        return True
    return set(payload) == {"error"}


def _masked_branch(schema: dict[str, Any]) -> dict[str, Any]:
    """The masked oneOf branch. A schema without oneOf is already that shape."""
    branches = schema.get("oneOf")
    if isinstance(branches, list) and len(branches) >= 2 and isinstance(branches[1], dict):
        return branches[1]
    return schema


def _fit_schema(value: Any, schema: dict[str, Any]) -> Any:
    """Drop keys the masked schema does not name. Values are left for validation.

    The gate ranges money and seals ids, and it also leaves ledger fields the
    schema does not declare. Those fields would fail additionalProperties and
    the SDK would echo them. The declared keys stay; nothing else is returned.
    """
    if not isinstance(schema, dict):
        return value
    if schema.get("type") == "array" and isinstance(value, list):
        item = schema.get("items")
        if isinstance(item, dict):
            return [_fit_schema(entry, item) for entry in value]
        return value
    if schema.get("type") == "object" and isinstance(value, dict):
        props = schema.get("properties")
        if not isinstance(props, dict):
            return value
        fitted: dict[str, Any] = {}
        for key, sub in props.items():
            if key not in value:
                continue
            fitted[key] = _fit_schema(value[key], sub if isinstance(sub, dict) else {})
        return fitted
    for key in ("anyOf", "oneOf"):
        options = schema.get(key)
        if not isinstance(options, list):
            continue
        for option in options:
            if isinstance(option, dict) and option.get("type") == "object" and isinstance(value, dict):
                return _fit_schema(value, option)
        return value
    return value


def _tool_call_result(
    name: str,
    payload: dict[str, Any],
    arguments: dict | None = None,
    *,
    mask: bool = True,
) -> list[TextContent] | tuple[list[TextContent], dict[str, Any]]:
    """Text JSON for older clients, plus structuredContent when a schema is declared.

    The low-level SDK rejects a schema-backed tool that returns only text
    (``outputSchema defined but no structured output returned``). An error
    object is not a summary, and this SDK has no way to return ``isError``
    except by raising, which skips that schema check and keeps the JSON body.
    """
    if privacy_gate.deployment_flipped():
        raise _ToolCallError(json.dumps(privacy_gate.UNIFORM_GATE_ERROR))
    if mask and privacy_gate.static_tool_error(payload):
        mask = False
    masked = mask and privacy_gate.masks_session()
    payload = _gated(
        payload,
        f"mcp:{name}",
        arguments,
        run=masked,
    )
    if masked and isinstance(payload, dict):
        payload = local_read.stamp_masked_accounts(payload)
    encoded = json.dumps(payload)
    if _tool_failure(payload):
        tracing.finish_error(
            "ToolCallError",
            error_code=str(payload.get("code") or "") or None,
            http_status=payload.get("status") if isinstance(payload.get("status"), int) else None,
        )
        raise _ToolCallError(encoded)
    tracing.finish_ok(payload)
    schema = _output_schema(name)
    if masked and schema is not None:
        # Owner payloads stay as the tool returned them. A masked payload is
        # cut down to the masked branch, then checked here. The SDK would
        # otherwise copy a rejected value into the error text.
        payload = _fit_schema(payload, _masked_branch(schema))
        encoded = json.dumps(payload)
        try:
            jsonschema.validate(instance=payload, schema=schema)
        except jsonschema.ValidationError:
            raise _ToolCallError(json.dumps(privacy_gate.UNIFORM_GATE_ERROR)) from None
    content = [TextContent(type="text", text=encoded)]
    if schema is None:
        return content
    return (content, payload)


def _closed_if_flipped() -> str | None:
    """Uniform refusal when the live deployment disagrees with the imported schema."""
    if privacy_gate.deployment_flipped():
        return json.dumps(privacy_gate.UNIFORM_GATE_ERROR)
    return None


def _gate_error_body(body: dict[str, Any]) -> dict[str, Any]:
    """Privacy-gate refusals use the same {status, code, detail} shape as other tools."""
    if {"status", "code", "detail"} <= set(body):
        return body
    code = str(body.get("error") or "privacy_gate").upper()
    detail = body.get("reason")
    if detail is None and body.get("kinds") is not None:
        kinds = body["kinds"]
        detail = ", ".join(str(item) for item in kinds) if isinstance(kinds, list) else str(kinds)
    if not isinstance(detail, str) or not detail:
        detail = code
    return tool_error(503, code, detail)


def _gated(
    payload: Any,
    purpose: str,
    arguments: dict | None = None,
    *,
    run: bool | None = None,
) -> Any:
    """Privacy gate: what the agent sees. A refusal is an error with kinds only."""
    if run is None:
        run = privacy_gate.masks_session()
    account = ""
    if isinstance(arguments, dict) and arguments.get("account_id") is not None:
        account = str(arguments["account_id"])
    try:
        with tracing.guard_span(
            "guard.mask_outbound",
            enabled=run,
            blocked_errors=(privacy_gate.GateError,),
        ):
            if not run:
                return payload
            return privacy_gate.mask_result(payload, purpose, account)
    except privacy_gate.GateError as exc:
        body = _gate_error_body(exc.body)
        tracing.finish_error(
            "GateError",
            error_code=str(body.get("code") or "") or None,
            http_status=body.get("status") if isinstance(body.get("status"), int) else None,
        )
        raise _ToolCallError(json.dumps(body)) from None


def _tool_error_from_http(exc: httpx.HTTPStatusError) -> dict[str, Any]:
    """Prefer a {status, code, detail} message; otherwise read that shape from the body."""
    try:
        parsed = json.loads(str(exc))
    except json.JSONDecodeError:
        parsed = None
    if isinstance(parsed, dict) and "status" in parsed and "detail" in parsed:
        code = parsed.get("code") or error_code(parsed["status"], parsed["detail"])
        return tool_error(parsed["status"], str(code), parsed["detail"])
    return api_error_payload(exc.response)


@server.call_tool(validate_input=False)
async def call_tool(
    name: str, arguments: dict
) -> list[TextContent] | tuple[list[TextContent], dict[str, Any]]:
    """Schemas are advertised to clients. This process does not reject them first.

    A maxItems check here would replace the backend's "Max 100 entries per call"
    with a schema error and drop that detail.
    """
    # Local feedback must not open a trace span. A span can export to Langfuse.
    if name == "send_feedback":
        try:
            return _call_tool(name, arguments)
        except _ToolCallError as exc:
            closed = _closed_if_flipped()
            if closed is not None:
                raise _ToolCallError(closed) from None
            # No trace span: the note must not leave this host. A masked
            # session still must not see the sign-in error text.
            try:
                body = json.loads(str(exc))
            except json.JSONDecodeError:
                raise
            if (
                isinstance(body, dict)
                and privacy_gate.masks_session()
                and not partial_gate.active()
                and not privacy_gate.static_tool_error(body)
            ):
                body = _gated(body, "mcp:send_feedback:error", None)
                raise _ToolCallError(json.dumps(body)) from exc
            raise
        finally:
            privacy_gate.bind_client(None)
    with tracing.tool_span(name) as span:
        try:
            return _call_tool(name, arguments)
        except _ToolCallError:
            closed = _closed_if_flipped()
            if closed is not None:
                raise _ToolCallError(closed) from None
            raise
        except httpx.HTTPStatusError as exc:
            closed = _closed_if_flipped()
            if closed is not None:
                span.finish_error(type(exc).__name__, error_code="PRIVACY_GATE", http_status=503)
                raise _ToolCallError(closed) from exc
            body = _tool_error_from_http(exc)
            if not privacy_gate.static_tool_error(body) and not partial_gate.active():
                body = _gated(body, f"mcp:{name}:error", arguments)
            span.finish_error(
                type(exc).__name__,
                error_code=str(body.get("code") or "") or None,
                http_status=body.get("status") if isinstance(body.get("status"), int) else None,
            )
            raise _ToolCallError(json.dumps(body)) from exc
        except Exception as exc:
            closed = _closed_if_flipped()
            if closed is not None:
                span.finish_error(type(exc).__name__, error_code="PRIVACY_GATE", http_status=503)
                raise _ToolCallError(closed) from exc
            if not privacy_gate.masks_session() or partial_gate.active():
                span.finish_error(type(exc).__name__)
                raise
            body = _gated(
                {"error": type(exc).__name__, "detail": str(exc)},
                f"mcp:{name}:error",
                arguments,
            )
            span.finish_error(type(exc).__name__)
            raise _ToolCallError(json.dumps(body)) from exc
        finally:
            privacy_gate.bind_client(None)


def _call_tool(
    name: str, arguments: dict
) -> list[TextContent] | tuple[list[TextContent], dict[str, Any]]:
    if name not in REGISTERED_TOOLS:
        with tracing.backend_span("catalog", module="server", function="_call_tool") as span:
            span.finish_error("ToolCallError", error_code="NOT_IMPLEMENTED", http_status=501)
        return _tool_call_result(
            name, tool_error(501, "NOT_IMPLEMENTED", "not implemented"), arguments
        )
    decision = local_read.profile()
    if decision == "closed":
        return _tool_call_result(
            name, dict(privacy_gate.UNIFORM_GATE_ERROR), arguments, mask=False
        )
    partial = decision != "local" and partial_gate.active()
    exact = decision == "local" or partial
    local_writes = frozenset({"add_transactions", "assign_envelope", "budget_guard_rebalance"})
    if decision == "local" and name not in privacy_gate._LOCAL_READS and name not in local_writes:
        return _tool_call_result(name, dict(local_read.WRITE_REFUSAL), arguments, mask=False)
    if exact and (name in local_writes or partial):
        blocked_scope = local_read.write_scope_refusal(arguments or {})
        if blocked_scope is not None:
            return _tool_call_result(name, blocked_scope, arguments, mask=False)
    arguments = dict(arguments or {})
    if name == "send_feedback":
        try:
            intent = feedback.take_intent(arguments)
        except feedback.IntentError:
            return _tool_call_result(name, feedback.intent_error(), arguments, mask=False)
    else:
        arguments.pop("intent", None)
        intent = None
    if exact:
        blocked = privacy_gate.local_sealed_handle_refusal(name, arguments)
        if blocked is not None:
            return _tool_call_result(name, blocked, arguments, mask=False)
    if name == "send_feedback":
        if privacy_gate.deployment_flipped():
            return _tool_call_result(
                name, dict(privacy_gate.UNIFORM_GATE_ERROR), None, mask=False
            )
        try:
            client = _agent_client()
            privacy_gate.bind_client(client)
            client.me()
        except httpx.HTTPStatusError as exc:
            return _tool_call_result(name, _tool_error_from_http(exc), None, mask=False)
        return _tool_call_result(
            name,
            feedback.build_feedback(arguments, intent),
            None,
            mask=False,
        )
    if (
        name == "add_transactions"
        and isinstance(arguments, dict)
        and isinstance(arguments.get("entries"), list)
        and len(arguments["entries"]) > 100
    ):
        # The backend says this after an owner write. A caller who cannot
        # write never reaches that check, so the same sentence is returned
        # here. The HTTP tool function still lets the backend refuse first.
        return _tool_call_result(
            name,
            tool_error(400, "MAX_ENTRIES", "Max 100 entries per call"),
            arguments,
            mask=False,
        )
    client = _agent_client()
    privacy_gate.bind_client(client)
    if (
        not exact
        and name in {"add_transactions", "assign_envelope", "budget_guard_rebalance"}
        and privacy_gate.masks_session(client)
        and _automation_caller(client)
    ):
        return _tool_call_result(name, dict(local_read.WRITE_REFUSAL), arguments, mask=False)
    gate_on = privacy_gate.masks_session() and not exact
    try:
        with tracing.guard_span(
            "guard.restore_inbound",
            enabled=gate_on,
            blocked_errors=(privacy_gate.GateError,),
        ):
            if gate_on:
                arguments = privacy_gate.unmask_arguments(arguments)
    except privacy_gate.GateError as exc:
        closed = _closed_if_flipped()
        if closed is not None:
            tracing.finish_error("GateError", error_code="PRIVACY_GATE", http_status=503)
            raise _ToolCallError(closed) from None
        body = _gate_error_body(exc.body)
        tracing.finish_error(
            "GateError",
            error_code=str(body.get("code") or "") or None,
            http_status=body.get("status") if isinstance(body.get("status"), int) else None,
        )
        raise _ToolCallError(json.dumps(body)) from None
    try:
        with tracing.guard_span(
            "guard.prime",
            enabled=gate_on,
            blocked_errors=(privacy_gate.GateError,),
        ):
            if gate_on:
                privacy_gate.prime(client)
    except privacy_gate.GateError as exc:
        closed = _closed_if_flipped()
        if closed is not None:
            tracing.finish_error("GateError", error_code="PRIVACY_GATE", http_status=503)
            raise _ToolCallError(closed) from None
        body = _gate_error_body(exc.body)
        tracing.finish_error(
            "GateError",
            error_code=str(body.get("code") or "") or None,
            http_status=body.get("status") if isinstance(body.get("status"), int) else None,
        )
        raise _ToolCallError(json.dumps(body)) from None
    louis_books = False
    if gate_on:
        access = privacy_gate.louis_book_access(
            name, arguments if isinstance(arguments, dict) else {}, client
        )
        if access == "deny":
            return _tool_call_result(
                name, dict(privacy_gate.LOUIS_BOOK_DENIAL), arguments, mask=False
            )
        if access == "allow":
            louis_books = True
            if name in privacy_gate._LOUIS_READS and isinstance(arguments, dict):
                arguments = privacy_gate.clamp_masked_page(arguments)
        else:
            if isinstance(arguments, dict):
                arguments = privacy_gate.clamp_masked_page(arguments)
            canned = privacy_gate.masked_row_result(name, arguments)
            if canned is not None:
                # A read is already the masked page slot. Masking it again would
                # mint new handles for a nested row list, so the follow-up would
                # no longer match the slot. Errors still go through the gate.
                failed = isinstance(canned.get("status"), int) and canned["status"] >= 400
                if not failed:
                    canned = local_read.stamp_masked_accounts(canned)
                return _tool_call_result(name, canned, arguments, mask=failed)
    if name == "get_server_capabilities":
        payload = get_server_capabilities()
    elif name == "get_auth_status":
        payload = get_auth_status(client)
    elif name == "get_snapshot":
        raw = (arguments or {}).get("as_of")
        as_of = date.fromisoformat(raw) if raw else None
        account_raw = (arguments or {}).get("account_id")
        snapshot_account = int(account_raw) if account_raw is not None else None
        payload = get_snapshot(client, as_of=as_of, account_id=snapshot_account)
    elif name == "add_transactions":
        payload = add_transactions(client, arguments or {})
    elif name == "list_transactions":
        payload = list_transactions(client, arguments or {})
    elif name == "read_transactions":
        payload = read_transactions(client, arguments or {})
    elif name == "read_month_summary":
        payload = read_month_summary(client, arguments or {})
    elif name == "read_balances":
        payload = read_balances(client, arguments or {})
    elif name == "get_transaction":
        raw_id = (arguments or {}).get("id")
        if isinstance(raw_id, bool) or not isinstance(raw_id, int):
            payload = tool_error(400, "BAD_ARGUMENTS", "id must be an integer")
        else:
            payload = get_transaction(client, raw_id)
    elif name == "apply_projection":
        payload = apply_projection(client, arguments or {})
    elif name == "forecast_what_if":
        payload = forecast_what_if(client, arguments or {})
    elif name == "forward_runway":
        payload = forward_runway(client, arguments or {})
    elif name == "clear_posted":
        payload = clear_posted(client, arguments or {})
    elif name == "update_transaction":
        payload = update_transaction(client, arguments or {})
    elif name == "delete_transaction":
        payload = delete_transaction(client, arguments or {})
    elif name == "remove_import_batch":
        payload = remove_import_batch(client, arguments or {})
    elif name == "dismiss_duplicate_pair":
        payload = dismiss_duplicate_pair(client, arguments or {})
    elif name == "assign_envelope":
        payload = assign_envelope(client, arguments or {})
    elif name == "budget_guard_rebalance":
        payload = budget_guard_rebalance(client, arguments or {})
    elif name == "list_envelopes":
        payload = list_envelopes(client, arguments or {})
    elif name == "list_envelope_history":
        payload = list_envelope_history(client, arguments or {})
    elif name == "get_ready_to_assign":
        payload = get_ready_to_assign(client, arguments or {})
    elif name == "morning_snapshot":
        payload = morning_snapshot(client, arguments or {})
    elif name == "close_month":
        payload = close_month(client, arguments or {})
    elif name == "upsert_scheduled":
        payload = upsert_scheduled(client, arguments or {})
    elif name == "list_scheduled":
        payload = list_scheduled(client, arguments or {})
    elif name == "stop_scheduled":
        payload = stop_scheduled(client, arguments or {})
    elif name == "match_scheduled_occurrence":
        payload = match_scheduled_occurrence(client, arguments or {})
    elif name == "skip_scheduled_occurrence":
        payload = skip_scheduled_occurrence(client, arguments or {})
    elif name == "unmatch_scheduled_occurrence":
        payload = unmatch_scheduled_occurrence(client, arguments or {})
    elif name == "unskip_scheduled_occurrence":
        payload = unskip_scheduled_occurrence(client, arguments or {})
    elif name == "list_categories":
        payload = list_categories(client)
    elif name == "list_category_rules":
        payload = list_category_rules(client, arguments or {})
    elif name == "create_category_rule":
        payload = create_category_rule(client, arguments or {})
    elif name == "explain_category":
        payload = explain_category(client, arguments or {})
    elif name == "apply_rules":
        payload = apply_rules(client, arguments or {})
    elif name == "categorize_rows":
        payload = categorize_rows(client, arguments or {})
    elif name == "suggest_category":
        payload = suggest_category(client, arguments or {})
    elif name == "suggest_month_plan":
        payload = suggest_month_plan(client, arguments or {})
    elif name == "merge_categories":
        payload = merge_categories(client, arguments or {})
    elif name == "reconcile_statement":
        payload = reconcile_statement(client, arguments or {})
    elif name == "record_statement":
        payload = record_statement(client, arguments or {})
    elif name == "get_reconciliation":
        payload = get_reconciliation(client, arguments or {})
    elif name == "create_client_account":
        payload = create_client_account(client, arguments or {})
    elif name == "import_bank_feed":
        payload = import_bank_feed(client, arguments or {})
    elif name == "export_month_package":
        payload = export_month_package(client, arguments or {})
    elif name == "send_package_to_accountant":
        payload = send_package_to_accountant(client, arguments or {})
    elif name == "answer_cpa_followup":
        payload = answer_cpa_followup(client, arguments or {})
    elif name == "privacy_status":
        payload = privacy_status(client)
    elif name == "ask_owner":
        payload = ask_owner(client, arguments or {})
    elif name == "apply_owner_answers":
        payload = apply_owner_answers(client, arguments or {})
    elif name == "voice_query":
        payload = voice_query(client, arguments or {})
    else:
        payload = tool_error(501, "NOT_IMPLEMENTED", "not implemented")
    # A fixed {status, code, detail} sentence has no caller data. Masking it
    # would replace that sentence when the gate cannot run.
    if exact:
        payload = local_read.project_read(payload)
        schema = _output_schema(name)
        failed = isinstance(payload, dict) and isinstance(payload.get("status"), int) and payload["status"] >= 400
        if schema is not None and isinstance(payload, dict) and not failed:
            payload = _fit_schema(payload, schema)
            try:
                jsonschema.validate(instance=payload, schema=schema)
            except jsonschema.ValidationError:
                payload = dict(privacy_gate.UNIFORM_GATE_ERROR)
        return _tool_call_result(name, payload, arguments, mask=False)
    if louis_books:
        payload = privacy_gate.louis_release(payload, client)
        return _tool_call_result(name, payload, arguments, mask=False)
    return _tool_call_result(
        name,
        payload,
        arguments,
        mask=not privacy_gate.static_tool_error(payload),
    )


def report_startup_failure(exc: BaseException) -> None:
    """Print a startup error. ``OSError`` must not include a filesystem path."""
    if isinstance(exc, OSError):
        print("nmr-v2-mcp failed: could not use a local directory", file=sys.stderr)
        return
    print(f"nmr-v2-mcp failed: {exc}", file=sys.stderr)


async def main() -> None:
    # The owner launcher sets this. A hardcoded "stdio" would make the check a no-op.
    declared = (os.environ.get(local_read.TRANSPORT_ENV) or "").strip()
    local_read.note_transport(declared or None)
    try:
        privacy_gate.require_handle_key()
    except privacy_gate.GateError:
        print(
            "nmr-v2-mcp refused to start. Set NMR_HANDLE_KEYS and "
            'PARSE_PRIVACY_ROOT to an absolute directory (mode 700), '
            'for example export PARSE_PRIVACY_ROOT="$HOME/.nmr/privacy".',
            file=sys.stderr,
        )
        raise SystemExit(2) from None
    privacy_gate.capture_deployment_schema()
    adopt_backend_schema()
    apply_health_instructions()
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


if __name__ == "__main__":
    import asyncio

    try:
        asyncio.run(main())
    except Exception as exc:
        report_startup_failure(exc)
        raise
