"""Personal NMR sends exact cents. A customer deployment keeps dollar bands.

CEO decision, call 2026-12-01 5:26 PM ET: exact cents are for the owner's personal
NMR only. Whether customers get exact cents later is still open, so the default
path stays the dollar bands already shipped. Counts stay ranges, scores stay
low/med/high, and payees, account numbers, and memos stay masked in both modes.
"""

from __future__ import annotations

import importlib
import json

import pytest


class _Blocked(Exception):
    def __init__(self, kinds: list[str]) -> None:
        self.kinds = kinds


class _IdentityEgress:
    EgressBlocked = _Blocked

    @staticmethod
    def mask_outbound(scope, payload, runs_root=None, rows=None, purpose="", keep=None, cells=None):
        del scope, runs_root, rows, purpose, keep, cells
        return payload


class _Editor:
    token = "suite-token"
    credential_id = "suite-token"

    def me(self) -> dict:
        return {"id": "suite", "username": "suite", "role": "editor"}


class _NoIdentity:
    token = "suite-token"
    credential_id = "suite-token"

    def me(self) -> dict:
        raise RuntimeError("lookup failed")


def _gate(monkeypatch: pytest.MonkeyPatch, tmp_path, *, personal: bool):
    monkeypatch.delenv("NMR_PRIVACY_GATE", raising=False)
    monkeypatch.delenv("NMR_SESSION_AUDIENCE", raising=False)
    monkeypatch.setenv("PARSE_PRIVACY_ROOT", str(tmp_path / "privacy"))
    monkeypatch.delenv("PARSE_VAULT_KEY_FILE", raising=False)
    if personal:
        monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
        monkeypatch.setenv("ENVIRONMENT", "test")
        monkeypatch.delenv("NMR_CUSTOMER_TENANT", raising=False)
    else:
        monkeypatch.delenv("NMR_DEPLOYMENT", raising=False)
    import personal_mode
    import privacy_gate

    personal_mode.reset_health_cache()
    privacy_gate._labels.clear()
    privacy_gate._memories.clear()
    monkeypatch.setattr(privacy_gate, "egress", lambda: _IdentityEgress)
    privacy_gate.bind_client(_Editor())
    return privacy_gate


def _payload() -> dict:
    return {
        "row": {
            "payee": "Harbor Lane Bakery",
            "account_name": "Maple Ridge Checking",
            "account_number": "123456789012",
            "amount": "-84.27",
            "memo": "cake 12.50",
            "confidence": 0.914,
            "match_score": 0.42,
        },
        "other": {"payee": "Northwind Electric", "amount": "1906.28"},
        "projected": "-2484.19",
        "available": "10000.00",
        "books": 2600,
        "total": 6,
        "created": 7,
    }


def _assert_shared(masked: dict, blob: str) -> None:
    assert masked["total"] == "0-10"
    assert masked["created"] == "0-10"
    assert masked["row"]["confidence"] == "high"
    assert masked["row"]["match_score"] == "med"
    assert "0.914" not in blob
    assert "0.42" not in blob
    assert "Harbor Lane Bakery" not in blob
    assert "Northwind Electric" not in blob
    assert "Maple Ridge" not in blob
    assert "123456789012" not in blob
    assert "cake" not in blob
    assert masked["row"]["payee"].startswith(("Vendor", "Acct", "Person"))
    assert masked["row"]["account_name"].startswith(("Vendor", "Acct", "Person"))
    assert masked["row"]["memo"] == "masked"


def test_customer_deployment_keeps_dollar_bands(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    gate = _gate(monkeypatch, tmp_path, personal=False)
    masked = gate.mask_result(_payload(), "mcp:read_balances")
    blob = json.dumps(masked)
    assert masked["row"]["amount"] == "-50-100"
    assert masked["other"]["amount"] == "1000-5000"
    assert masked["projected"] == "-1000-5000"
    assert masked["available"] == "10000-50000"
    assert masked["books"] == "1000-5000"
    assert "-84.27" not in blob
    assert "1906.28" not in blob
    assert "2484.19" not in blob
    assert "10000.00" not in blob
    _assert_shared(masked, blob)


def test_personal_deployment_sends_exact_cents(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    gate = _gate(monkeypatch, tmp_path, personal=True)
    masked = gate.mask_result(_payload(), "mcp:read_balances")
    blob = json.dumps(masked)
    assert masked["row"]["amount"] == "-84.27"
    assert masked["other"]["amount"] == "1906.28"
    assert masked["projected"] == "-2484.19"
    assert masked["available"] == "10000.00"
    assert masked["books"] == "2600.00"
    assert "-50-100" not in blob
    assert "10000-50000" not in blob
    # A numeric account number is an identifier, not an amount.
    assert masked["row"]["account_number"].startswith(("Vendor", "Acct", "Person"))
    assert "123456789012.00" not in blob
    _assert_shared(masked, blob)


@pytest.mark.parametrize("deployment", ["", "customer", "personal-nmr", "household"])
def test_only_the_personal_value_turns_cents_on(
    monkeypatch: pytest.MonkeyPatch, tmp_path, deployment: str
) -> None:
    gate = _gate(monkeypatch, tmp_path, personal=False)
    if deployment:
        monkeypatch.setenv("NMR_DEPLOYMENT", deployment)
    masked = gate.mask_result({"amount": "-84.27"}, "mcp:read_balances")
    assert masked["amount"] == "-50-100"


@pytest.mark.parametrize("value", [" Personal", "PERSONAL", "personal ", "", "customer"])
def test_deployment_value_is_customer_unless_it_is_exactly_personal(
    monkeypatch: pytest.MonkeyPatch, tmp_path, value: str
) -> None:
    """Same values as PR #308. Spaces and any other case stay customer."""
    monkeypatch.delenv("NMR_PRIVACY_GATE", raising=False)
    monkeypatch.delenv("NMR_SESSION_AUDIENCE", raising=False)
    monkeypatch.setenv("PARSE_PRIVACY_ROOT", str(tmp_path / "privacy"))
    monkeypatch.setenv("NMR_DEPLOYMENT", value)
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.delenv("NMR_CUSTOMER_TENANT", raising=False)
    import privacy_gate

    privacy_gate._labels.clear()
    privacy_gate._memories.clear()
    monkeypatch.setattr(privacy_gate, "egress", lambda: _IdentityEgress)
    privacy_gate.bind_client(_Editor())
    assert privacy_gate._personal_deployment() is False
    masked = privacy_gate.mask_result({"amount": "-84.27"}, "mcp:read_balances")
    assert masked["amount"] == "-50-100"


def test_personal_value_must_match_exactly(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    monkeypatch.delenv("NMR_PRIVACY_GATE", raising=False)
    monkeypatch.delenv("NMR_SESSION_AUDIENCE", raising=False)
    monkeypatch.setenv("PARSE_PRIVACY_ROOT", str(tmp_path / "privacy"))
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.delenv("NMR_CUSTOMER_TENANT", raising=False)
    monkeypatch.setenv("NMR_DEPLOYMENT", " Personal ")
    import privacy_gate

    privacy_gate._labels.clear()
    privacy_gate._memories.clear()
    monkeypatch.setattr(privacy_gate, "egress", lambda: _IdentityEgress)
    privacy_gate.bind_client(_Editor())
    import personal_mode

    personal_mode.reset_health_cache()
    folded = privacy_gate.mask_result({"amount": "-84.27"}, "mcp:read_balances")
    assert folded["amount"] == "-50-100"
    assert "-84.27" not in json.dumps(folded)
    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    monkeypatch.setenv("ENVIRONMENT", "staging")
    personal_mode.reset_health_cache()
    staged = privacy_gate.mask_result({"amount": "-84.27"}, "mcp:read_balances")
    assert staged["amount"] == "-50-100"
    monkeypatch.setenv("ENVIRONMENT", "test")
    personal_mode.reset_health_cache()
    exact = privacy_gate.mask_result({"amount": "-84.27"}, "mcp:read_balances")
    assert exact["amount"] == "-84.27"


@pytest.mark.parametrize(
    "environment",
    ["Production", "PRODUCTION", " production", "production\n", "prod", "live", "staging"],
)
def test_personal_mode_stays_off_for_non_lab_environments(
    monkeypatch: pytest.MonkeyPatch, tmp_path, environment: str
) -> None:
    """Anything other than empty, test, development, or local-lab stays customer."""
    monkeypatch.delenv("NMR_PRIVACY_GATE", raising=False)
    monkeypatch.delenv("NMR_SESSION_AUDIENCE", raising=False)
    monkeypatch.setenv("PARSE_PRIVACY_ROOT", str(tmp_path / "privacy"))
    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    monkeypatch.setenv("ENVIRONMENT", environment)
    monkeypatch.delenv("NMR_CUSTOMER_TENANT", raising=False)
    import privacy_gate

    privacy_gate._labels.clear()
    privacy_gate._memories.clear()
    monkeypatch.setattr(privacy_gate, "egress", lambda: _IdentityEgress)
    privacy_gate.bind_client(_Editor())
    assert privacy_gate._personal_deployment() is False
    masked = privacy_gate.mask_result({"amount": "-84.27"}, "mcp:read_balances")
    assert masked["amount"] == "-50-100"


def test_customer_tenant_keeps_personal_mode_off(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    monkeypatch.delenv("NMR_PRIVACY_GATE", raising=False)
    monkeypatch.delenv("NMR_SESSION_AUDIENCE", raising=False)
    monkeypatch.setenv("PARSE_PRIVACY_ROOT", str(tmp_path / "privacy"))
    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("NMR_CUSTOMER_TENANT", "household")
    import privacy_gate

    privacy_gate._labels.clear()
    privacy_gate._memories.clear()
    monkeypatch.setattr(privacy_gate, "egress", lambda: _IdentityEgress)
    privacy_gate.bind_client(_Editor())
    assert privacy_gate._personal_deployment() is False
    masked = privacy_gate.mask_result({"amount": "-84.27"}, "mcp:read_balances")
    assert masked["amount"] == "-50-100"


@pytest.mark.parametrize("environment", ["", "test", "development", "local-lab"])
def test_personal_mode_allows_lab_environments(
    monkeypatch: pytest.MonkeyPatch, tmp_path, environment: str
) -> None:
    monkeypatch.delenv("NMR_PRIVACY_GATE", raising=False)
    monkeypatch.delenv("NMR_SESSION_AUDIENCE", raising=False)
    monkeypatch.setenv("PARSE_PRIVACY_ROOT", str(tmp_path / "privacy"))
    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    if environment:
        monkeypatch.setenv("ENVIRONMENT", environment)
    else:
        monkeypatch.delenv("ENVIRONMENT", raising=False)
    monkeypatch.delenv("NMR_CUSTOMER_TENANT", raising=False)
    import privacy_gate

    privacy_gate._labels.clear()
    privacy_gate._memories.clear()
    monkeypatch.setattr(privacy_gate, "egress", lambda: _IdentityEgress)
    privacy_gate.bind_client(_Editor())
    assert privacy_gate._personal_deployment() is True
    masked = privacy_gate.mask_result({"amount": "-84.27"}, "mcp:read_balances")
    assert masked["amount"] == "-84.27"


def test_unresolved_caller_still_egresses_exact_cents_on_personal(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """Fail closed on identifiers, not on amounts."""
    gate = _gate(monkeypatch, tmp_path, personal=True)
    gate.bind_client(_NoIdentity())
    masked = gate.mask_result(
        {"payee": "Harbor Lane Bakery", "amount": "-84.27", "total": 3},
        "mcp:read_balances",
    )
    blob = json.dumps(masked)
    assert masked["amount"] == "-84.27"
    assert masked["total"] == "0-10"
    assert "Harbor" not in blob
    assert masked["payee"] == "masked"


def test_unresolved_caller_on_a_customer_deployment_still_buckets(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    gate = _gate(monkeypatch, tmp_path, personal=False)
    gate.bind_client(_NoIdentity())
    masked = gate.mask_result(
        {"payee": "Harbor Lane Bakery", "amount": "-84.27", "total": 3},
        "mcp:read_balances",
    )
    blob = json.dumps(masked)
    assert masked["amount"] == "-50-100"
    assert masked["total"] == "0-10"
    assert "-84.27" not in blob
    assert "Harbor" not in blob


def test_personal_schema_accepts_cents_and_customer_schema_keeps_bands(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import output_schemas

    monkeypatch.delenv("NMR_DEPLOYMENT", raising=False)
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.delenv("NMR_CUSTOMER_TENANT", raising=False)
    customer = importlib.reload(output_schemas)
    assert customer._MASKED_ENTRY["properties"]["amount"]["pattern"] == customer.SIGNED_BAND
    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.delenv("NMR_CUSTOMER_TENANT", raising=False)
    import personal_mode

    personal_mode.reset_health_cache()
    personal = importlib.reload(output_schemas)
    try:
        assert personal._MASKED_ENTRY["properties"]["amount"]["pattern"] == personal.CENTS
    finally:
        monkeypatch.delenv("NMR_DEPLOYMENT", raising=False)
        importlib.reload(output_schemas)


def test_tool_money_and_runway_follow_the_same_switch(monkeypatch: pytest.MonkeyPatch) -> None:
    import privacy_gate
    import runway_mask
    import tools

    monkeypatch.delenv("NMR_DEPLOYMENT", raising=False)
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.delenv("NMR_CUSTOMER_TENANT", raising=False)
    assert tools._money("-84.27") == "-50-100"
    assert tools._money("-50-100") == "-50-100"
    runway = runway_mask.mask_runway(
        {"amount": "-2484.19", "score": 0.91, "days_left": 4}, mask_names=True
    )
    assert runway["amount"] == "-1000-5000"
    assert runway["score"] == "high"
    assert runway["days_left"] == "0-10"

    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.delenv("NMR_CUSTOMER_TENANT", raising=False)
    import personal_mode

    personal_mode.reset_health_cache()
    assert tools._money("-84.27") == "-84.27"
    assert tools._money("-50-100") == "unknown"
    assert tools._present_clear_item({"amount": "1906.28"})["status"] == "1906.28"
    runway = runway_mask.mask_runway(
        {"amount": "-2484.19", "score": 0.91, "days_left": 4}, mask_names=True
    )
    assert runway["amount"] == "-2484.19"
    assert runway["score"] == "high"
    assert runway["days_left"] == "0-10"
    assert privacy_gate._placeholder_amount() == "0.00"


def test_personal_exact_cents_only_for_named_money_keys(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """SSN and card numbers under unlisted keys stay bands. Named money stays cents."""
    gate = _gate(monkeypatch, tmp_path, personal=True)
    masked = gate.mask_result(
        {
            "amount": "-84.27",
            "balance": "10.00",
            "cleared_income": "2000.00",
            "opening_ledger": "1500.25",
            "ssn": "123456789",
            "card_number": "4111111111111111",
            "unlisted_float": 84.27,
        },
        "mcp:read_balances",
    )
    blob = json.dumps(masked)
    assert masked["amount"] == "-84.27"
    assert masked["balance"] == "10.00"
    assert masked["cleared_income"] == "2000.00"
    assert masked["opening_ledger"] == "1500.25"
    assert masked["ssn"] == "100000+"
    assert masked["card_number"] == "100000+"
    assert masked["unlisted_float"] == "50-100"
    assert "123456789" not in blob
    assert "4111111111111111" not in blob
    assert "123456789.00" not in blob
    assert "4111111111111111.00" not in blob


@pytest.mark.parametrize("personal", [False, True])
def test_non_string_payee_and_merchant_are_masked(
    monkeypatch: pytest.MonkeyPatch, tmp_path, personal: bool
) -> None:
    gate = _gate(monkeypatch, tmp_path, personal=personal)
    masked = gate.mask_result(
        {
            "payee": {"legal_name": "Harbor Market"},
            "merchant": 4111111111111111,
        },
        "mcp:read_balances",
    )
    blob = json.dumps(masked)
    assert masked["payee"].startswith(("Vendor", "Acct", "Person"))
    assert masked["merchant"].startswith(("Vendor", "Acct", "Person"))
    assert "Harbor" not in blob
    assert "4111111111111111" not in blob


def test_customer_catalog_still_says_amounts_are_not_exact(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("NMR_DEPLOYMENT", raising=False)
    import privacy_gate
    import server

    blob = _served_catalog_text(server)
    assert "no exact cents" in blob
    assert "not exact cents" in privacy_gate.GATE_INSTRUCTIONS
    assert "not exact cents" in privacy_gate.gate_instructions()
    assert "not exact cents" in server._instructions()
    assert "not exact cents" in (server.server.instructions or "")


def test_personal_catalog_does_not_deny_exact_cents(monkeypatch: pytest.MonkeyPatch) -> None:
    """list_tools rebuilds the catalog. A personal process does not deny cents."""
    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.delenv("NMR_CUSTOMER_TENANT", raising=False)
    import privacy_gate
    import server

    instructions = privacy_gate.gate_instructions()
    served = server._instructions()
    catalog = _tool_catalog_text(server)
    assert "no exact cents" not in instructions
    assert "not exact cents" not in instructions
    assert "no exact cents" not in served
    assert "not exact cents" not in served
    assert "no exact cents" not in catalog
    assert "not exact cents" not in catalog


def test_env_flip_without_restart_fails_closed_on_every_tool(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """The schema is fixed at import. A later env change refuses every tool."""
    _gate(monkeypatch, tmp_path, personal=False)
    import server
    from catalog import REGISTERED_TOOLS

    assert len(REGISTERED_TOOLS) == 53
    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.delenv("NMR_CUSTOMER_TENANT", raising=False)
    secret = "123456789"
    for name in REGISTERED_TOOLS:
        with pytest.raises(server._ToolCallError) as caught:
            server._tool_call_result(name, {"ssn": secret, "amount": "-84.27"})
        assert secret not in str(caught.value)
        assert "-84.27" not in str(caught.value)
        assert json.loads(str(caught.value))["code"] == "PRIVACY_GATE"


def _tool_catalog_text(module) -> str:
    chunks = []
    for tool in module.tool_definitions():
        chunks.append(tool.description or "")
        schema = getattr(tool, "outputSchema", None)
        if schema is not None:
            chunks.append(json.dumps(schema))
    return "\n".join(chunks)


def _served_catalog_text(module) -> str:
    return "\n".join([module.server.instructions or "", _tool_catalog_text(module)])


def _schema_money_names(module) -> set[str]:
    """Property names whose schema is cents or a signed dollar band."""
    patterns = {module.CENTS, module.SIGNED_BAND}
    names: set[str] = set()

    def is_money(schema: object) -> bool:
        if not isinstance(schema, dict):
            return False
        if schema.get("pattern") in patterns:
            return True
        return any(
            isinstance(option, dict) and option.get("pattern") in patterns
            for option in schema.get("anyOf") or []
        )

    def walk(node: object) -> None:
        if isinstance(node, dict):
            properties = node.get("properties")
            if isinstance(properties, dict):
                for name, schema in properties.items():
                    if is_money(schema):
                        names.add(str(name))
                    walk(schema)
            for key, value in node.items():
                if key == "properties":
                    continue
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    for value in vars(module).values():
        if isinstance(value, dict):
            walk(value)
    return names


def test_declared_cents_fields_and_runway_money_keys_are_allowlisted() -> None:
    """A new cents field or runway money key cannot miss the exact-cent allowlist."""
    import output_schemas
    import privacy_gate
    import runway_mask

    declared = _schema_money_names(output_schemas) | set(runway_mask._MONEY_KEYS)
    missing = declared - privacy_gate._EXACT_MONEY_KEYS
    assert not missing, sorted(missing)
    assert declared


def test_personal_mode_keeps_producer_cents_exact(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """Month, envelope, safe-to-assign, and runway cents stay exact after the gate."""
    gate = _gate(monkeypatch, tmp_path, personal=True)
    payload = {
        "starting_balance": "2001.44",
        "cash_floor": "50.00",
        "periods": [{"low": "40.50"}],
        "weekly_average": "87.50",
        "total_gap": "9492.91",
        "peak_gap": "1200.00",
        "alerts": [{"next_rent": "1650.00", "low": "-2597.61"}],
        "impact": "15.00",
        "shortfall": "20.00",
        "need": "30.00",
        "funded": "40.00",
        "held_for_next_rent": "200.00",
        "floor": "50.00",
        "envelopes": "450.00",
        "previous_assigned": "100.00",
        "new_assigned": "125.50",
        "originally_budgeted": "300.00",
        "added_mid_month": "10.00",
        "rolled_in": "5.00",
        "spent_cleared": "12.34",
        "spent_planned": "8.00",
        "spent_processing": "1.00",
        "activity": [{"amount": "-18.65"}],
        "threshold": "600.00",
        "statement": "10.00",
        "ledger": "10.50",
        "month_income": "3000.00",
        "income_cleared": "2000.00",
        "income_planned": "1000.00",
        "month_expenses": "800.00",
        "expense_cleared": "500.00",
        "expense_planned": "300.00",
        "month_net": "2200.00",
        "cash_carried_in": "100.00",
        "income_received": "2000.00",
        "pay_still_expected": "1000.00",
        "set_aside": "400.00",
        "over_budget": "15.00",
        "released_unused": "0.00",
        "left_to_assign": "2685.00",
        "linked_transfer_inflow": "25.00",
        "planned_income_in_ready_to_assign": "1000.00",
        "total": 6,
    }
    masked = gate.mask_result(payload, "mcp:list_envelopes")
    assert masked["starting_balance"] == "2001.44"
    assert masked["cash_floor"] == "50.00"
    assert masked["periods"][0]["low"] == "40.50"
    assert masked["weekly_average"] == "87.50"
    assert masked["total_gap"] == "9492.91"
    assert masked["peak_gap"] == "1200.00"
    assert masked["alerts"][0]["next_rent"] == "1650.00"
    assert masked["alerts"][0]["low"] == "-2597.61"
    assert masked["alerts"][0]["next_rent"] != "1000-5000"
    for key in (
        "impact", "shortfall", "need", "funded", "held_for_next_rent", "floor",
        "envelopes", "previous_assigned", "new_assigned", "originally_budgeted",
        "added_mid_month", "rolled_in", "spent_cleared", "spent_planned",
        "spent_processing", "threshold", "statement", "ledger", "month_income",
        "income_cleared", "income_planned", "month_expenses", "expense_cleared",
        "expense_planned", "month_net", "cash_carried_in", "income_received",
        "pay_still_expected", "set_aside", "over_budget", "released_unused",
        "left_to_assign", "linked_transfer_inflow",
        "planned_income_in_ready_to_assign",
    ):
        assert masked[key] == payload[key], key
    assert masked["activity"][0]["amount"] == "-18.65"
    assert masked["total"] == "0-10"


def test_allowlisted_amount_must_look_like_money(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """A 16-digit amount is an identifier. Two-decimal household money stays exact."""
    gate = _gate(monkeypatch, tmp_path, personal=True)
    masked = gate.mask_result(
        {"amount": "4111111111111111.00", "balance": "-84.27", "paid": "84.274"},
        "mcp:read_balances",
    )
    blob = json.dumps(masked)
    assert masked["amount"] == "100000+"
    assert "4111111111111111" not in blob
    assert masked["balance"] == "-84.27"
    assert masked["paid"] == "50-100"
    customer = _gate(monkeypatch, tmp_path, personal=False)
    customer_masked = customer.mask_result(
        {"amount": "4111111111111111.00", "balance": "-84.27"},
        "mcp:read_balances",
    )
    assert customer_masked["amount"] == "100000+"
    assert customer_masked["balance"] == "-50-100"


def test_named_tool_descriptions_match_the_deployment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Personal catalog text matches exact cents. The customer catalog strings stay."""
    monkeypatch.delenv("NMR_DEPLOYMENT", raising=False)
    monkeypatch.delenv("NMR_CUSTOMER_TENANT", raising=False)
    import server
    from catalog import TOOL_CATALOG

    def served(name: str) -> str:
        return next(tool.description or "" for tool in server.tool_definitions() if tool.name == name)

    def source(name: str) -> str:
        return next(spec["description"] for spec in TOOL_CATALOG if spec["name"] == name)

    assert served("forward_runway") == source("forward_runway")
    assert "Dollar amounts in this tool are ranges for every caller." in served("forward_runway")
    assert "Returns dollar ranges and statuses." in served("morning_snapshot")
    assert "Exact cents and real names are returned only to an owner password session" in served(
        "morning_snapshot"
    )
    assert "amount ranges" in served("reconcile_statement")

    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    monkeypatch.setenv("ENVIRONMENT", "test")
    import personal_mode

    personal_mode.reset_health_cache()
    personal_forward = served("forward_runway")
    personal_morning = served("morning_snapshot")
    personal_reconcile = served("reconcile_statement")
    assert "ranges for every caller" not in personal_forward
    assert "exact cents" in personal_forward
    assert "Returns dollar ranges and statuses." not in personal_morning
    assert "Exact cents and real names are returned only" not in personal_morning
    assert "exact cents" in personal_morning
    assert "amount ranges" not in personal_reconcile
    assert "exact cents" in personal_reconcile
    assert "ranges for every caller" in source("forward_runway")
    assert "Returns dollar ranges and statuses." in source("morning_snapshot")
    assert "amount ranges" in source("reconcile_statement")


def test_call_tool_error_paths_fail_closed_after_env_flip(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """An env flip refuses error bodies. They cannot carry the failing amount."""
    import asyncio

    import httpx

    _gate(monkeypatch, tmp_path, personal=False)
    import privacy_gate
    import server

    monkeypatch.setenv("NMR_DEPLOYMENT", "personal")
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.delenv("NMR_CUSTOMER_TENANT", raising=False)
    monkeypatch.setattr(server, "_agent_client", lambda: object())
    original_call = server._call_tool

    def boom(name: str, arguments: dict) -> None:
        del name, arguments
        raise RuntimeError("available -84.27")

    monkeypatch.setattr(server, "_call_tool", boom)
    with pytest.raises(server._ToolCallError) as caught:
        asyncio.run(server.call_tool("get_auth_status", {}))
    assert json.loads(str(caught.value))["code"] == "PRIVACY_GATE"
    assert "-84.27" not in str(caught.value)

    request = httpx.Request("GET", "http://nmr.test/api/balances")
    response = httpx.Response(
        400,
        json={"status": 400, "code": "BAD", "detail": "available -84.27"},
        request=request,
    )

    def http_boom(name: str, arguments: dict) -> None:
        del name, arguments
        raise httpx.HTTPStatusError("available -84.27", request=request, response=response)

    monkeypatch.setattr(server, "_call_tool", http_boom)
    with pytest.raises(server._ToolCallError) as caught:
        asyncio.run(server.call_tool("read_balances", {}))
    assert json.loads(str(caught.value))["code"] == "PRIVACY_GATE"
    assert "-84.27" not in str(caught.value)

    def leak_unmask(arguments: dict) -> dict:
        del arguments
        raise privacy_gate.GateError(
            {"status": 400, "code": "LEAK", "detail": "available -84.27"}
        )

    monkeypatch.setattr(privacy_gate, "unmask_arguments", leak_unmask)
    monkeypatch.setattr(server, "_call_tool", original_call)
    with pytest.raises(server._ToolCallError) as caught:
        server._call_tool("get_auth_status", {})
    assert json.loads(str(caught.value))["code"] == "PRIVACY_GATE"
    assert "-84.27" not in str(caught.value)
