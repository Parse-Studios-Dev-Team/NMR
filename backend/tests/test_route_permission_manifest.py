"""Write-route permissions are classified by method, path, and handler.

The owner-write sweep still refuses non-owners on each write. This file is
the independent inventory: every POST, PUT, PATCH, and DELETE on the app
must appear here with a business operation and an authorization policy.
A new alias that reuses a known handler name still fails until it is listed.
Ledger creation is then exercised with valid bodies on each path.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from decimal import Decimal
from typing import Any, NamedTuple

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.auth.owner_write import (
    ENVELOPE_WRITE_ENDPOINTS,
    FLOOR_POLICY_WRITE_ENDPOINTS,
    IDENTITY_ENDPOINTS,
    OWNER_WRITE_REFUSAL,
    PASSWORD_ONLY_ENDPOINTS,
    READ_ENDPOINTS,
    WRITE_METHODS,
    endpoint_kind,
)
from app.domain.ledger_write_carveout import CARVED_ENDPOINTS
from app.main import app
from test_ledger_write_carveout_nmr576 import (
    BATCH_POST,
    PLAID_BOOKING,
    PLANNED_POST,
    _agent,
    _carve,
    _editor_on,
    _ledger,
    _user,
    _user_headers,
)
from test_owner_only_writes import _automation_headers, _is_dml, _sql_during

POLICY_IDENTITY = "identity"
POLICY_READ = "read"
POLICY_PASSWORD_ONLY = "password-only"
POLICY_OWNER_WRITE = "owner-write"
POLICY_CARVED_LEDGER = "owner-or-carved-editor-agent"
POLICY_LINKED_ENVELOPE = "owner-or-linked-editor-agent"
POLICY_FLOOR = "owner-or-floor-carveout"

KNOWN_POLICIES = frozenset(
    {
        POLICY_IDENTITY,
        POLICY_READ,
        POLICY_PASSWORD_ONLY,
        POLICY_OWNER_WRITE,
        POLICY_CARVED_LEDGER,
        POLICY_LINKED_ENVELOPE,
        POLICY_FLOOR,
    }
)

LEDGER_CREATE_OPERATIONS = frozenset(
    {
        "create_ledger_entry",
        "create_ledger_batch",
        "create_ledger_from_bank_feed",
    }
)


class RoutePermission(NamedTuple):
    operation: str
    policy: str


# Independent of endpoint_kind() and EXPECTED_WRITE_ENDPOINTS. A route is
# classified only when this map names its method, path, and handler.
WRITE_ROUTE_MANIFEST: dict[tuple[str, str, str], RoutePermission] = {
    ("POST", "/api/auth/login", "login"): RoutePermission("sign_in", POLICY_IDENTITY),
    ("POST", "/api/auth/register", "register"): RoutePermission("register_user", POLICY_IDENTITY),
    ("POST", "/api/agent/auth", "agent_auth"): RoutePermission("agent_sign_in", POLICY_IDENTITY),
    ("POST", "/api/auth/logout", "logout"): RoutePermission("sign_out", POLICY_READ),
    ("POST", "/api/accountant/chat", "post_accountant_chat"): RoutePermission(
        "accountant_chat", POLICY_READ
    ),
    ("POST", "/api/accountant/chat/stream", "post_accountant_chat_stream"): RoutePermission(
        "accountant_chat_stream", POLICY_READ
    ),
    ("POST", "/api/category-rules/explain", "post_category_rule_explain"): RoutePermission(
        "explain_category_rule", POLICY_READ
    ),
    ("POST", "/api/export", "post_export"): RoutePermission("export_json", POLICY_READ),
    ("POST", "/api/export/pdf", "post_export_pdf"): RoutePermission("export_pdf", POLICY_READ),
    ("POST", "/api/export/month-package", "post_month_package"): RoutePermission(
        "export_month_package", POLICY_READ
    ),
    ("POST", "/api/projection/what-if", "post_what_if"): RoutePermission(
        "forecast_what_if", POLICY_READ
    ),
    ("POST", "/api/rag/categorize", "post_categorize"): RoutePermission(
        "suggest_category", POLICY_READ
    ),
    ("POST", "/api/rag/suggest", "post_suggest"): RoutePermission("suggest_ledger_row", POLICY_READ),
    ("POST", "/api/rag/suggest-month", "post_suggest_month"): RoutePermission(
        "suggest_month", POLICY_READ
    ),
    ("POST", "/api/reconcile/retro/plan", "post_retro_plan"): RoutePermission(
        "plan_retro_reconcile", POLICY_READ
    ),
    ("POST", "/api/ledger/clear-posted", "post_clear_posted"): RoutePermission(
        "clear_posted_ledger_rows", POLICY_PASSWORD_ONLY
    ),
    ("POST", "/api/statements/reconcile", "post_statement_reconcile"): RoutePermission(
        "reconcile_statement", POLICY_PASSWORD_ONLY
    ),
    ("POST", "/api/ledger", "post_ledger"): RoutePermission(
        "create_ledger_entry", POLICY_CARVED_LEDGER
    ),
    ("POST", "/api/ledger/batch", "post_ledger_batch"): RoutePermission(
        "create_ledger_batch", POLICY_CARVED_LEDGER
    ),
    ("POST", "/api/accounts/bank-feed", "post_bank_feed"): RoutePermission(
        "create_ledger_from_bank_feed", POLICY_CARVED_LEDGER
    ),
    ("PATCH", "/api/ledger/{entry_id}", "patch_ledger"): RoutePermission(
        "update_ledger_entry", POLICY_CARVED_LEDGER
    ),
    ("DELETE", "/api/ledger/{entry_id}", "delete_ledger"): RoutePermission(
        "delete_ledger_entry", POLICY_CARVED_LEDGER
    ),
    ("POST", "/api/ledger/import-batch/remove", "post_remove_import_batch"): RoutePermission(
        "remove_import_batch", POLICY_CARVED_LEDGER
    ),
    ("POST", "/api/scheduled", "post_scheduled"): RoutePermission(
        "create_scheduled_template", POLICY_CARVED_LEDGER
    ),
    ("PATCH", "/api/scheduled/{scheduled_id}", "patch_scheduled"): RoutePermission(
        "update_scheduled_template", POLICY_CARVED_LEDGER
    ),
    ("POST", "/api/scheduled/occurrences/match", "post_match_occurrence"): RoutePermission(
        "match_scheduled_occurrence", POLICY_CARVED_LEDGER
    ),
    ("POST", "/api/scheduled/occurrences/skip", "post_skip_occurrence"): RoutePermission(
        "skip_scheduled_occurrence", POLICY_CARVED_LEDGER
    ),
    ("POST", "/api/scheduled/occurrences/unmatch", "post_unmatch_occurrence"): RoutePermission(
        "unmatch_scheduled_occurrence", POLICY_CARVED_LEDGER
    ),
    ("POST", "/api/scheduled/occurrences/unskip", "post_unskip_occurrence"): RoutePermission(
        "unskip_scheduled_occurrence", POLICY_CARVED_LEDGER
    ),
    ("PUT", "/api/envelopes", "put_envelopes"): RoutePermission(
        "assign_envelopes", POLICY_LINKED_ENVELOPE
    ),
    ("DELETE", "/api/envelopes", "delete_envelopes"): RoutePermission(
        "remove_envelope_for_month", POLICY_OWNER_WRITE
    ),
    ("POST", "/api/budget-guard/rebalance", "post_rebalance"): RoutePermission(
        "rebalance_envelopes", POLICY_LINKED_ENVELOPE
    ),
    ("POST", "/api/budget-guard/apply", "post_apply"): RoutePermission(
        "apply_envelope_proposal", POLICY_LINKED_ENVELOPE
    ),
    ("PUT", "/api/floor/policy", "put_policy"): RoutePermission(
        "update_floor_policy", POLICY_FLOOR
    ),
    ("POST", "/api/access-grants/{grant_id}/approve", "approve_access_grant"): RoutePermission(
        "approve_access_grant", POLICY_OWNER_WRITE
    ),
    ("POST", "/api/access-grants/{grant_id}/deny", "deny_access_grant"): RoutePermission(
        "deny_access_grant", POLICY_OWNER_WRITE
    ),
    ("POST", "/api/accountant/proposals/{proposal_id}/cancel", "post_accountant_cancel"): RoutePermission(
        "cancel_accountant_proposal", POLICY_OWNER_WRITE
    ),
    ("POST", "/api/accountant/proposals/{proposal_id}/confirm", "post_accountant_confirm"): RoutePermission(
        "confirm_accountant_proposal", POLICY_OWNER_WRITE
    ),
    ("POST", "/api/accounts", "create_account"): RoutePermission("create_account", POLICY_OWNER_WRITE),
    ("POST", "/api/accounts/client", "post_client_account"): RoutePermission(
        "create_client_account", POLICY_OWNER_WRITE
    ),
    ("PATCH", "/api/accounts/{account_id}", "patch_account"): RoutePermission(
        "update_account", POLICY_OWNER_WRITE
    ),
    ("PUT", "/api/accounts/{account_id}/accountant-contact", "put_accountant_contact"): RoutePermission(
        "update_accountant_contact", POLICY_OWNER_WRITE
    ),
    ("POST", "/api/accounts/{account_id}/archive", "archive_account"): RoutePermission(
        "archive_account", POLICY_OWNER_WRITE
    ),
    ("POST", "/api/admin/accounts/{account_id}/offboard/delete", "offboard_delete"): RoutePermission(
        "offboard_delete_account", POLICY_OWNER_WRITE
    ),
    ("POST", "/api/admin/accounts/{account_id}/offboard/revoke", "offboard_revoke"): RoutePermission(
        "offboard_revoke_account", POLICY_OWNER_WRITE
    ),
    ("POST", "/api/admin/users", "create_user"): RoutePermission("create_user", POLICY_OWNER_WRITE),
    ("PATCH", "/api/admin/users/{user_id}", "patch_user"): RoutePermission(
        "update_user", POLICY_OWNER_WRITE
    ),
    ("DELETE", "/api/admin/users/{user_id}/agent-credential", "revoke_user_agent_credential"): RoutePermission(
        "revoke_agent_credential", POLICY_OWNER_WRITE
    ),
    ("POST", "/api/admin/users/{user_id}/agent-credential", "issue_user_agent_credential"): RoutePermission(
        "issue_agent_credential", POLICY_OWNER_WRITE
    ),
    ("POST", "/api/admin/users/{user_id}/password-reset", "request_password_reset"): RoutePermission(
        "request_password_reset", POLICY_OWNER_WRITE
    ),
    ("POST", "/api/budget-months/close", "post_close_month"): RoutePermission(
        "close_budget_month", POLICY_OWNER_WRITE
    ),
    ("POST", "/api/budget-months/open", "post_open_month"): RoutePermission(
        "open_budget_month", POLICY_OWNER_WRITE
    ),
    ("POST", "/api/categories/merge", "post_category_merge"): RoutePermission(
        "merge_categories", POLICY_OWNER_WRITE
    ),
    ("POST", "/api/category-rules", "post_category_rule"): RoutePermission(
        "create_category_rule", POLICY_OWNER_WRITE
    ),
    ("POST", "/api/category-rules/apply", "post_apply_category_rules"): RoutePermission(
        "apply_category_rules", POLICY_OWNER_WRITE
    ),
    ("DELETE", "/api/category-rules/{rule_id}", "delete_category_rule"): RoutePermission(
        "delete_category_rule", POLICY_OWNER_WRITE
    ),
    ("PATCH", "/api/category-rules/{rule_id}", "patch_category_rule"): RoutePermission(
        "update_category_rule", POLICY_OWNER_WRITE
    ),
    ("POST", "/api/debts", "post_debt"): RoutePermission("create_debt", POLICY_OWNER_WRITE),
    ("PATCH", "/api/debts/{debt_id}", "patch_debt"): RoutePermission("update_debt", POLICY_OWNER_WRITE),
    ("POST", "/api/debts/{debt_id}/payments", "post_debt_payment"): RoutePermission(
        "record_debt_payment", POLICY_OWNER_WRITE
    ),
    ("POST", "/api/export/month-package/send", "post_send_month_package"): RoutePermission(
        "queue_month_package", POLICY_OWNER_WRITE
    ),
    ("POST", "/api/floor/transfers", "post_transfer"): RoutePermission(
        "create_floor_transfer", POLICY_OWNER_WRITE
    ),
    ("PATCH", "/api/floor/transfers/{transfer_id}", "patch_transfer"): RoutePermission(
        "update_floor_transfer", POLICY_OWNER_WRITE
    ),
    ("POST", "/api/ledger/categorize", "post_categorize_rows"): RoutePermission(
        "categorize_ledger_rows", POLICY_OWNER_WRITE
    ),
    ("POST", "/api/ledger/dismiss-pair", "post_dismiss_pair"): RoutePermission(
        "dismiss_ledger_pair", POLICY_OWNER_WRITE
    ),
    ("POST", "/api/ledger/{entry_id}/undo-correction", "post_undo_correction"): RoutePermission(
        "undo_ledger_correction", POLICY_OWNER_WRITE
    ),
    ("POST", "/api/projection/apply", "post_apply_projection"): RoutePermission(
        "apply_projection", POLICY_OWNER_WRITE
    ),
    ("POST", "/api/rag/confirm", "post_confirm"): RoutePermission(
        "confirm_category_suggestion", POLICY_OWNER_WRITE
    ),
    ("POST", "/api/rag/reindex", "post_reindex"): RoutePermission("reindex_ledger", POLICY_OWNER_WRITE),
    ("DELETE", "/api/scheduled/{scheduled_id}", "delete_scheduled_template"): RoutePermission(
        "delete_scheduled_template", POLICY_OWNER_WRITE
    ),
    ("DELETE", "/api/scheduled/{scheduled_id}/future", "delete_scheduled_future"): RoutePermission(
        "delete_scheduled_future", POLICY_OWNER_WRITE
    ),
    ("POST", "/api/statements", "post_statement"): RoutePermission(
        "record_statement", POLICY_OWNER_WRITE
    ),
    ("POST", "/api/statements/preview", "post_statement_preview"): RoutePermission(
        "preview_statement", POLICY_OWNER_WRITE
    ),
}


def _registered_write_routes() -> list[tuple[str, str, str]]:
    found: list[tuple[str, str, str]] = []
    for route in app.routes:
        if not isinstance(route, APIRoute):
            methods = getattr(route, "methods", None) or []
            write_methods = sorted(method for method in methods if method in WRITE_METHODS)
            if write_methods:
                path = getattr(route, "path", type(route).__name__)
                raise AssertionError(
                    f"non-APIRoute write {write_methods} {path} is unclassified"
                )
            continue
        handler = route.endpoint.__name__
        for method in sorted(route.methods or []):
            if method not in WRITE_METHODS:
                continue
            found.append((method, route.path, handler))
    return found


def _stated_policy(handler: str) -> str:
    kind = endpoint_kind(handler)
    if kind != "write":
        return kind
    if handler in CARVED_ENDPOINTS:
        return POLICY_CARVED_LEDGER
    if handler in ENVELOPE_WRITE_ENDPOINTS:
        return POLICY_LINKED_ENVELOPE
    if handler in FLOOR_POLICY_WRITE_ENDPOINTS:
        return POLICY_FLOOR
    return POLICY_OWNER_WRITE


def test_every_write_method_route_is_in_the_permission_manifest() -> None:
    """An alias or a new write path fails until the manifest names it."""
    registered = _registered_write_routes()
    counts = Counter(registered)
    duplicates = sorted(route for route, count in counts.items() if count > 1)
    assert duplicates == [], f"duplicate write routes: {duplicates}"
    registered_set = set(registered)
    manifest_set = set(WRITE_ROUTE_MANIFEST)
    missing = sorted(registered_set - manifest_set)
    extra = sorted(manifest_set - registered_set)
    assert missing == [], f"unclassified write routes: {missing}"
    assert extra == [], f"manifest routes that are not registered: {extra}"
    for key, spec in WRITE_ROUTE_MANIFEST.items():
        assert spec.operation, f"{key} has no business operation"
        assert spec.policy in KNOWN_POLICIES, f"{key} has unknown policy {spec.policy}"


def test_manifest_policy_matches_the_stated_write_gate() -> None:
    """Identity, read, password-only, carve-outs, and owner writes stay labeled."""
    mismatches: list[str] = []
    for (method, path, handler), spec in sorted(WRITE_ROUTE_MANIFEST.items()):
        expected = _stated_policy(handler)
        if spec.policy != expected:
            mismatches.append(
                f"{method} {path} ({handler}) manifest {spec.policy} gate {expected}"
            )
    assert mismatches == []
    identity = {handler for (_m, _p, handler), spec in WRITE_ROUTE_MANIFEST.items() if spec.policy == POLICY_IDENTITY}
    reads = {handler for (_m, _p, handler), spec in WRITE_ROUTE_MANIFEST.items() if spec.policy == POLICY_READ}
    password_only = {
        handler
        for (_m, _p, handler), spec in WRITE_ROUTE_MANIFEST.items()
        if spec.policy == POLICY_PASSWORD_ONLY
    }
    assert identity == IDENTITY_ENDPOINTS
    assert reads == READ_ENDPOINTS
    assert password_only == PASSWORD_ONLY_ENDPOINTS


def test_ledger_creation_paths_share_one_authorization_policy() -> None:
    """Single, batch, and bank-feed creates are one business family."""
    creates = {
        key: spec
        for key, spec in WRITE_ROUTE_MANIFEST.items()
        if spec.operation in LEDGER_CREATE_OPERATIONS
    }
    assert {spec.operation for spec in creates.values()} == LEDGER_CREATE_OPERATIONS
    assert {key[2] for key in creates} == {"post_ledger", "post_ledger_batch", "post_bank_feed"}
    assert {spec.policy for spec in creates.values()} == {POLICY_CARVED_LEDGER}


class LedgerCreateCase(NamedTuple):
    route: tuple[str, str, str]
    body: Callable[[int, str], dict[str, Any]]
    payee: Callable[[str], str]
    amount: Decimal
    status: str
    client_id: Callable[[str], str] | None


def _single_body(account_id: int, suffix: str) -> dict[str, Any]:
    return {"account_id": account_id, **PLANNED_POST, "payee": f"Pending card {suffix}"}


def _batch_body(account_id: int, suffix: str) -> dict[str, Any]:
    entry = {**BATCH_POST["entries"][0], "client_id": f"fake-batch-{suffix}", "payee": f"FAKE MARKET {suffix}"}
    return {
        "account_id": account_id,
        **BATCH_POST,
        "import_key": f"fake-plaid-batch-{suffix}",
        "entries": [entry],
    }


def _bank_feed_body(account_id: int, suffix: str) -> dict[str, Any]:
    content = (
        PLAID_BOOKING["content"]
        .replace("fake-out-1", f"fake-out-{suffix}")
        .replace("FAKE CAFE", f"FAKE CAFE {suffix}")
        .replace("Fake Cafe", f"Fake Cafe {suffix}")
    )
    return {
        "account_id": account_id,
        **PLAID_BOOKING,
        "import_key": f"fake-plaid-booking-{suffix}",
        "content": content,
    }


LEDGER_CREATE_CASES = (
    LedgerCreateCase(
        route=("POST", "/api/ledger", "post_ledger"),
        body=_single_body,
        payee=lambda suffix: f"Pending card {suffix}",
        amount=Decimal("-42.18"),
        status="planned",
        client_id=None,
    ),
    LedgerCreateCase(
        route=("POST", "/api/ledger/batch", "post_ledger_batch"),
        body=_batch_body,
        payee=lambda suffix: f"FAKE MARKET {suffix}",
        amount=Decimal("-8.40"),
        status="planned",
        client_id=lambda suffix: f"fake-batch-{suffix}",
    ),
    LedgerCreateCase(
        route=("POST", "/api/accounts/bank-feed", "post_bank_feed"),
        body=_bank_feed_body,
        payee=lambda suffix: f"Fake Cafe {suffix}",
        amount=Decimal("-12.50"),
        status="planned",
        client_id=lambda suffix: f"fake-out-{suffix}",
    ),
)


def _assert_authorization_status(response, expected: int) -> None:
    """A 422 is a validation miss, not an authorization result."""
    assert response.status_code != 422, response.text
    assert response.status_code == expected, response.text


def _created_row(db: Engine, account_id: int, payee: str) -> tuple:
    with db.connect() as conn:
        row = conn.execute(
            text(
                """
                SELECT account_id, payee, amount, status, client_id
                FROM ledger_entries
                WHERE account_id = :account_id AND payee = :payee
                """
            ),
            {"account_id": account_id, "payee": payee},
        ).one()
    return (int(row.account_id), row.payee, Decimal(row.amount), row.status, row.client_id)


def _assert_fixture_row(db: Engine, account_id: int, case: LedgerCreateCase, suffix: str) -> None:
    expected_payee = case.payee(suffix)
    account, payee, amount, status, client_id = _created_row(db, account_id, expected_payee)
    assert account == account_id
    assert payee == expected_payee
    assert amount == case.amount
    assert status == case.status
    if case.client_id is not None:
        assert client_id == case.client_id(suffix)


def _post_create(
    client: TestClient,
    headers: dict[str, str],
    case: LedgerCreateCase,
    account_id: int,
    suffix: str,
):
    method, path, _handler = case.route
    return client.request(method, path, headers=headers, json=case.body(account_id, suffix))


@pytest.mark.parametrize("case", LEDGER_CREATE_CASES, ids=lambda case: case.route[2])
def test_authorized_ledger_create_writes_the_fixture_row(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch, case: LedgerCreateCase
) -> None:
    personal, _business, owner, agent, identity = _editor_on(client, db)
    owner_agent, _cid, _owner_id = _agent(client, "house")
    _carve(monkeypatch, identity, personal)
    callers = {
        "owner": owner,
        "owner-agent": owner_agent,
        "carved-editor-agent": agent,
    }
    for label, headers in callers.items():
        before = _ledger(db)
        response = _post_create(client, headers, case, personal, label)
        _assert_authorization_status(response, 200)
        after = _ledger(db)
        assert len(after) == len(before) + 1, f"{label} {case.route} did not insert one row"
        _assert_fixture_row(db, personal, case, label)


@pytest.mark.parametrize("case", LEDGER_CREATE_CASES, ids=lambda case: case.route[2])
def test_denied_ledger_create_writes_nothing(
    client: TestClient, db: Engine, case: LedgerCreateCase
) -> None:
    personal, _business, _owner, editor_agent, _identity = _editor_on(client, db)
    editor = _user_headers(client, "books")
    viewer = _user(client, "guest", "viewer", [personal])
    callers = {
        "editor-password": editor,
        "viewer": viewer,
        "uncarved-editor-agent": editor_agent,
        "automation": _automation_headers(client),
    }
    for label, headers in callers.items():
        before = _ledger(db)
        with _sql_during(db) as statements:
            response = _post_create(client, headers, case, personal, label)
        _assert_authorization_status(response, 403)
        assert response.json() == OWNER_WRITE_REFUSAL, f"{label} {case.route} {response.text}"
        assert not any(_is_dml(statement) for statement in statements), f"{label} wrote SQL"
        assert _ledger(db) == before


@pytest.mark.parametrize("case", LEDGER_CREATE_CASES, ids=lambda case: case.route[2])
def test_out_of_scope_ledger_create_writes_nothing(
    client: TestClient, db: Engine, monkeypatch: pytest.MonkeyPatch, case: LedgerCreateCase
) -> None:
    personal, business, owner, agent, identity = _editor_on(client, db)
    _carve(monkeypatch, identity, personal)
    before = _ledger(db)
    with _sql_during(db) as statements:
        unlisted = _post_create(client, agent, case, business, "unlisted")
    _assert_authorization_status(unlisted, 403)
    assert unlisted.json() == OWNER_WRITE_REFUSAL
    assert not any(_is_dml(statement) for statement in statements)
    assert _ledger(db) == before

    with db.begin() as conn:
        foreign = conn.execute(
            text(
                """
                INSERT INTO accounts (name, type, active)
                VALUES ('Neighbor Checking', 'checking', true)
                RETURNING id
                """
            )
        ).scalar_one()
    before = _ledger(db)
    with _sql_during(db) as statements:
        foreign_write = _post_create(client, owner, case, int(foreign), "foreign")
    _assert_authorization_status(foreign_write, 403)
    assert not any(_is_dml(statement) for statement in statements)
    assert _ledger(db) == before
