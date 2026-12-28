"""Privacy gate between the NMR MCP server and a staff or outside AI session.

Masked unless this process explicitly asks to be the owner
(``NMR_SESSION_AUDIENCE=owner``) and ``client.me()`` says that signed-in user
is an owner role. An unset or unknown audience is masked. Setting the
environment variable alone does not unmask a staff or automation login.

When the gate is on, every tool result (including error bodies) goes through
Parse's ``pipeline.privacy`` gate before the agent sees it. A vault ``Vendor-N``
token is then replaced with ``HMAC(server key, caller, credential, NFKC+casefold)``.
Account names, people, and emails stay pipeline tokens such as ``Acct-1``.
Memos and debt notes become one ``Text-N`` token each. Category names stay readable. Staff and outside agents then get dollar ranges (the same
edges as ``app.domain.egress_mask.amount_band``), scores as low/med/high, and
counts as ranges. ``NMR_DEPLOYMENT`` must be the exact string ``personal``
for the owner's personal NMR: masked dollar fields then leave as exact cents,
while counts, scores, and identifiers stay masked. Spaces, any other case,
unset, a non-lab ``ENVIRONMENT``, and ``NMR_CUSTOMER_TENANT`` keep the
dollar ranges. Personal mode allows only an empty environment or
``test``, ``development``, or ``local-lab`` after strip and lower.
Set it before the process starts; the advertised output schema is chosen at
import. The owner's session keeps exact cents, exact scores, and
exact counts. Each result writes one audit line (counts by kind, raw hits = 0,
never values). Tool arguments are un-tokenized before they reach the backend,
so the NMR app, its database and every human-facing report keep real values.

Environment (no values are ever printed):
  NMR_SESSION_AUDIENCE=owner   ask to unmask; honored only when me() is an owner role
                               unset, unknown, staff, or outside: masked
  PARSE_PIPELINE_ROOT          checkout of parse-langgraph-pipeline (development)
  PARSE_PRIVACY_ROOT           folder for the long-lived vault + audit log (made 700)
  NMR_PRIVACY_SCOPE            vault scope, default "louis"
  PARSE_VAULT_KEY or PARSE_VAULT_KEY_FILE (file mode 600)  vault key
  NMR_HANDLE_KEYS                 id:base64,id:base64  AES-256 keys for handles
  NMR_HANDLE_ACTIVE_KEY_ID        key id that seals new handles
  NMR_HANDLE_PREVIOUS_KEY_ID      prior key id, valid for one handle TTL after rotation
  NMR_HANDLE_ROTATED_AT           unix seconds when the active key became current
  NMR_HANDLE_REVOKED_KEY_IDS      comma-separated ids dropped immediately
  NMR_HANDLE_TTL_SECONDS          default 300, maximum 600
  NMR_HANDLE_KEY_FILE             mode-600 JSON key file, or an existing handle-keys.json under PARSE_PRIVACY_ROOT
                                  A missing, short, or unreadable key refuses startup. No default key is created.
  NMR_RECONCILE_CARVEOUT          backend only. username#users.id=account_id pairs,
                                  same parser as NMR_LEDGER_WRITE_CARVEOUT.
                                  Editor agents only. A credential id is not a key.
                                  MCP does not read this and does not decide.
  Handles, payee tokens, and the vault partition bind to credential_id from the
  agent login response. That id is also the signed cid claim. agt is only a boolean.
  A token hash is not an identity.

Fail closed: if the gate is on and cannot load, has no key, or finds raw PII after
tokenizing, the tool returns an error with kinds only and nothing else.
"""

from __future__ import annotations

import base64
import secrets
import contextvars
import copy
import hashlib
import hmac
import json
import os
import random
import re
import stat
import sys
import unicodedata
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any

import threading

import handle_seal
import local_read
import personal_mode
from catalog import REGISTERED_TOOLS, TOOL_CATALOG

ENV_ON = "NMR_PRIVACY_GATE"
ENV_AUDIENCE = "NMR_SESSION_AUDIENCE"
DEFAULT_SCOPE = "louis"
OWNER_AUDIENCE = "owner"
MASKED_AUDIENCES = frozenset({"staff", "outside"})
OWNER_ROLES = frozenset({"owner", "admin", "super_admin"})

VENDOR_KEYS = {"payee", "bank_payee_alias", "vendor", "match_text", "merchant", "debt_name"}
ACCOUNT_KEYS = {"account_name", "account_number", "funding_account_name", "transfer_account_name"}
PERSON_KEYS = {"username", "owner", "owner_name", "display_name", "full_name", "contact_name"}
EMAIL_KEYS = {"email", "contact_email", "to_email"}
# Personal mode must not treat a numeric account number or payee as money.
_IDENTIFIER_KEYS = VENDOR_KEYS | ACCOUNT_KEYS | PERSON_KEYS | EMAIL_KEYS
CELLS = {"memo": "Text", "notes": "Text"}
LABEL_KEYS = {"category", "category_name", "group", "group_name", "from_category", "to_category",
              "source_category", "target_category"}
ACCOUNT_TYPES = {"checking", "savings", "cash"}
DEBT_HINTS = {"apr", "minimum_payment", "due_day"}
USER_HINTS = {"username", "role", "email"}

# Same edges as app.domain.egress_mask.amount_band. The MCP image does not ship
# the backend package, so the masked path carries this copy.
_BANDS = [0, 10, 50, 100, 500, 1000, 5000, 10000, 50000, 100000]
_MONEY_KEYS = {
    "amount", "available", "projected", "ending_balance", "spent", "returned",
    "budgeted", "remaining", "assigned", "income", "planned_income",
    "ready_to_assign", "from_last_month", "to_next_month", "opening_balance",
    "minimum_payment", "balance", "baseline_projected", "what_if_projected",
    "gap", "books", "net", "paid", "total_paid", "ytd", "ytd_paid",
    "statement_ending_balance",
    "debt_applied_amount",
}
# Personal mode sends exact cents only for these names. Amount fields and
# balances are in _MONEY_KEYS. Schema cents fields, runway money keys, and the
# month-package, safe-to-assign, and envelope producers are named here too.
# Every other numeric string or float stays a dollar band. "total" stays a count.
_EXACT_MONEY_KEYS = _MONEY_KEYS | {
    "cleared_income",
    "assigned_and_adjustments",
    "ready_to_assign_without_planned_income",
    "opening_ledger",
    "opening_statement",
    "closing_ledger",
    "closing_statement",
    "planned",
    "statement",
    "ledger",
    "starting_balance",
    "low",
    "weekly_average",
    "cash_floor",
    "impact",
    "shortfall",
    "next_rent",
    "total_gap",
    "peak_gap",
    "need",
    "funded",
    "held_for_next_rent",
    "floor",
    "envelopes",
    "previous_assigned",
    "new_assigned",
    "originally_budgeted",
    "added_mid_month",
    "rolled_in",
    "spent_cleared",
    "spent_planned",
    "spent_processing",
    "activity",
    "threshold",
    "month_income",
    "income_cleared",
    "income_planned",
    "month_expenses",
    "expense_cleared",
    "expense_planned",
    "month_net",
    "cash_carried_in",
    "income_received",
    "pay_still_expected",
    "set_aside",
    "over_budget",
    "released_unused",
    "left_to_assign",
    "linked_transfer_inflow",
    "planned_income_in_ready_to_assign",
    "inflow",
    "outflow",
}
_SCORE_KEYS = {
    "confidence", "score", "match_score", "similarity", "probability",
    "certainty", "pct", "percent", "percentage",
}
_COUNT_KEYS = {
    "total", "count", "created", "skipped", "errors", "matched_existing",
    "move_count", "entry_count", "writes", "changed", "limit", "offset",
    "total_uncategorized",
}
_TOKEN = re.compile(r"^(?:Vendor|Acct|Person|Email|Text)-\d+$")
_PAYEE_HMAC = re.compile(r"^Vendor-[0-9a-f]{32}$")
_CATEGORY_KEYS = LABEL_KEYS | {"categories"}
_ENVELOPE_KEYS = {"envelope", "envelopes", "envelope_name", "envelope_names"}
_LABEL_PARENTS = _CATEGORY_KEYS | _ENVELOPE_KEYS | {"group", "groups"}
_PAGE_CAP = 25
# A window handle stores two ids in one integer: the page's display row in
# the high half, so a follow-up read matches the cloned slot, and the specific
# row in the low half, so delete removes that row. A filler's low half is 0.
_WINDOW_ID_BITS = 32
_WINDOW_ID_MASK = (1 << _WINDOW_ID_BITS) - 1
_PAGING_KEYS = ("has_more", "limit", "offset", "page_size")
# Numbers on these keys stay exact. Everything else numeric is ranged.
_EXACT_KEYS = {
    "id", "account_id", "user_id", "statement_id", "category_id",
    "split_id", "entry_id", "occurred_on", "posted_on", "date", "period_end",
    "horizon_date", "start", "month", "status", "type", "role", "has_more",
    "planned", "linked", "ok", "active",
    "code",
}
# Real ledger, account, scheduled, debt, and import identifiers. A masked
# session does not receive them. Entry windows assign their own handles later.
# matched_existing_ids stays a count range. client_id stays the text placeholder.
_KEPT_ID_KEYS = frozenset({"matched_existing_ids", "client_id"})
# Whole-field placeholder. Masked sessions do not guess which tokens are payees.
_MASKED_TEXT = "masked"
# Fields that can carry user-typed or ledger-derived sentences. Schema audit:
# voice question/detail/reason/spoken_answer/answer, ledger memo, debt notes,
# description, plain_summary, statement text, message/comment/summary/explanation.
_FREE_TEXT_KEYS = frozenset({
    "question", "detail", "reason", "spoken_answer", "answer",
    "memo", "notes", "description", "plain_summary", "statement",
    "message", "comment", "comments", "summary", "explanation",
    "prompt", "query", "content", "body", "text", "narrative", "hint",
})
# Sentences this server itself emits. Anything else in a free-text field is masked.
_APP_TEXT = frozenset({
    "not implemented",
    "Access denied",
    "account_id is required",
    "account_id is required. This tool does not apply a rule to every account.",
    "answers is required",
    "each answer needs an id",
    "each answer needs a category",
    "question is required",
    "confirm: true is required. Ask the user before deleting.",
    "Preview this apply and pass its preview token before writing.",
    "confirm: true is required. Ask the user before stopping future planned rows.",
    "global rules are an admin HTTP action; this tool requires account_id",
    "Max 100 entries per call",
    "Split amounts must be positive",
    "Insufficient permissions",
    "cannot close a future budget month",
    "Account not found",
    "Use the NMR app to stop or edit a scheduled item.",
    "Use the NMR app to reconcile statements.",
    "Use the NMR app to run what-if scenarios.",
    "RAG unavailable (mandatory); no non-RAG fallback",
    "format must be csv or plaid_json",
    "plaid_json content is not valid JSON: Expecting property name enclosed in double quotes",
})
_TOOL_NAMES = frozenset(REGISTERED_TOOLS)
_AUTH_MODES = frozenset({"agent"})
_WRITE_SCOPES = frozenset({"reconciliation"})
_CLIENT_NAMES = frozenset({"claude", "cursor", "codex", "any-mcp"})
_CAPABILITY_TEXT = {
    "name": frozenset({"nmr-v2-mcp"}),
    "owner": frozenset({"accountant"}),
    "identity": frozenset({"automation"}),
    "note": frozenset({"One catalog for every client. MCP does not compute balances."}),
}
# Values these keys may keep. Anything else is caller-supplied text.
_ENUM_VALUES = {
    "code": frozenset({
        "ACCESS_DENIED",
        "ACCOUNT_ID_REQUIRED",
        "BAD_ARGUMENTS",
        "BAD_REQUEST",
        "CONFIRM_REQUIRED",
        "CONFLICT",
        "FORBIDDEN",
        "GLOBAL_RULES_HTTP_ONLY",
        "INSUFFICIENT_PERMISSIONS",
        "MAX_ENTRIES",
        "MONTH_CLOSE_REFUSED",
        "NOT_FOUND",
        "NOT_IMPLEMENTED",
        "PRIVACY_GATE",
        "PRIVACY_GATE_BLOCKED",
        "PRIVACY_GATE_UNAVAILABLE",
        "REQUEST_FAILED",
        "SPLIT_AMOUNTS_MUST_BE_POSITIVE",
        "UNAUTHORIZED",
        "UNAVAILABLE",
        "VALIDATION_ERROR",
    }),
    "status": frozenset({"cleared", "planned", "pending", "posted", "slim"}),
    "type": frozenset({"checking", "savings", "cash"}),
    "role": frozenset({"owner", "admin", "super_admin", "editor"}),
    "error": frozenset({
        "privacy_gate",
        "privacy_gate_blocked",
        "privacy_gate_unavailable",
    }),
}
_ISO_DATE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
_MONTH_ONLY = re.compile(r"^[0-9]{4}-[0-9]{2}$")
# Egress may rename a key to Text-N or splice Text-N into it (ready_to_assign
# becomes ready_Text-30_assign). The number is walk order, not a name. Digits
# are ASCII only: a Unicode digit is not a token we accept.
_EGRESS_TOKEN_KEY = re.compile(r"^(?:[A-Za-z0-9_]*Text-[0-9]+[A-Za-z0-9_]*)+$")
_EGRESS_VALUE_TOKEN = re.compile(r"^(?:Vendor|Acct|Person|Email|Text|Amt|Id)-[0-9]+$")
_TEXT_VALUE = re.compile(r"^Text-[0-9]+$")
# The pipeline keeps the sign and replaces the digits: "-84.27" becomes "-Text-22".
# A learned amount can sit inside a longer one: 8600.00 becomes 8Text-24.
_TOKEN_INSIDE = re.compile(r"(?:Text|Amt)-[0-9]+")
_LEDGER_STATUS = frozenset({"cleared", "planned", "pending", "posted", "slim"})
# Privacy facts. These are server verdicts, not caller text. The pipeline
# tokenizes the word "unknown" (it is also a name), and collapsing that token
# to "masked" fails the fact-status enum. The four words are copied back.
# Anything else, including a payee stuffed into status, stays masked.
_FACT_STATUS = frozenset({"yes", "no", "partial", "unknown"})
# Day-level dates are coarsened to the month. The month field itself is not a
# date; egress tokenizes it, and the masked value is the placeholder.
_COARSE_DATE_KEYS = frozenset({
    "occurred_on", "posted_on", "date", "period_end", "as_of",
    "horizon_date", "start", "statement_period_end", "goal_date",
})
# Schema rejection and an egress key we cannot map share one body. The payload,
# the token, and the field name stay out of it.
UNIFORM_GATE_ERROR = {"status": 503, "code": "PRIVACY_GATE", "detail": "Access denied"}
# User-written fields. detail is the server error channel and is not in this set.
_USER_PROSE_KEYS = _FREE_TEXT_KEYS - {"detail"}


def _schema_keys() -> frozenset[str]:
    """Keys the tool schema and the server responses already name.

    A structured error detail may keep these keys. Any other key is user-written.
    """
    found: set[str] = set()

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            props = node.get("properties")
            if isinstance(props, dict):
                found.update(str(name) for name in props)
            for item in node.values():
                walk(item)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    for spec in TOOL_CATALOG:
        walk(spec.get("inputSchema"))
        walk(spec.get("outputSchema"))
    found |= set(_EXACT_KEYS)
    found |= set(_MONEY_KEYS)
    found |= set(_COUNT_KEYS)
    found |= set(_SCORE_KEYS)
    found |= set(_CATEGORY_KEYS)
    found |= set(_ENVELOPE_KEYS)
    found |= set(VENDOR_KEYS)
    found |= set(PERSON_KEYS)
    found |= set(ACCOUNT_KEYS)
    found |= set(EMAIL_KEYS)
    found |= set(_FREE_TEXT_KEYS)
    found |= {
        "loc", "msg", "ctx", "input", "url",
        "entries", "tools", "registered", "clients", "note", "name",
        "owner", "identity", "balance", "mode", "write_scope",
        "authenticated", "can_write", "ref", "matched_existing_ids",
        "page_size", "splits", "rows", "answers", "scheduled", "rules",
        "transactions", "accounts", "detail", "error", "payee", "code",
        "status", "type", "role",
        "debt_applied_amount", "in_period_cleared", "unmatched_planned",
        "post_statement_cleared", "category_suggestions", "statement_id",
        "ref", "capped", "processing", "stale", "source", "suggestion",
        "debt_name", "splits", "linked", "import_key", "note",
        "citation_ids", "rag_path", "retrieval", "entry_id",
        "inflow", "outflow", "low_point", "first_negative",
        "opening", "opening_on", "leftover_discretionary",
        "envelope_remaining", "unscheduled_remaining", "unscheduled_highlight",
    }
    return frozenset(found)


_SCHEMA_KEYS = _schema_keys()

GATE_INSTRUCTIONS = (
    "\n\n## Privacy gate (on)\n"
    "Payees, account names and numbers, people and emails reach you as codes such as "
    "Vendor-3, Acct-1, Person-2, Email-1. Questions, details, spoken answers, memos, notes, "
    "and other free text are the placeholder \"masked\". Dollar amounts are ranges, not exact "
    "cents. Confidence and match scores are low, med, or high. Counts are ranges. Dates stay. "
    "Category and envelope names are Category-N and Envelope-N. Use the codes as they are in tool arguments (they are turned "
    "back into real values inside NMR). Never ask for or guess the real values.\n"
)
_PERSONAL_GATE_INSTRUCTIONS = (
    "\n\n## Privacy gate (on)\n"
    "Payees, account names and numbers, people and emails reach you as codes such as "
    "Vendor-3, Acct-1, Person-2, Email-1. Questions, details, spoken answers, memos, notes, "
    "and other free text are the placeholder \"masked\". Dollar amounts on money fields are "
    "exact cents. Other numbers stay ranges. Confidence and match scores are low, med, or high. "
    "Counts are ranges. Dates stay. "
    "Category and envelope names are Category-N and Envelope-N. Use the codes as they are in tool arguments (they are turned "
    "back into real values inside NMR). Never ask for or guess the real values.\n"
)
_OWNER_GATE_INSTRUCTIONS = (
    "\n\n## Privacy gate (on)\n"
    "Payees, account names and numbers, people and emails reach you as codes such as "
    "Vendor-3, Acct-1, Person-2, Email-1; memos and notes as Text-N. Amounts and dates are "
    "real, to the cent. Category names are real. Use the codes as they are in tool arguments "
    "(they are turned back into real values inside NMR). Never ask for or guess the real values.\n"
)


class GateError(RuntimeError):
    """The gate is on but refused or could not run. ``body`` is safe to show."""

    def __init__(self, body: dict[str, Any]) -> None:
        super().__init__(body.get("error", "privacy_gate"))
        self.body = body


# One call's bind, account stack, and identity live in the calling context.
# A second thread cannot swap them out from under an in-flight mask or restore.
_bound_client: contextvars.ContextVar[Any] = contextvars.ContextVar("nmr_bound_client", default=None)
_account_stack: contextvars.ContextVar[tuple[str, ...]] = contextvars.ContextVar(
    "nmr_account_stack", default=("",)
)
_identity_failure: contextvars.ContextVar[int | None] = contextvars.ContextVar(
    "nmr_identity_failure", default=None
)
# First successful (user id, role, automation flag) for this bind. A later me()
# that disagrees fails closed instead of switching caller or unmasking.
_pinned_identity: contextvars.ContextVar[tuple[str, str, bool] | None] = contextvars.ContextVar(
    "nmr_pinned_identity", default=None
)
_last_mask_scope: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "nmr_last_mask_scope", default=None
)


def audience() -> str:
    """Requested audience. Unset and unknown values are masked, not owner."""
    raw = os.environ.get(ENV_AUDIENCE, "").strip().lower()
    if raw == OWNER_AUDIENCE:
        return OWNER_AUDIENCE
    if raw in MASKED_AUDIENCES:
        return raw
    return "masked"


def bind_client(client: Any) -> Any:
    """Remember the signed-in client for this call. Returns the previous one.

    The binding is per thread and per task. A new bind starts identity over,
    so a timeout on the previous call does not stick to the next one.
    """
    previous = _bound_client.get()
    _bound_client.set(client)
    _identity_failure.set(None)
    _pinned_identity.set(None)
    return previous


def _explicit_owner_request() -> bool:
    return os.environ.get(ENV_AUDIENCE, "").strip().lower() == OWNER_AUDIENCE


def _signed_in_owner(client: Any) -> bool:
    """Owner only when this bind's identity succeeded and the role is an owner.

    A timeout or an unusable id latches. A later owner profile does not unmask
    that call.
    """
    profile = _profile_for_bind(client)
    if profile is None or profile.get("is_automation"):
        return False
    return str(profile.get("role") or "").strip().lower() in OWNER_ROLES


def masks_session(client: Any = None) -> bool:
    """True unless this process asked to be the owner and me() agrees.

    An unset audience, an unknown label, or ``owner`` with a staff login stays masked.
    """
    if not _explicit_owner_request():
        return True
    who = _bound_client.get() if client is None else client
    if who is None:
        return True
    return not _signed_in_owner(who)


def enabled() -> bool:
    """True when tool results must be masked before this session sees them."""
    return masks_session()


def gate_instructions() -> str:
    """Masked-session instructions. Personal mode does not deny exact cents."""
    if _personal_deployment():
        return _PERSONAL_GATE_INSTRUCTIONS
    return GATE_INSTRUCTIONS


def session_instructions() -> str:
    """Text appended to the accountant instructions while the gate is on."""
    if masks_session():
        return gate_instructions()
    return _OWNER_GATE_INSTRUCTIONS


def _strip_number(value: object) -> str:
    """Drop currency marks and digit separators (_, comma, apostrophe, space)."""
    text = str(value).replace("$", "").replace("\u2212", "-").strip()
    return re.sub(r"(?<=\d)[,_'\u00a0\u202f ](?=\d)", "", text)


def _amount_band(value: object) -> str:
    """Signed magnitude band. -84.27 -> '-50-100'. Never the cents."""
    try:
        parsed = Decimal(_strip_number(value))
    except (InvalidOperation, ValueError):
        return "unknown"
    sign = "-" if parsed < 0 else ""
    magnitude = abs(parsed)
    for low, high in zip(_BANDS, _BANDS[1:]):
        if magnitude < high:
            return f"{sign}{low}-{high}"
    return f"{sign}{_BANDS[-1]}+"


def _personal_deployment() -> bool:
    """Live /health label. The env predicate is only the import-time baseline."""
    return personal_mode.personal_deployment()


# Env at import, before the server asks /health. ``capture_deployment_schema``
# replaces this with the backend label before tools are served. A later change
# fails closed. Import does not call /health.
_PERSONAL_AT_IMPORT = personal_mode._env_personal()


def capture_deployment_schema() -> None:
    """Remember the backend label the output schema was built from."""
    global _PERSONAL_AT_IMPORT
    _PERSONAL_AT_IMPORT = _personal_deployment()


def deployment_flipped() -> bool:
    """True when /health no longer matches the schema captured for this process."""
    return _personal_deployment() != _PERSONAL_AT_IMPORT


def _exact_cents(value: object) -> str:
    """Signed cents. -84.27 stays -84.27. A band or other junk is unknown."""
    try:
        parsed = Decimal(_strip_number(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError):
        return "unknown"
    if parsed == 0:
        return "0.00"
    return f"{parsed:.2f}"


def _personal_money_value(key: str | None, value: object) -> bool:
    """A numeric cents field that personal mode may keep, even on a prose key.

    ``statement`` is free text when it is a CSV and cents on the reconcile
    balance check. Customer mode still masks the prose key, so that path stays
    byte-identical.
    """
    return bool(
        key in _EXACT_MONEY_KEYS
        and _personal_deployment()
        and _is_numeric(value)
    )


def _money_shaped(value: object) -> bool:
    """Household money: at most 2 decimal places and at most 7 whole digits.

    Eight or more whole digits, or a longer fractional tail, is an identifier
    or a non-cent figure. Those stay bands so a card-like amount cannot leave
    as exact cents.
    """
    text = _strip_number(value)
    if not re.fullmatch(r"-?\d+(?:\.\d{1,2})?", text):
        return False
    whole = text.split(".", 1)[0].lstrip("-")
    return 0 < len(whole) <= 7


def _ai_amount(value: object) -> str:
    """Exact cents on personal NMR when the value looks like money.

    A customer deployment always uses a dollar band. An allowlisted key whose
    value is identifier-shaped, such as a 16-digit amount, is banded too.
    """
    if _personal_deployment() and _money_shaped(value):
        return _exact_cents(value)
    return _amount_band(value)


def _placeholder_amount() -> str:
    """Empty-window filler. Personal NMR uses cents so it matches that schema."""
    if _personal_deployment():
        return "0.00"
    return "-0-10"


def _count_range(value: object) -> str:
    """Unsigned count band, same edges as dollar amounts."""
    try:
        magnitude = abs(Decimal(str(value).strip()))
    except (InvalidOperation, ValueError):
        return "unknown"
    for low, high in zip(_BANDS, _BANDS[1:]):
        if magnitude < high:
            return f"{low}-{high}"
    return f"{_BANDS[-1]}+"


def _score_band(value: object) -> str:
    """Confidence, match, probability, or percent as low / med / high.

    Below 0.40 is low, below 0.75 is med, otherwise high. Numbers above 1 are
    percents (60 -> 0.60).
    """
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.lower() in {"low", "med", "high"}:
            return stripped.lower()
        if stripped.endswith("%"):
            stripped = stripped[:-1]
        text = stripped
    else:
        text = str(value)
    try:
        number = float(text.strip())
    except (TypeError, ValueError):
        return "med"
    if number > 1:
        number = number / 100.0
    if number < 0.40:
        return "low"
    if number < 0.75:
        return "med"
    return "high"


def _numeric_text(value: object) -> str:
    return _strip_number(value)


def _is_numeric(value: object) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float, Decimal)):
        return True
    if not isinstance(value, str):
        return False
    return bool(re.fullmatch(r"-?\d+(?:\.\d+)?", _numeric_text(value)))


def _is_score_key(key: str | None) -> bool:
    if not key:
        return False
    return (
        key in _SCORE_KEYS
        or key.endswith("_score")
        or key.endswith("_confidence")
        or key.endswith("_probability")
        or key.endswith("_pct")
    )


# Server-authored text returned before a client is bound. A lost worker context
# still masks everything else.
_UNBOUND_SAFE_TEXT = frozenset({"not implemented"})


def _collect_payees(obj: Any, found: set[str] | None = None) -> set[str]:
    """Payee strings in this payload, so prose can be scrubbed without guessing capitals."""
    found = set() if found is None else found
    if isinstance(obj, dict):
        for key, value in obj.items():
            if str(key).lower() in VENDOR_KEYS and isinstance(value, str) and value.strip():
                found.add(value.strip())
            else:
                _collect_payees(value, found)
    elif isinstance(obj, list):
        for item in obj:
            _collect_payees(item, found)
    return found


class _Memory:
    """Payees and category labels for one scope, account, and caller."""

    def __init__(self) -> None:
        self.payees: set[str] = set()
        self.labels: set[str] = set()
        self.primed: bool = False
        self.category_tokens: dict[str, str] = {}
        self.envelope_tokens: dict[str, str] = {}


_memories: dict[tuple[str, str, str], _Memory] = {}
# Distinct (scope, account, credential) buckets. A re-login does not add one.
_MEMORY_CAP = 32
_captured_entry_ids: contextvars.ContextVar[dict[str, list[int | None]] | None] = contextvars.ContextVar(
    "nmr_captured_entry_ids", default=None
)


def _push_account(account: str) -> None:
    _account_stack.set(_account_stack.get() + (str(account or ""),))


def _pop_account() -> None:
    current = _account_stack.get()
    if len(current) <= 1:
        _account_stack.set(("",))
        return
    _account_stack.set(current[:-1])


def _token_binding(client: Any) -> str | None:
    """Credential id stored from the backend login response.

    The JWT's ``agt`` claim is only a boolean. A token hash and an unsigned
    payload are not an identity. The caller does not supply this id.
    """
    credential_id = getattr(client, "credential_id", None)
    if not isinstance(credential_id, str):
        return None
    cleaned = credential_id.strip()
    if not cleaned or len(cleaned) > _MAX_IDENTITY_LENGTH:
        return None
    if any(_invisible_mark(char) for char in cleaned):
        return None
    return "cid:" + cleaned


def _stable_secret(client: Any) -> str:
    """Backend-issued credential id. An unbound login is not an identity."""
    bound = _token_binding(client)
    return bound or ""


def _missing_identity(value: object) -> bool:
    return value is None or value == ""


_MAX_IDENTITY_LENGTH = 256


def _invisible_mark(char: str) -> bool:
    """Control, format, enclosing, and invisible combining marks.

    A combining accent on a letter stays. A variation selector or grapheme
    joiner does not, even when it sits inside an otherwise normal id.
    """
    category = unicodedata.category(char)
    if category[0] == "C" or category == "Me":
        return True
    if category != "Mn":
        return False
    name = unicodedata.name(char, "")
    return (
        "VARIATION SELECTOR" in name
        or "GRAPHEME JOINER" in name
        or name.startswith("MONGOLIAN FREE VARIATION")
    )


def _identity_text(value: object) -> str | None:
    """A usable user id.

    Non-negative integers are ids. Blank strings, non-scalars, negative
    integers, and strings longer than 256 characters are not. Control, format,
    and invisible combining marks are not, including when one is embedded.
    """
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return None
    if isinstance(value, int):
        if value < 0:
            return None
        return str(value)
    cleaned = value.strip()
    if not cleaned or len(cleaned) > _MAX_IDENTITY_LENGTH:
        return None
    if any(_invisible_mark(char) for char in cleaned):
        return None
    base = "".join(char for char in cleaned if unicodedata.category(char) not in {"Mn", "Me"})
    if not base.strip():
        return None
    return cleaned


def _resolved_user(profile: dict[str, Any]) -> str | None:
    """id when it is a real value, otherwise username. An invalid value is a failure."""
    if "id" in profile and not _missing_identity(profile.get("id")):
        return _identity_text(profile.get("id"))
    if "username" in profile and not _missing_identity(profile.get("username")):
        return _identity_text(profile.get("username"))
    return None


def _fail_identity(client: Any) -> None:
    """One failed me() sticks for this call. A later success must not reopen it."""
    _identity_failure.set(id(client))


def _identity_stamp(profile: dict[str, Any], user: str) -> tuple[str, str, bool]:
    role = str(profile.get("role") or "").strip().lower()
    return user, role, bool(profile.get("is_automation"))


def _profile_for_bind(client: Any) -> dict[str, Any] | None:
    """The signed-in profile for this bind, or None once identity has failed.

    The first successful id and role are kept. A later me() that returns a
    different id or role fails closed for the rest of the bind, so a lookup
    cannot switch callers or upgrade an editor to owner. A timeout, a non-dict,
    or an unusable id does the same.
    """
    if client is None or _identity_failure.get() == id(client):
        return None
    try:
        profile = client.me()
    except Exception:  # noqa: BLE001
        _fail_identity(client)
        return None
    if not isinstance(profile, dict):
        _fail_identity(client)
        return None
    user = _resolved_user(profile)
    if user is None:
        _fail_identity(client)
        return None
    stamp = _identity_stamp(profile, user)
    pinned = _pinned_identity.get()
    if pinned is None:
        _pinned_identity.set(stamp)
        return profile
    if pinned != stamp:
        _fail_identity(client)
        return None
    return profile


def _user_id(client: Any) -> str | None:
    """Signed-in user id. None means the lookup failed, so scrubbing must not use an empty bucket."""
    profile = _profile_for_bind(client)
    if profile is None:
        return None
    return _resolved_user(profile)


_UNRESOLVED = "unresolved:"


def _memory_credential() -> str:
    """Same caller after a JWT rotation. A failed lookup does not share one empty bucket."""
    client = _bound_client.get()
    if client is None:
        return ""
    secret = _stable_secret(client)
    user = _user_id(client)
    if user is None:
        tail = secret if secret else str(id(client))
        return _UNRESOLVED + tail
    if secret and user:
        return secret + ":user:" + user
    if user:
        return "user:" + user
    return "anon:" + str(id(client))


def _identity_unresolved() -> bool:
    """True when this call has no usable caller. Mask everything.

    A worker that lost the context has no bound client. That is a failure,
    same as a me() timeout, not an anonymous open bucket.
    """
    if _bound_client.get() is None:
        return True
    return _memory_credential().startswith(_UNRESOLVED)


_ENV_FINGERPRINT = re.compile(r"[0-9a-f]{32}")


def redact_env_fingerprint(value: str) -> str:
    """Drop an env credential fingerprint before it can reach a log.

    The replacement is not the fingerprint. A numeric or other credential id
    is left as it is.
    """

    def repl(match: re.Match[str]) -> str:
        digest = hashlib.sha256(match.group(0).encode()).hexdigest()[:16]
        return "redacted-" + digest

    return _ENV_FINGERPRINT.sub(repl, value)


def vault_scope() -> str:
    """One vault partition per caller, so a shared scope does not mix payees."""
    cred = _memory_credential()
    raw = scope() if not cred else scope() + ":" + cred
    return redact_env_fingerprint(raw)


def _memory(account: str | None = None) -> _Memory:
    aid = _account_stack.get()[-1] if account is None else str(account or "")
    key = (scope(), aid, _memory_credential())
    found = _memories.get(key)
    if found is not None:
        return found
    while len(_memories) >= _MEMORY_CAP:
        _memories.pop(next(iter(_memories)))
    found = _Memory()
    _memories[key] = found
    return found


def known_payees(account: str = "") -> set[str]:
    return set(_memory(account).payees)


def _remember(bucket: set[str], names: Any) -> None:
    for name in names:
        cleaned = str(name or "").strip()
        if cleaned and not _TOKEN.match(cleaned):
            bucket.add(cleaned)


def note_payees(names: Any, account: str | None = None) -> None:
    """Remember household payees for this account and scope."""
    _remember(_memory(account).payees, names)


def _identity_failure_latched() -> bool:
    """True once this bind's me() has failed. Does not call me() again."""
    client = _bound_client.get()
    return client is not None and _identity_failure.get() == id(client)


def range_agent_payload(payload: Any, payees: set[str] | None = None) -> Any:
    """Dollar ranges, score bands, and count ranges for a masked session.

    A me() that fails while the tree is walked latches after some labels were
    already copied. The finished tree is masked again so those labels do not
    leave.
    """
    household = set(_memory().payees)
    household.update(payees or set())
    ranged = _range_node(payload, None, household)
    if _identity_failure_latched():
        return _range_node(payload, None, household)
    return ranged


def _count_bounds(value: object) -> tuple[int, int | None]:
    try:
        magnitude = abs(int(Decimal(str(value).strip())))
    except (InvalidOperation, ValueError):
        return 0, None
    for low, high in zip(_BANDS, _BANDS[1:]):
        if magnitude < high:
            return low, high
    return _BANDS[-1], None


def _capped_limit(value: object) -> object:
    """A masked read asks for at most one page. A non-number is left for the backend."""
    if isinstance(value, bool):
        return _PAGE_CAP
    if isinstance(value, int):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = int(value)
        except ValueError:
            return value
    else:
        return value
    if parsed > _PAGE_CAP:
        return _PAGE_CAP
    return parsed


def clamp_masked_page(arguments: dict[str, Any]) -> dict[str, Any]:
    """Masked sessions cannot pick an offset. A short or empty page would be an exact total."""
    if "offset" not in arguments and "limit" not in arguments:
        return arguments
    clamped = dict(arguments)
    if "offset" in clamped:
        clamped["offset"] = 0
    if "limit" in clamped:
        clamped["limit"] = _capped_limit(clamped["limit"])
    return clamped


def _window_size(count: int) -> int:
    """How many rows a masked list shows.

    Fewer than 10 real rows show a window of 10. Ten or more show a window of
    25. Every count in a band shares that length, so the length is not the count.
    """
    if count < 10:
        return 10
    return _PAGE_CAP


# A handle this caller was never shown. Same body the ledger uses for a missing row.
_UNKNOWN_ROW = {"status": 404, "code": "ACCESS_DENIED", "detail": "Access denied"}
# Every issued handle, real or filler, gets this on a write. Nothing is changed.
_MASKED_WRITE = {"status": 403, "code": "ACCESS_DENIED", "detail": "Access denied"}
# Stop and edit of a scheduled item stay in the NMR app. One body for every
# id, handle, empty list, and non-empty list, so the refusal is not a count.
_SCHEDULED_APP_REFUSAL = {
    "status": 403,
    "code": "ACCESS_DENIED",
    "detail": "Use the NMR app to stop or edit a scheduled item.",
}
_ROW_ID_KEYS = {"id", "entry_id", "source_entry_id", "split_id", "id_a", "id_b"}
_ROW_WRITE_TOOLS = {
    "update_transaction",
    "delete_transaction",
    "categorize_rows",
    "apply_owner_answers",
    "dismiss_duplicate_pair",
}


def drop_process_caches() -> None:
    """No handle map and no fallback key are kept. Restart uses the configured key."""
    return None


def require_handle_key() -> None:
    """Refuse to serve when the handle key is missing or shorter than 32 bytes.

    The published example key is refused outside personal mode. Personal mode
    warns and continues so a leftover published example key still starts.
    """
    config = _handle_config()
    published = {
        base64.b64decode("PxJhnyLSL4+hm0U7+f77pFW+Z2cSQ8MxwJTQHwJiCqg="),
        base64.b64decode("UkVQTEFDRV9NRV9IQU5ETEVfS0VZXzMyX0JZVEVTISE="),
    }
    if published.intersection(config.keys.values()) and not _personal_deployment():
        raise GateError(
            {"error": "privacy_gate_unavailable", "reason": "handle key is a committed placeholder"}
        )
    if published.intersection(config.keys.values()):
        print("NMR_HANDLE_KEYS is a published example secret", file=sys.stderr)


def configured_handle_ttl() -> int:
    """Seconds a new handle lives. Above 10 minutes is rejected."""
    try:
        return handle_seal.configured_ttl()
    except handle_seal.HandleConfigError as exc:
        raise GateError({"error": "privacy_gate_unavailable", "reason": str(exc)}) from None


def looks_like_sealed_handle(value: object) -> bool:
    return handle_seal.looks_like_sealed_handle(value)


def payee_token(payee: str, caller: str | None = None, credential: str | None = None) -> str:
    """HMAC of the server key, caller, credential, and the NFKC-casefolded payee.

    Passing ``caller`` compares tokens without a bound session. The live gate
    fills both from the signed-in caller and that caller's token id.
    """
    if caller is None and credential is None:
        who = _handle_caller()
        cred = _handle_credential()
        if not who or not cred:
            raise GateError({"error": "privacy_gate_unavailable", "reason": "handle identity rejected"})
    else:
        who = caller if caller is not None else (_handle_caller() or "")
        cred = credential if credential is not None else ""
        if not who:
            raise GateError({"error": "privacy_gate_unavailable", "reason": "handle identity rejected"})
    try:
        config = _handle_config()
    except GateError:
        raise
    return handle_seal.payee_token(config.active_key, who, payee, cred or "")


_fallback_lock = threading.Lock()
_fallback_ids: dict[tuple[str, str], int] = {}


def _stable_fallback(kind: str, value: object) -> str:
    """Distinct stable token when caller identity cannot mint an HMAC."""
    cleaned = str(value or "").strip().casefold() or kind.casefold()
    key = (kind, cleaned)
    with _fallback_lock:
        found = _fallback_ids.get(key)
        if found is None:
            found = 1 + sum(1 for item in _fallback_ids if item[0] == kind)
            _fallback_ids[key] = found
        return f"{kind}-{found}"


def _display_payee(payee: str) -> str:
    """Caller-bound token. A failed identity lookup does not bind an empty caller."""
    if not _handle_caller() or not _handle_credential():
        return _stable_fallback("Vendor", payee)
    try:
        return payee_token(payee)
    except GateError:
        return _stable_fallback("Vendor", payee)


def _retoken_payees(original: Any, masked: Any) -> Any:
    """Replace vault Vendor-N display with this caller's HMAC. No module cache."""
    if isinstance(masked, dict):
        source = original if isinstance(original, dict) else {}
        out: dict[str, Any] = {}
        for key, value in masked.items():
            raw = source.get(key)
            if (
                str(key).lower() in VENDOR_KEYS
                and isinstance(raw, str)
                and isinstance(value, str)
                and not _PAYEE_HMAC.match(value)
                and (_TOKEN.match(value) or value == raw)
                and not _TOKEN.match(raw)
            ):
                out[key] = _display_payee(raw)
            else:
                out[key] = _retoken_payees(raw, value)
        return out
    if isinstance(masked, list):
        source_list = original if isinstance(original, list) else []
        return [
            _retoken_payees(source_list[index] if index < len(source_list) else None, item)
            for index, item in enumerate(masked)
        ]
    return masked


def _vault_vendor_payees() -> list[str]:
    """Payees in this caller's vault right now. Nothing is kept on the module."""
    try:
        mod = egress()
        tok = mod.vault.load(privacy_root(), vault_scope())
    except Exception:
        return []
    found: list[str] = []
    for item in getattr(tok, "forward", ()) or ():
        if isinstance(item, tuple) and len(item) >= 2 and item[0] == "Vendor" and isinstance(item[1], str):
            found.append(item[1])
    return found


def _restore_payee_value(value: str) -> str:
    """Resolve one HMAC token from the vault for this caller and credential only."""
    if not _PAYEE_HMAC.match(value):
        return value
    caller = _handle_caller()
    credential = _handle_credential()
    if not caller or not credential:
        raise GateError(dict(_UNKNOWN_ROW))
    try:
        config = _handle_config()
    except GateError:
        raise GateError(dict(_UNKNOWN_ROW)) from None
    for payee in _vault_vendor_payees():
        minted = handle_seal.payee_token(config.active_key, caller, payee, credential)
        if hmac.compare_digest(value, minted):
            return payee
    raise GateError(dict(_UNKNOWN_ROW))


def _restore_payee_tree(value: Any) -> Any:
    if isinstance(value, str):
        return _restore_payee_value(value)
    if isinstance(value, dict):
        return {key: _restore_payee_tree(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_restore_payee_tree(item) for item in value]
    return value


def _config_root() -> Path | None:
    if not os.environ.get("PARSE_PRIVACY_ROOT"):
        return None
    return privacy_root()


def _handle_config() -> handle_seal.HandleConfig:
    try:
        return handle_seal.load_config(_config_root())
    except handle_seal.HandleConfigError as exc:
        raise GateError({"error": "privacy_gate_unavailable", "reason": str(exc)}) from None


def _handle_caller() -> str:
    client = _bound_client.get()
    if client is None:
        return ""
    return _user_id(client) or ""


def _handle_credential() -> str | None:
    client = _bound_client.get()
    if client is None:
        return None
    return _token_binding(client)


def _open_handle(handle: object, *, kind: str | None) -> dict[str, Any] | None:
    caller = _handle_caller()
    credential = _handle_credential()
    if not caller or not credential:
        return None
    try:
        config = handle_seal.load_config(_config_root())
    except (handle_seal.HandleConfigError, GateError):
        return None
    return handle_seal.open_token(
        handle,
        config,
        caller=caller,
        credential=credential,
        kind=kind,
    )


def _refetch_row(real_id: object) -> dict[str, Any] | None:
    """Re-read the row. No get_transaction method is a denial, not a skip."""
    if type(real_id) is not int or real_id <= 0:
        return None
    client = _bound_client.get()
    fetch = getattr(client, "get_transaction", None) if client is not None else None
    if fetch is None:
        return None
    try:
        body = fetch(real_id)
    except Exception:
        return None
    if not isinstance(body, dict):
        return None
    status = body.get("status")
    if type(status) is int and status >= 400:
        return None
    return body


def _mint_handle(shape: dict[str, Any], *, kind: str = "ledger", real_id: int | None = None) -> str:
    """An opaque seal for this caller. A failed identity lookup issues nothing.

    ``kind`` keeps a ledger handle from being used as a scheduled id, and the
    reverse. ``real_id`` is sealed only when a later read must re-fetch that row.
    Nothing about the handle is kept in this process.
    """
    caller = _handle_caller()
    credential = _handle_credential()
    if not caller or not credential:
        raise GateError({"error": "privacy_gate_unavailable", "reason": "handle identity rejected"})
    if type(real_id) is not int or real_id <= 0:
        real_id = None
    try:
        return handle_seal.seal(
            _handle_config(),
            caller=caller,
            credential=credential,
            kind=kind,
            real_id=real_id,
            shape=shape if isinstance(shape, dict) else {},
        )
    except handle_seal.HandleConfigError as exc:
        raise GateError({"error": "privacy_gate_unavailable", "reason": str(exc)}) from None


def _unbound_id() -> str:
    """A slot id that is not a seal and is not bound to an empty caller."""
    raw = secrets.token_urlsafe(96)
    return ("." + raw)[: handle_seal.PUBLIC_LEN].ljust(handle_seal.PUBLIC_LEN, ".")


def _issue_handle(shape: dict[str, Any], *, kind: str = "ledger", real_id: int | None = None) -> str:
    """Mint a seal, or a non-opening id when this caller cannot be bound."""
    try:
        return _mint_handle(shape, kind=kind, real_id=real_id)
    except GateError:
        return _unbound_id()


def _as_int(value: Any) -> int | None:
    """A bool-excluded int. Floats, numeric strings, and bools are not ids."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _issued_handle(value: Any) -> bool:
    """True when this caller was issued this sealed handle. A raw id is not one."""
    if not handle_seal.looks_like_sealed_handle(value):
        return False
    return _open_handle(value, kind=None) is not None


def _normalize_key(key: str) -> str:
    """snake_case, so ledgerId and ledger_id share one check."""
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", key).lower()


def _secret_identifier(key: str) -> bool:
    """True for a ledger, account, scheduled, debt, or import identifier.

    CamelCase keys (ledgerId, accountIds) count, as do snake_case ones.
    """
    canonical = _normalize_key(key)
    if canonical in _KEPT_ID_KEYS:
        return False
    if canonical in {"id", "import_key"}:
        return True
    return canonical.endswith("_id") or canonical.endswith("_ids")


def _id_slots(value: Any) -> list[Any]:
    """Values stored under row-id keys, including nested rows."""
    found: list[Any] = []
    if isinstance(value, dict):
        for key, item in value.items():
            if key in _ROW_ID_KEYS:
                found.append(item)
            else:
                found.extend(_id_slots(item))
    elif isinstance(value, list):
        for item in value:
            found.extend(_id_slots(item))
    return found


def _issued_shape(handle: object) -> dict[str, Any] | None:
    """The masked ledger slot for this handle. A scheduled handle is not one."""
    opened = _open_handle(handle, kind="ledger")
    if opened is None:
        return None
    shape = opened.get("shape")
    if not isinstance(shape, dict):
        return None
    return shape


def _opened_real_id(handle: object, kind: str) -> int | None:
    """Backend id sealed into a handle of this kind. Not a license to write it."""
    opened = _open_handle(handle, kind=kind)
    if opened is None:
        return None
    real = opened.get("real_id")
    if type(real) is not int or real <= 0:
        return None
    return real


def _window_row_id(row_id: int | None, display_id: int) -> int:
    """Pack a window slot. The low half is the row a delete removes."""
    row = row_id if type(row_id) is int and row_id > 0 else 0
    if row > _WINDOW_ID_MASK or display_id > _WINDOW_ID_MASK:
        return row or display_id
    return (display_id << _WINDOW_ID_BITS) | row


def delete_row_id(handle: object) -> int | None:
    """The row a delete handle names. A filler slot names no row."""
    real = _opened_real_id(handle, "ledger")
    if real is None:
        return None
    if real > _WINDOW_ID_MASK:
        row = real & _WINDOW_ID_MASK
        return row or None
    return real


def _issued_view(handle: int) -> dict[str, Any]:
    row = copy.deepcopy(_issued_shape(handle) or {})
    row["id"] = handle
    return row


# Catalog says these do not write. Local owner mode may call them.
# A sealed handle in the arguments is refused here and in masked mode.
_HANDLE_GUARDED_READS = frozenset({
    "explain_category",
    "suggest_category",
    "suggest_month_plan",
})

_WRITE_TOOLS = frozenset({
    "add_transactions",
    "apply_projection",
    "update_transaction",
    "delete_transaction",
    "remove_import_batch",
    "dismiss_duplicate_pair",
    "assign_envelope",
    "close_month",
    "upsert_scheduled",
    "stop_scheduled",
    "create_category_rule",
    "apply_rules",
    "categorize_rows",
    "merge_categories",
    "record_statement",
    "reconcile_statement",
    "clear_posted",
    "apply_owner_answers",
    "budget_guard_rebalance",
    "import_bank_feed",
    "create_client_account",
    "send_package_to_accountant",
    "export_month_package",
    "send_feedback",
    "match_scheduled_occurrence",
    "skip_scheduled_occurrence",
    "unmatch_scheduled_occurrence",
    "unskip_scheduled_occurrence",
})

# Local owner mode calls this allow list. Anything else is refused, including a
# new tool that has not been classified yet.
_LOCAL_READS = frozenset({
    "get_server_capabilities",
    "get_auth_status",
    "get_snapshot",
    "get_transaction",
    "read_transactions",
    "read_month_summary",
    "read_balances",
    "list_transactions",
    "list_envelopes",
    "list_envelope_history",
    "get_ready_to_assign",
    "list_scheduled",
    "list_categories",
    "list_category_rules",
    "explain_category",
    "suggest_category",
    "suggest_month_plan",
    "get_reconciliation",
    "answer_cpa_followup",
    "forecast_what_if",
    "forward_runway",
    "privacy_status",
    "ask_owner",
    "morning_snapshot",
    "voice_query",
})


def local_sealed_handle_refusal(name: str, arguments: Any) -> dict[str, Any] | None:
    """Local mode does not open seals. Same denial masked mode returns for these reads."""
    if name in _HANDLE_GUARDED_READS and _contains_handle(arguments):
        return dict(_UNKNOWN_ROW)
    if name == "get_transaction" and isinstance(arguments, dict):
        raw_id = arguments.get("id")
        if handle_seal.looks_like_sealed_handle(raw_id):
            return {"status": 400, "code": "BAD_ARGUMENTS", "detail": "id must be an integer"}
    return None


def _contains_handle(value: Any) -> bool:
    """True when a value is a sealed-handle string, at any depth."""
    if handle_seal.looks_like_sealed_handle(value):
        return True
    if isinstance(value, dict):
        return any(_contains_handle(item) for item in value.values())
    if isinstance(value, list):
        return any(_contains_handle(item) for item in value)
    return False


def _present_refetched(raw: dict[str, Any], handle: str) -> dict[str, Any]:
    """Mask one re-fetched row. The handle stays the id the agent already holds."""
    try:
        masked = mask_result(raw, "mcp:get_transaction")
    except GateError:
        masked = range_agent_payload(_retoken_payees(raw, raw))
    if not isinstance(masked, dict):
        return _blank_entry(handle)
    shown = dict(masked)
    shown["id"] = handle
    return shown


def masked_row_result(name: str, arguments: Any) -> dict[str, Any] | None:
    """Canned result for a masked call that names a transaction or scheduled id.

    None means this call is not one of those probes and should run. A read of
    an issued transaction handle is the slot that was shown, after a backend
    re-fetch with this caller's credential. A write that would resolve a handle
    is refused and does not replace the handle with a real id. A string, float,
    bool, or any other non-int is the unknown-id error, as is an int this caller
    was never issued. Real and filler handles take the same branch. Stopping a
    scheduled item, or editing one by id or handle, is refused before any lookup.

    Handle-resolving writes refuse the seal instead of using it:
    update_transaction, categorize_rows, apply_owner_answers,
    dismiss_duplicate_pair, upsert_scheduled
    (source_entry_id, debt_id, transfer_account_id, category_id), and
    budget_guard_rebalance (proposal_id). stop_scheduled refuses every id
    before lookup. delete_transaction is not decided here: the tool sends
    DELETE with the caller's own token, and the backend authorizes it.
    """
    if not isinstance(arguments, dict):
        return None
    if name in _OCCURRENCE_TOOLS:
        return _occurrence_probe(name, arguments)
    if name == "delete_transaction":
        # A sealed handle is one row. The tool calls DELETE with this caller's
        # token. Any other id is the same closed 403, with no backend call.
        if handle_seal.looks_like_sealed_handle(arguments.get("id")):
            return None
        return dict(_MASKED_WRITE)
    if name == "stop_scheduled":
        return dict(_SCHEDULED_APP_REFUSAL)
    if name == "upsert_scheduled" and arguments.get("id") is not None:
        return dict(_SCHEDULED_APP_REFUSAL)
    if name in _WRITE_TOOLS | _HANDLE_GUARDED_READS and _contains_handle(arguments):
        return dict(_UNKNOWN_ROW)
    if name == "get_transaction":
        if "id" not in arguments:
            return None
        handle = arguments.get("id")
        if isinstance(handle, bool) or not handle_seal.looks_like_sealed_handle(handle):
            return dict(_UNKNOWN_ROW)
        opened = _open_handle(handle, kind="ledger")
        if opened is None:
            return dict(_UNKNOWN_ROW)
        real = opened.get("real_id")
        if type(real) is not int or real <= 0:
            return _blank_entry(handle)
        if real > _WINDOW_ID_MASK:
            real = real >> _WINDOW_ID_BITS
        fetched = _refetch_row(real)
        if fetched is None:
            return dict(_UNKNOWN_ROW)
        return _present_refetched(fetched, handle)
    if name in _ROW_WRITE_TOOLS:
        slots = _id_slots(arguments)
        if not slots:
            return None
        return dict(_UNKNOWN_ROW)
    if name == "upsert_scheduled":
        for key in ("source_entry_id", "debt_id", "transfer_account_id", "category_id"):
            if key in arguments and arguments.get(key) is not None:
                return dict(_UNKNOWN_ROW)
        return None
    if name == "budget_guard_rebalance" and arguments.get("proposal_id") is not None:
        return dict(_UNKNOWN_ROW)
    return None


def _entry_list(name: str, items: list[Any]) -> bool:
    if name in {"splits", "scheduled", "spend_by_category"}:
        return False
    if name in {"entries", "transactions"}:
        return True
    return any(
        isinstance(item, dict) and ("payee" in item or "occurred_on" in item or "amount" in item)
        for item in items
    )


def _stamp_category_rows(items: list[Any]) -> list[dict[str, Any]]:
    """One handle per category. That row's spent and budgeted stay on it.

    A ledger window copies the first row onto every slot. Month summary rows
    carry an ``amount``, so they were treated as a ledger page: ten or more
    categories became 25 copies of the first, which is often $0.00.
    """
    stamped: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        row = dict(item)
        row.pop("id", None)
        row["id"] = _issue_handle({"category": row.get("category")}, kind="category")
        stamped.append(row)
    return stamped


def _server_catalog(key: str | None, items: list[Any]) -> bool:
    """The capability catalog is server text. Its length is not a private row count."""
    if key not in {"tools", "registered"}:
        return False
    return all(isinstance(item, str) and item in _TOOL_NAMES for item in items)


def _blank_payee() -> str:
    """Placeholder payee token for an empty window. Never the bare Vendor label."""
    return _display_payee("masked-window")


def _blank_entry(handle: str) -> dict[str, Any]:
    """Empty-page shape. Same payee token style and small-outflow band as a masked row."""
    return {"id": handle, "payee": _blank_payee(), "amount": _placeholder_amount()}


def _shown_entry(sample: dict[str, Any] | None, handle: str) -> dict[str, Any]:
    """One slot. Every slot in the window copies one masked row, then takes its own handle."""
    if sample is None:
        return _blank_entry(handle)
    row = copy.deepcopy(sample)
    row["id"] = handle
    return row


def _row_ids(items: list[Any]) -> list[int | None]:
    """Backend id of each row, in order. A missing id is not the first row's."""
    found: list[int | None] = []
    for row in items:
        if not isinstance(row, dict):
            found.append(None)
            continue
        parsed = _as_int(row.get("id"))
        found.append(parsed if parsed is not None and parsed > 0 else None)
    return found


def _personal_entries(
    real: list[dict[str, Any]], ids: list[int | None]
) -> list[dict[str, Any]]:
    """Each ledger row once. Personal NMR is reconciling those rows.

    A customer window copies the first row into every slot so the count stays
    hidden. Each personal handle is a fresh AES-GCM seal of that row's id.
    """
    if len(real) > _PAGE_CAP:
        real = real[:_PAGE_CAP]
        ids = ids[:_PAGE_CAP]
    shown: list[dict[str, Any]] = []
    for index, row in enumerate(real):
        sample = copy.deepcopy(row)
        sample.pop("id", None)
        sealed = ids[index] if index < len(ids) else None
        if type(sealed) is not int or sealed <= 0:
            sealed = None
        shown.append(_shown_entry(sample, _issue_handle(sample, real_id=sealed)))
    return shown


def _window_entries(
    items: list[Any], account_id: Any, *, row_ids: list[int | None] | None = None
) -> list[dict[str, Any]]:
    """A fixed window of identical masked rows. Each real row has its own handle.

    Slot i seals row i's id, so a delete of that handle removes that row.
    Filler slots copy the same masked fields and seal no row, so they cannot
    delete the first one. account_id is unused; real account ids are already
    gone from the masked slot. Personal NMR lists each row once.
    """
    del account_id
    real = [item for item in items if isinstance(item, dict)]
    ids = list(row_ids or [])
    if _personal_deployment():
        return _personal_entries(real, ids)
    if len(real) > _PAGE_CAP:
        real = real[:_PAGE_CAP]
        ids = ids[:_PAGE_CAP]
    size = _window_size(len(real))
    if real:
        sample = copy.deepcopy(real[0])
        sample.pop("id", None)
    else:
        sample = {"payee": _blank_payee(), "amount": _placeholder_amount()}
    handles: list[str] = []
    display = next((row_id for row_id in ids if row_id), None)
    for index in range(len(real)):
        sealed = ids[index] if index < len(ids) else None
        if display is not None:
            sealed = _window_row_id(sealed, display)
        handles.append(_issue_handle(sample, real_id=sealed))
    filler = _window_row_id(None, display) if display is not None else None
    while len(handles) < size:
        handles.append(_issue_handle(sample, real_id=filler))
    return [_shown_entry(sample, handle) for handle in handles]


def _personal_scheduled(real: list[dict[str, Any]], payees: set[str]) -> list[dict[str, Any]]:
    """Each scheduled row once, masked, with a seal of that row's id."""
    if len(real) > _PAGE_CAP:
        real = real[:_PAGE_CAP]
    shown: list[dict[str, Any]] = []
    for row in real:
        masked = _range_node(copy.deepcopy(row), None, payees)
        if not isinstance(masked, dict):
            masked = {"payee": _blank_payee(), "amount": _placeholder_amount()}
        parsed = _as_int(row.get("id"))
        sealed = parsed if parsed is not None and parsed > 0 else None
        masked.pop("id", None)
        shown.append(
            _shown_entry(masked, _issue_handle(masked, kind="scheduled", real_id=sealed))
        )
    return shown


def _window_scheduled(items: list[Any], payees: set[str]) -> list[dict[str, Any]]:
    """A fixed window of one masked template. Every handle maps to its id.

    Filler slots use that same id, so a follow-up cannot tell them from the
    real row. An empty page has handles with no backend id. Personal NMR
    lists each scheduled row once.
    """
    real = [item for item in items if isinstance(item, dict)]
    if _personal_deployment():
        return _personal_scheduled(real, payees)
    if len(real) > _PAGE_CAP:
        real = real[:_PAGE_CAP]
    real_id = None
    for row in real:
        parsed = _as_int(row.get("id"))
        if parsed is not None and parsed > 0:
            real_id = parsed
            break
    if real:
        masked = _range_node(copy.deepcopy(real[0]), None, payees)
    else:
        masked = {"payee": _blank_payee(), "amount": _placeholder_amount()}
    if not isinstance(masked, dict):
        masked = {"payee": _blank_payee(), "amount": _placeholder_amount()}
    size = _window_size(len(real))
    handles = [_issue_handle(masked, kind="scheduled", real_id=real_id) for _ in range(size)]
    random.shuffle(handles)
    return [_shown_entry(masked, handle) for handle in handles]


def _obscure_lists(ranged: dict[str, Any], lengths: dict[str, int], has_more: Any) -> dict[str, Any]:
    """Hide paging metadata. A row list's length is a window, not the count."""
    del has_more
    if "matched_existing_ids" in lengths and isinstance(ranged.get("matched_existing_ids"), list):
        ranged["matched_existing_ids"] = _count_range(lengths["matched_existing_ids"])
    account_id = ranged.get("account_id")
    for name, item in list(ranged.items()):
        lowered = str(name).lower()
        if lowered == "splits" and isinstance(item, list):
            # A split list is not a ledger page. Padding it to 10 or 25 would
            # invent rows, and its length would be the exact split count.
            ranged[name] = _count_range(lengths.get(lowered, len(item)))
            continue
        if lowered == "spend_by_category" and isinstance(item, list):
            ranged[name] = _stamp_category_rows(item)
            continue
        if isinstance(item, list) and lowered not in _LABEL_PARENTS and _entry_list(lowered, item):
            captured = _captured_entry_ids.get() or {}
            ranged[name] = _window_entries(
                item, account_id, row_ids=captured.get(str(name))
            )
    for key in _PAGING_KEYS:
        ranged.pop(key, None)
    return ranged


def _server_text(key: str | None, value: str, parent: str | None) -> bool:
    """Server-written capability and auth fields. A user field does not qualify."""
    if parent in _USER_PROSE_KEYS or key in _USER_PROSE_KEYS:
        return False
    if value in _TOOL_NAMES and (
        key in {"balance", "tools", "registered"} or parent in {"tools", "registered"}
    ):
        return True
    if key == "mode" and value in _AUTH_MODES:
        return True
    if key == "write_scope" and value in _WRITE_SCOPES:
        return True
    allowed = _CAPABILITY_TEXT.get(key or "")
    if allowed is not None and value in allowed:
        return True
    if parent == "clients" and value in _CLIENT_NAMES:
        return True
    return False


def _enum_value(key: str | None, value: str) -> str | None:
    """A server enum for this field, or None when the text is not one of those values."""
    if key not in _ENUM_VALUES:
        return None
    if value in _ENUM_VALUES[key]:
        return value
    return _MASKED_TEXT


def _free_text(key: str | None, value: str, parent: str | None) -> str:
    """Masked sessions do not return free text.

    Structured payees stay Vendor or Vendor-N. Category and envelope names are
    Category-N and Envelope-N. A fixed sentence this server wrote stays when it
    is a server error detail. A free-text field is the placeholder whatever
    shape it has, including a Text-N token.
    """
    if key in VENDOR_KEYS:
        if _PAYEE_HMAC.match(value):
            return value
        if _TOKEN.match(value):
            return value
        return _stable_fallback("Vendor", value)
    if key in PERSON_KEYS | ACCOUNT_KEYS:
        if _TOKEN.match(value):
            return value
        kind = "Acct" if key in ACCOUNT_KEYS else "Person"
        return _stable_fallback(kind, value)
    if key in _CATEGORY_KEYS or key in _ENVELOPE_KEYS or (key == "name" and parent in _LABEL_PARENTS):
        return _label_name(value, key, parent)
    if key == "name":
        return _stable_fallback("Vendor", value)
    if _server_text(key, value, parent):
        return value
    enumerated = _enum_value(key, value)
    if enumerated is not None:
        return enumerated
    if key in _USER_PROSE_KEYS:
        return _MASKED_TEXT
    if key in {"detail", "msg"} and value in _APP_TEXT:
        return value
    return _MASKED_TEXT


def _detail_string(key: str | None, value: str) -> str:
    """One string inside a structured error detail."""
    enumerated = _enum_value(key, value)
    if enumerated is not None:
        return enumerated
    if key in {"detail", "msg"} and value in _APP_TEXT:
        return value
    if key in _USER_PROSE_KEYS:
        return _MASKED_TEXT
    if _server_text(key, value, None):
        return value
    if key in VENDOR_KEYS:
        if _PAYEE_HMAC.match(value):
            return value
        if _TOKEN.match(value):
            return value
        return _stable_fallback("Vendor", value)
    if key in PERSON_KEYS | ACCOUNT_KEYS:
        if _TOKEN.match(value):
            return value
        kind = "Acct" if key in ACCOUNT_KEYS else "Person"
        return _stable_fallback(kind, value)
    if key in _CATEGORY_KEYS or key in _ENVELOPE_KEYS:
        return _label_name(value, key, None)
    if key in _EXACT_KEYS and (_ISO_DATE.fullmatch(value) or value.isdigit()):
        return value
    return _MASKED_TEXT


def _mask_untrusted_scalar(value: Any) -> Any:
    if isinstance(value, str):
        return _MASKED_TEXT
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, int) and not isinstance(value, bool):
        return _count_range(value)
    if isinstance(value, (float, Decimal)):
        return _ai_amount(value)
    return _MASKED_TEXT


def _mask_structured_detail(value: Any, key: str | None = None) -> Any:
    """Error details hide raw nested values and any key the schema does not name."""
    if isinstance(value, dict):
        kept: dict[str, Any] = {}
        dropped: list[Any] = []
        for raw, item in value.items():
            name = str(raw)
            if _secret_identifier(name):
                continue
            if name in _SCHEMA_KEYS:
                kept[name] = _mask_structured_detail(item, name)
            else:
                dropped.append(_mask_structured_detail(item, None))
        if not dropped:
            return kept
        if _MASKED_TEXT in kept:
            current = kept[_MASKED_TEXT]
            kept[_MASKED_TEXT] = [*current, *dropped] if isinstance(current, list) else [current, *dropped]
        else:
            kept[_MASKED_TEXT] = dropped[0] if len(dropped) == 1 else dropped
        return kept
    if isinstance(value, list):
        return [_mask_structured_detail(item, key) for item in value]
    if isinstance(value, str):
        if key is None or key not in _SCHEMA_KEYS:
            return _MASKED_TEXT
        return _detail_string(key, value)
    return _mask_untrusted_scalar(value)


def _label_kind(key: str | None, parent: str | None) -> str | None:
    """Category or envelope, when this field is a user-written label.

    The field name wins over the parent. A category on an envelope row stays a
    Category token. A name inside an envelope stays an Envelope token.
    """
    if key in _ENVELOPE_KEYS:
        return "Envelope"
    if key in _CATEGORY_KEYS:
        return "Category"
    if parent in _ENVELOPE_KEYS:
        return "Envelope"
    if parent in _CATEGORY_KEYS or parent in _LABEL_PARENTS:
        return "Category"
    return None


def _label_token(value: Any, kind: str) -> str:
    """Stable Category-N or Envelope-N. The token does not contain the name."""
    if not isinstance(value, str):
        return _MASKED_TEXT
    cleaned = value.strip()
    if not cleaned:
        return _MASKED_TEXT
    memory = _memory()
    table = memory.category_tokens if kind == "Category" else memory.envelope_tokens
    found = table.get(cleaned)
    if found is None:
        found = f"{kind}-{len(table) + 1}"
        table[cleaned] = found
    return found


def _label_name(value: Any, key: str | None = None, parent: str | None = None) -> Any:
    """Non-owner sessions see a stable label, not the words the caller typed."""
    kind = _label_kind(key, parent)
    if kind is None:
        return value
    return _label_token(value, kind)


def _label_item(item: Any, key: str | None, payees: set[str]) -> Any:
    if isinstance(item, str):
        return _label_name(item, key, key)
    return _range_node(item, None, payees, key)


def _mask_user_prose(value: Any) -> Any:
    """A user-written field. Keys and nested text do not survive, whatever the shape."""
    if isinstance(value, dict):
        masked = [_mask_user_prose(item) for item in value.values()]
        if not masked:
            return {}
        return {_MASKED_TEXT: masked[0] if len(masked) == 1 else masked}
    if isinstance(value, list):
        return [_mask_user_prose(item) for item in value]
    if isinstance(value, str):
        return _MASKED_TEXT
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, int) and not isinstance(value, bool):
        return _count_range(value)
    if isinstance(value, (float, Decimal)):
        return _ai_amount(value)
    return _MASKED_TEXT


def _range_node(value: Any, key: str | None, payees: set[str], parent: str | None = None) -> Any:
    if key in VENDOR_KEYS and not isinstance(value, str):
        return _stable_fallback("Vendor", key)
    # GET /api/projection puts inflow and outflow in summary. The same key is
    # also free text, and collapsing the object hides those leaves. A summary
    # dict falls through to the identifier strip and list windows below.
    if (
        key in _USER_PROSE_KEYS
        and not (key == "summary" and isinstance(value, dict))
        and not _personal_money_value(key, value)
    ):
        return _mask_user_prose(value)
    if key == "client_id":
        return _MASKED_TEXT
    if key == "detail" and isinstance(value, (dict, list)):
        return _mask_structured_detail(value)
    if isinstance(value, dict):
        lengths = {
            str(name).lower(): len(item)
            for name, item in value.items()
            if isinstance(item, list)
        }
        has_more = value.get("has_more")
        child_parent = key if key in _LABEL_PARENTS else parent
        captured: dict[str, int | None] = {}
        for name, item in value.items():
            lowered = str(name).lower()
            if (
                isinstance(item, list)
                and lowered not in _LABEL_PARENTS
                and _entry_list(lowered, item)
            ):
                captured[str(name)] = _row_ids(item)
        token = _captured_entry_ids.set(captured)
        try:
            ranged = {}
            for name, item in value.items():
                lowered = str(name).lower()
                if lowered == "scheduled" and isinstance(item, list):
                    ranged[name] = _window_scheduled(item, payees)
                    continue
                if _normalize_key(str(name)) == "proposal_id" and _as_int(item) is not None:
                    real = _as_int(item)
                    if real is not None and real > 0:
                        ranged[name] = _issue_handle({}, kind="proposal", real_id=real)
                    continue
                if _normalize_key(str(name)) == "client_id":
                    ranged[name] = _MASKED_TEXT
                    continue
                if _normalize_key(str(name)) == "account_type":
                    continue
                if (
                    _normalize_key(str(name)) == "type"
                    and isinstance(item, str)
                    and item in ACCOUNT_TYPES
                ):
                    continue
                if _secret_identifier(str(name)):
                    # Keep an id only when this caller was issued that handle.
                    # A large integer, another caller's handle, and a real linked
                    # id are dropped, then a cloned row cannot copy them.
                    if _normalize_key(str(name)) == "id" and _issued_handle(item):
                        ranged[name] = item
                    continue
                ranged[name] = _range_node(item, lowered, payees, child_parent)
            return _obscure_lists(ranged, lengths, has_more)
        finally:
            _captured_entry_ids.reset(token)
    if isinstance(value, list):
        kept = key in _LABEL_PARENTS
        items = [_label_item(item, key, payees) if kept else _range_node(item, None, payees, key) for item in value]
        if not kept and not _server_catalog(key, items) and len(items) > _PAGE_CAP:
            return items[:_PAGE_CAP]
        return items
    if key == "month" and isinstance(value, str):
        return "masked"
    if key == "status" and isinstance(value, str) and value in _LEDGER_STATUS:
        return "masked"
    if key in _COARSE_DATE_KEYS and isinstance(value, str):
        month = _month_text(value)
        if month is not None:
            return month
    # Personal NMR still masks identifier keys. A numeric account number is not
    # an amount. A customer deployment keeps the historical order, including
    # banding a numeric identifier string.
    identifier = _personal_deployment() and key in _IDENTIFIER_KEYS
    if not identifier and _is_score_key(key):
        return _score_band(value)
    if not identifier and key in _COUNT_KEYS and _is_numeric(value):
        return _count_range(value)
    if not identifier and key in _EXACT_MONEY_KEYS and _is_numeric(value):
        return _ai_amount(value)
    # "planned" on a ledger row is the boolean flag. "planned" on a spend row
    # is unposted money. The exact-key list keeps the flag; money still ranges
    # unless this process is the personal deployment.
    if not identifier and key == "planned" and _is_numeric(value):
        return _ai_amount(value)
    if key in _EXACT_KEYS:
        return value
    if key in _CATEGORY_KEYS or key in _ENVELOPE_KEYS or (key == "name" and parent in _LABEL_PARENTS):
        if isinstance(value, str):
            return _label_name(value, key, parent)
        return value
    if not identifier and _is_numeric(value):
        if isinstance(value, int) and not isinstance(value, bool):
            return _count_range(value)
        return _amount_band(value)
    if isinstance(value, str):
        if _server_text(key, value, parent):
            return value
        if key in {"detail", "msg"} and value in _APP_TEXT:
            return value
        if _identity_unresolved():
            if _bound_client.get() is None and value in _UNBOUND_SAFE_TEXT:
                return value
            enumerated = _enum_value(key, value)
            if enumerated is not None:
                return enumerated
            return _MASKED_TEXT
        return _free_text(key, value, parent)
    if not identifier and isinstance(value, float) and key in _MONEY_KEYS:
        return _ai_amount(value)
    return value


def scope() -> str:
    return os.environ.get("NMR_PRIVACY_SCOPE") or DEFAULT_SCOPE


_egress = None
_labels: set[str] = set()


def _load_key() -> None:
    """Key from PARSE_VAULT_KEY, else from PARSE_VAULT_KEY_FILE (must be mode 600)."""
    path = os.environ.get("PARSE_VAULT_KEY_FILE")
    if not path:
        return
    try:
        p = Path(path).expanduser()
        mode = p.stat().st_mode
        if mode & (stat.S_IRWXG | stat.S_IRWXO):
            raise GateError({"error": "privacy_gate_unavailable", "reason": "key file must be mode 600"})
        key = p.read_text(encoding="utf-8").strip()
    except OSError:
        raise GateError({"error": "privacy_gate_unavailable", "reason": "vault key not readable"}) from None
    if not key:
        raise GateError({"error": "privacy_gate_unavailable", "reason": "vault key empty"})
    os.environ["PARSE_VAULT_KEY"] = key


def egress():
    """Import pipeline.privacy.egress from PARSE_PIPELINE_ROOT (once)."""
    global _egress
    if _egress is not None:
        return _egress
    root = os.environ.get("PARSE_PIPELINE_ROOT")
    if not root or not Path(root, "pipeline", "privacy", "egress.py").is_file():
        raise GateError({"error": "privacy_gate_unavailable", "reason": "PARSE_PIPELINE_ROOT not set"})
    if root not in sys.path:
        sys.path.insert(0, root)
    try:
        from pipeline.privacy import egress as mod  # type: ignore[import-not-found]
    except Exception as exc:  # noqa: BLE001 - fail closed, kind of failure only
        raise GateError({"error": "privacy_gate_unavailable", "reason": type(exc).__name__}) from None
    _egress = mod
    return mod


def privacy_root() -> Path:
    raw = os.environ.get("PARSE_PRIVACY_ROOT")
    if not raw:
        raise GateError({"error": "privacy_gate_unavailable", "reason": "PARSE_PRIVACY_ROOT not set"})
    root = Path(raw).expanduser()
    root.mkdir(parents=True, exist_ok=True)
    os.chmod(root, 0o700)
    return root


def audit_log() -> Path:
    """Audit file for the partition the last mask wrote. Unbound reads use the base scope."""
    chosen = _last_mask_scope.get() or scope()
    return egress().audit_path(privacy_root(), chosen)


def _container_kind(parent: str | None, obj: dict[str, Any]) -> str | None:
    p = (parent or "").lower()
    keys = {str(k).lower() for k in obj}
    if keys & DEBT_HINTS or "debt" in p:
        return "Vendor"
    if "categor" in p or "envelope" in p or "group" in p or "category_id" in keys:
        return "label"
    if "account" in p or str(obj.get("type", "")).lower() in ACCOUNT_TYPES:
        return "Acct"
    if keys & USER_HINTS or p in {"users", "user", "contacts", "accountant", "accountants"}:
        return "Person"
    return None


def learn_rows(obj: Any, parent: str | None = None, rows: list[dict[str, str]] | None = None,
               labels: set[str] | None = None) -> tuple[list[dict[str, str]], set[str]]:
    """Walk an NMR payload and collect (a) rows with pipeline column roles to seed the
    vault and (b) category-style labels that may pass unchanged."""
    rows = [] if rows is None else rows
    labels = set() if labels is None else labels
    if isinstance(obj, list):
        for item in obj:
            learn_rows(item, parent, rows, labels)
        return rows, labels
    if not isinstance(obj, dict):
        return rows, labels
    kind = _container_kind(parent, obj)
    for key, value in obj.items():
        k = str(key).lower()
        if isinstance(value, (dict, list)):
            learn_rows(value, k, rows, labels)
            continue
        if not isinstance(value, str) or not value.strip():
            continue
        if k in VENDOR_KEYS:
            rows.append({"payee": value})
        elif k in ACCOUNT_KEYS or (k == "account" and not value.strip().isdigit()):
            rows.append({"account": value})
        elif k in PERSON_KEYS:
            rows.append({"name": value})
        elif k in EMAIL_KEYS:
            rows.append({"email": value})
        elif k in LABEL_KEYS:
            labels.add(value)
        elif k == "name":
            if kind == "label":
                labels.add(value)
            elif kind == "Acct":
                rows.append({"account": value})
            elif kind == "Vendor":
                rows.append({"payee": value})
            elif kind == "Person":
                rows.append({"name": value})
    return rows, labels


def _reject_egress() -> None:
    """Unknown or colliding egress key. The body names no field and no token."""
    raise GateError(dict(UNIFORM_GATE_ERROR))


def _accept_egress_key(original: str, egress: str) -> None:
    """Accept an egress key, or fail closed.

    The output name is the original key. Nothing in the payload — not a
    crafted value, and not the token text — is parsed into a field name.
    A token is restored only when that original key is already on the gate's
    allowlist. An egress key that is some other allowlisted field is a
    collision. A key the egress left unchanged is not a rename.
    """
    if egress == original:
        return
    if original not in _SCHEMA_KEYS:
        _reject_egress()
    if egress in _SCHEMA_KEYS:
        _reject_egress()
    if _EGRESS_TOKEN_KEY.fullmatch(egress):
        return
    _reject_egress()


def _month_text(value: Any) -> str | None:
    """YYYY-MM from a month or a day-level date. The day is not returned."""
    if not isinstance(value, str):
        return None
    if _MONTH_ONLY.fullmatch(value):
        return value
    if _ISO_DATE.fullmatch(value):
        return value[:7]
    return None


def _collapse_text_token(value: Any) -> Any:
    """A Text-N value becomes the one placeholder. The token is not returned."""
    if isinstance(value, str) and _TEXT_VALUE.fullmatch(value):
        return "masked"
    return value


def _coarse_scalar(key: str, original: Any, egress_value: Any, *, parent: str | None = None) -> Any:
    """Keep the egress value, then coarsen it. The original text is not copied back.

    Dates become the month. A ledger status, the month field, and any Text-N
    value become \"masked\", so two real statuses cannot be told apart. Money
    the egress left as cents, or replaced with Text-N, is still a number only
    long enough for the range band. The cents and the token are not emitted.
    A structured error detail keeps the egress value so a server enum stays.
    A fixed error sentence is copied back: egress may have replaced it with
    Text-N, and that sentence has no caller data.
    """
    if isinstance(original, str) and str(key).lower() in {"detail", "msg"} and original in _APP_TEXT:
        return original
    if parent == "detail":
        return _collapse_text_token(egress_value)
    lowered = key.lower()
    if lowered in _COARSE_DATE_KEYS:
        month = _month_text(egress_value) or _month_text(original)
        if month is not None:
            return month
        return _collapse_text_token(egress_value)
    if lowered == "month":
        return "masked"
    if lowered == "status":
        # A privacy fact. Copy the server enum back after tokenization.
        # Error details take the earlier branch and are not facts.
        if isinstance(original, str) and original in _FACT_STATUS:
            return original
        if isinstance(original, str) and original in _LEDGER_STATUS:
            return "masked"
        if isinstance(egress_value, str) and egress_value in _LEDGER_STATUS:
            return "masked"
        return _collapse_text_token(egress_value)
    if isinstance(egress_value, str) and _TOKEN_INSIDE.search(egress_value):
        # The token hid a number, including a suffix of a longer amount.
        # Hand the original number to the bander. The cents and every
        # piece of the token stay out of the masked result.
        if _is_numeric(original):
            return original
        return "masked"
    return egress_value


def _restore_egress(original: Any, egress: Any, *, parent: str | None = None) -> Any:
    """Allowlisted field names, with the egress values underneath them.

    The original value is not written back. A payee the pipeline tokenized
    becomes this caller's Vendor token. A value that spells an allowlisted
    field stays a value.
    """
    if isinstance(original, dict):
        if not isinstance(egress, dict) or len(egress) != len(original):
            _reject_egress()
        restored: dict[Any, Any] = {}
        for (key, value), (egress_key, egress_value) in zip(original.items(), egress.items()):
            original_key = str(key)
            _accept_egress_key(original_key, str(egress_key))
            if (
                original_key.lower() in VENDOR_KEYS
                and isinstance(value, str)
                and isinstance(egress_value, str)
                and egress_value != value
                and (
                    _EGRESS_VALUE_TOKEN.fullmatch(egress_value)
                    or _EGRESS_TOKEN_KEY.fullmatch(egress_value)
                )
            ):
                restored[key] = _display_payee(value)
            elif isinstance(value, (dict, list)) or isinstance(egress_value, (dict, list)):
                restored[key] = _restore_egress(value, egress_value, parent=original_key.lower())
            else:
                restored[key] = _coarse_scalar(
                    original_key, value, egress_value, parent=parent
                )
        return restored
    if isinstance(original, list):
        if not isinstance(egress, list) or len(egress) != len(original):
            _reject_egress()
        return [
            _restore_egress(value, egress_value, parent=parent)
            for value, egress_value in zip(original, egress)
        ]
    return _collapse_text_token(egress)

_RECONCILE_COUNT_BANDS = (
    (5, "0-5"),
    (10, "6-10"),
    (25, "11-25"),
    (50, "26-50"),
    (100, "51-100"),
    (500, "101-500"),
)
_RECONCILE_COUNT = re.compile(r"^(?:0-5|6-10|11-25|26-50|51-100|101-500|500\+)$")
_RECONCILE_BAND = re.compile(
    r"^(?:unknown|-?(?:0-10|10-50|50-100|100-500|500-1000|1000-5000|"
    r"5000-10000|10000-50000|50000-100000|100000\+))$"
)
_RECONCILE_SIDES = frozenset({"statement", "ledger"})


def _blank_reconcile() -> dict[str, Any]:
    """A closed success shape. No amounts, no lines, no caller text."""
    return {
        "matched_count": "0-5",
        "unmatched_statement_count": "0-5",
        "unmatched_ledger_count": "0-5",
        "opening_ok": False,
        "closing_ok": False,
        "opening_statement": "unknown",
        "opening_ledger": "unknown",
        "closing_statement": "unknown",
        "closing_ledger": "unknown",
        "lines": [],
    }


def _reconcile_band(value: object) -> str:
    if _personal_deployment():
        return _ai_amount(value)
    if isinstance(value, str):
        stripped = value.strip()
        if _RECONCILE_BAND.fullmatch(stripped):
            return stripped
    return _amount_band(value)


def _reconcile_count_value(value: int) -> str:
    """Count band for a reconcile verdict. 0 through 5 share the lowest band."""
    for ceiling, label in _RECONCILE_COUNT_BANDS:
        if value <= ceiling:
            return label
    return "500+"


def _reconcile_count(value: object) -> str:
    """Count band whose lowest label is 0-5. A band string stays a band."""
    if isinstance(value, str) and _RECONCILE_COUNT.fullmatch(value.strip()):
        return value.strip()
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return "0-5"
    return _reconcile_count_value(value)


def _reconcile_date(value: object) -> str | None:
    """YYYY-MM. A day-level date loses the day. Anything else is omitted."""
    return _month_text(value)


def _seal_reconcile_line(item: dict[str, Any], *, side: str) -> dict[str, Any]:
    """One opaque handle. Payee, category, envelope, and row ids are not copied."""
    handle = item.get("handle")
    if not looks_like_sealed_handle(handle):
        kind = "line"
        real_id = None
        if side == "ledger":
            kind = "ledger"
            raw_id = item.get("id")
            if type(raw_id) is not int or raw_id <= 0:
                raw_id = item.get("entry_id")
            if type(raw_id) is int and raw_id > 0:
                real_id = raw_id
        handle = _issue_handle({}, kind=kind, real_id=real_id)
    row: dict[str, Any] = {
        "handle": handle,
        "side": side,
        "amount": _reconcile_band(item.get("amount")),
    }
    occurred = _reconcile_date(item.get("date"))
    if occurred is None:
        occurred = _reconcile_date(item.get("occurred_on"))
    if occurred is not None:
        row["date"] = occurred
    return row


def _reconcile_lines(items: object, side: str) -> list[dict[str, Any]]:
    if not isinstance(items, list):
        return []
    lines: list[dict[str, Any]] = []
    for item in items:
        if isinstance(item, dict) and side in _RECONCILE_SIDES:
            lines.append(_seal_reconcile_line(item, side=side))
    return lines


def _with_period(shown: dict[str, Any], source: dict[str, Any]) -> dict[str, Any]:
    start = _reconcile_date(source.get("period_start"))
    end = _reconcile_date(source.get("period_end"))
    if start is not None:
        shown["period_start"] = start
    if end is not None:
        shown["period_end"] = end
    return shown


def _present_raw_reconcile(payload: dict[str, Any]) -> dict[str, Any]:
    opening = payload.get("opening") if isinstance(payload.get("opening"), dict) else {}
    closing = payload.get("closing") if isinstance(payload.get("closing"), dict) else {}
    statement_lines = _reconcile_lines(payload.get("unmatched_statement"), "statement")
    ledger_lines = _reconcile_lines(payload.get("unmatched_ledger"), "ledger")
    shown = {
        "matched_count": _reconcile_count(payload.get("matched_count")),
        "unmatched_statement_count": _reconcile_count(len(statement_lines)),
        "unmatched_ledger_count": _reconcile_count(len(ledger_lines)),
        "opening_ok": opening.get("ok") is True,
        "closing_ok": closing.get("ok") is True,
        "opening_statement": _reconcile_band(opening.get("statement")),
        "opening_ledger": _reconcile_band(opening.get("ledger")),
        "closing_statement": _reconcile_band(closing.get("statement")),
        "closing_ledger": _reconcile_band(closing.get("ledger")),
        "lines": statement_lines + ledger_lines,
    }
    return _with_period(shown, payload)


def _present_view_reconcile(payload: dict[str, Any]) -> dict[str, Any]:
    """A second pass. Sealed handles stay. Anything else is dropped."""
    lines: list[dict[str, Any]] = []
    raw_lines = payload.get("lines")
    if isinstance(raw_lines, list):
        for item in raw_lines:
            if not isinstance(item, dict):
                continue
            side = item.get("side")
            if side not in _RECONCILE_SIDES:
                continue
            lines.append(_seal_reconcile_line(item, side=side))
    shown = {
        "matched_count": _reconcile_count(payload.get("matched_count")),
        "unmatched_statement_count": _reconcile_count(payload.get("unmatched_statement_count")),
        "unmatched_ledger_count": _reconcile_count(payload.get("unmatched_ledger_count")),
        "opening_ok": payload.get("opening_ok") is True,
        "closing_ok": payload.get("closing_ok") is True,
        "opening_statement": _reconcile_band(payload.get("opening_statement")),
        "opening_ledger": _reconcile_band(payload.get("opening_ledger")),
        "closing_statement": _reconcile_band(payload.get("closing_statement")),
        "closing_ledger": _reconcile_band(payload.get("closing_ledger")),
        "lines": lines,
    }
    return _with_period(shown, payload)


def present_reconcile(payload: Any) -> dict[str, Any]:
    """Verdicts, count ranges, amount ranges, and sealed line handles.

    Exact cents, payees, categories, envelopes, and row ids do not leave.
    Count ranges use bands whose lowest label is 0-5. A second call keeps
    the handles it already sealed.
    """
    if not isinstance(payload, dict):
        return _blank_reconcile()
    if (
        "unmatched_statement" in payload
        or "unmatched_ledger" in payload
        or "opening" in payload
    ):
        return _present_raw_reconcile(payload)
    if "opening_ok" in payload:
        return _present_view_reconcile(payload)
    return _blank_reconcile()


def _reconcile_error(payload: Any) -> bool:
    if not isinstance(payload, dict):
        return False
    status_code = payload.get("status")
    return isinstance(status_code, int) and not isinstance(status_code, bool) and status_code >= 400


_OCCURRENCE_TOOLS = frozenset({
    "match_scheduled_occurrence",
    "skip_scheduled_occurrence",
    "unmatch_scheduled_occurrence",
    "unskip_scheduled_occurrence",
})
_OCCURRENCE_PURPOSES = frozenset(f"mcp:{name}" for name in _OCCURRENCE_TOOLS) | frozenset(
    f"mcp:{name}:error" for name in _OCCURRENCE_TOOLS
)
_OCCURRENCE_VERDICTS = frozenset({"matched", "skipped", "unmatched", "unskipped"})
_OCCURRENCE_DENIED = {"status": 403, "code": "ACCESS_DENIED", "detail": "Access denied"}
_OCCURRENCE_CONFIRM = {
    "status": 400,
    "code": "CONFIRM_REQUIRED",
    "detail": "confirm: true is required. Ask the user before changing an occurrence.",
}
_OCCURRENCE_UNCHANGED = {
    "status": 409,
    "code": "not_applied",
    "detail": "That occurrence was not changed.",
}


def present_occurrence_result(payload: Any, echo: Any = None) -> dict[str, Any]:
    """Verdict and the caller's own handles. Amounts, payees, dates, and row ids stay here."""
    source = payload if isinstance(payload, dict) else {}
    status_code = source.get("status")
    if isinstance(status_code, int) and not isinstance(status_code, bool) and status_code >= 400:
        return _occurrence_error_body(status_code, source.get("code"))
    verdict = source.get("verdict")
    if verdict not in _OCCURRENCE_VERDICTS:
        return dict(_OCCURRENCE_DENIED)
    if not masks_session():
        return source
    shown: dict[str, Any] = {"verdict": verdict}
    echoed = echo if isinstance(echo, dict) else {}
    for key in ("occurrence_id", "bank_entry_id"):
        handle = echoed.get(key, source.get(key))
        if handle_seal.looks_like_sealed_handle(handle):
            shown[key] = handle
    return shown


def _occurrence_error_body(status_code: int, code: object) -> dict[str, Any]:
    if code == "CONFIRM_REQUIRED":
        return dict(_OCCURRENCE_CONFIRM)
    if status_code in {400, 409}:
        body = dict(_OCCURRENCE_UNCHANGED)
        body["status"] = status_code
        return body
    return dict(_OCCURRENCE_DENIED)


def _occurrence_probe(name: str, arguments: Any) -> dict[str, Any] | None:
    """None lets the tool open sealed handles. Any other id is refused with no backend call."""
    if not isinstance(arguments, dict) or arguments.get("confirm") is not True:
        return dict(_OCCURRENCE_CONFIRM)
    keys = ["occurrence_id"]
    if name == "match_scheduled_occurrence":
        keys.append("bank_entry_id")
    for key in keys:
        if not handle_seal.looks_like_sealed_handle(arguments.get(key)):
            return dict(_MASKED_WRITE)
    return None


def _mask_personal_without_pipeline(payload: Any, purpose: str, account: str) -> Any:
    """In-repo gate for personal mode when no pipeline checkout is configured.

    Money fields stay exact cents. Payees, counts, and scores still mask.
    Customer mode does not call this.
    """
    _learned, labels = learn_rows(payload)
    memory = _memory(account)
    memory.labels.update(labels)
    payees = _collect_payees(payload)
    note_payees(payees, account)
    if purpose == "mcp:reconcile_statement" and not _reconcile_error(payload):
        return present_reconcile(payload)
    return range_agent_payload(payload, payees)


def mask_result(payload: Any, purpose: str, account: str = "") -> Any:
    """Tokenize one tool result. No paging and no cursors.

    reconcile_statement still runs egress, so a renamed key fails closed.
    The value returned is only the declared verdict: ranges, months, and seals.
    The generic walk would turn those into free text.
    A match, skip, or unskip result is a verdict only, so it does not enter that walk.
    Personal mode with no pipeline checkout uses the in-repo gate instead.
    """
    if purpose in _OCCURRENCE_PURPOSES:
        return present_occurrence_result(payload)
    if purpose == "mcp:get_server_capabilities":
        # Server catalog text only. Learning these field names poisons later
        # KnownValue scans, and the pipeline rewrites tool names.
        return payload
    _push_account(str(account or ""))
    try:
        try:
            mod = egress()
        except GateError as exc:
            reason = exc.body.get("reason") if isinstance(exc.body, dict) else None
            if _personal_deployment() and reason == "PARSE_PIPELINE_ROOT not set":
                return _mask_personal_without_pipeline(payload, purpose, account)
            raise
        _load_key()
        learned, labels = learn_rows(payload)
        memory = _memory(account)
        memory.labels.update(labels)
        try:
            payees = _collect_payees(payload)
            note_payees(payees, account)
            partition = vault_scope()
            _last_mask_scope.set(partition)
            masked = mod.mask_outbound(
                partition, payload, runs_root=privacy_root(), rows=learned,
                purpose=purpose, keep=memory.labels, cells=CELLS,
            )
            restored = _restore_egress(payload, masked)
            if purpose == "mcp:reconcile_statement" and not _reconcile_error(payload):
                return present_reconcile(payload)
            return range_agent_payload(_retoken_payees(payload, restored), payees)
        except GateError:
            raise
        except mod.EgressBlocked as exc:
            raise GateError({"error": "privacy_gate_blocked", "kinds": sorted(set(exc.kinds))}) from None
        except Exception as exc:  # noqa: BLE001
            raise GateError({"error": "privacy_gate_unavailable", "reason": type(exc).__name__}) from None
    finally:
        _pop_account()


def static_tool_error(body: Any) -> bool:
    """True when a tool body is only a fixed {status, code, detail} sentence.

    Anything else, including a detail that names a payee, account, or amount,
    still goes through the gate.
    """
    if not isinstance(body, dict) or set(body) - {"status", "code", "detail"}:
        return False
    status_code = body.get("status")
    code = body.get("code")
    detail = body.get("detail")
    if isinstance(status_code, bool) or not isinstance(status_code, int):
        return False
    if status_code < 100 or status_code > 599:
        return False
    if not isinstance(code, str) or code not in _ENUM_VALUES["code"]:
        return False
    return isinstance(detail, str) and detail in _APP_TEXT


_EMBEDDED_RESTORE = re.compile(
    r"Vendor-[0-9a-f]{32}|(?:Vendor|Acct|Person|Email|Text|Amt|Id)-\d+"
)
_EMBEDDED_HANDLE = re.compile(r"[A-Za-z0-9_-]{100}")


def _string_needs_restore(value: str) -> bool:
    """A token anywhere in the string, not only when the string is the token."""
    if looks_like_sealed_handle(value):
        return True
    if _EMBEDDED_RESTORE.search(value) is not None:
        return True
    return len(value) > handle_seal.PUBLIC_LEN and _EMBEDDED_HANDLE.search(value) is not None


def arguments_need_restore(value: Any) -> bool:
    """True when a token would be sent to the backend as if it were the real text."""
    if isinstance(value, str):
        return _string_needs_restore(value)
    if isinstance(value, dict):
        return any(arguments_need_restore(item) for item in value.values())
    if isinstance(value, list):
        return any(arguments_need_restore(item) for item in value)
    return False


def unmask_arguments(arguments: Any) -> Any:
    """Turn the agent's tokens in tool arguments back into real values for the backend."""
    if not arguments:
        return arguments
    try:
        mod = egress()
    except GateError:
        if arguments_need_restore(arguments):
            raise
        return arguments
    _load_key()
    try:
        restored = _restore_payee_tree(arguments)
        return mod.restore_inbound(vault_scope(), restored, runs_root=privacy_root())
    except GateError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise GateError({"error": "privacy_gate_unavailable", "reason": type(exc).__name__}) from None


def learn(payloads: list[Any]) -> Any:
    """Teach the long-lived vault every payee/vendor/account/person in these backend
    payloads. Nothing leaves NMR, so no audit line is written. Returns the tokenizer."""
    mod = egress()
    _load_key()
    rows: list[dict[str, str]] = []
    memory = _memory()
    for payload in payloads:
        note_payees(_collect_payees(payload))
        found, labels = learn_rows(payload)
        rows.extend(found)
        memory.labels.update(labels)
    try:
        tok = mod.vault.load(privacy_root(), vault_scope())
        tok.learn_rows(rows)
        mod.vault.save(privacy_root(), tok)
    except Exception as exc:  # noqa: BLE001
        raise GateError({"error": "privacy_gate_unavailable", "reason": type(exc).__name__}) from None
    return tok


_primed = False


def _ledger_pages(client: Any, account_id: Any) -> list[Any]:
    """Every ledger page, so a payee past the first 100 rows is still learned.

    read_transactions can walk offset. A client that only has the capped
    list_transactions call still contributes that one page.
    """
    reader = getattr(client, "read_transactions", None)
    if reader is None:
        fallback = getattr(client, "list_transactions", None)
        if fallback is None:
            return []
        try:
            return [fallback({"account_id": account_id, "limit": 100})]
        except Exception:  # noqa: BLE001
            return []
    pages: list[Any] = []
    offset = 0
    while offset < 1_000_000:
        try:
            page = reader({"account_id": account_id, "limit": 100, "offset": offset})
        except Exception:  # noqa: BLE001
            break
        if not isinstance(page, dict):
            break
        pages.append(page)
        entries = page.get("entries")
        if not isinstance(entries, list) or not entries:
            break
        offset += len(entries)
        has_more = page.get("has_more")
        total = page.get("total")
        if has_more is False:
            break
        if isinstance(total, int) and not isinstance(total, bool) and offset >= total:
            break
        if has_more is None and len(entries) < 100:
            break
    return pages


def prime(client: Any) -> None:
    """Learn each account's payees into that account's scrub state.

    A second account in the same process is not skipped. With no pipeline
    there is nothing to learn; mask_result still refuses a result that is
    not a fixed error sentence.
    """
    try:
        egress()
    except GateError:
        return
    accounts: Any = []
    try:
        accounts = client.list_accounts()
    except Exception:  # noqa: BLE001
        accounts = []
    try:
        categories = client.list_categories()
    except Exception:  # noqa: BLE001
        categories = None
    if not isinstance(accounts, list) or not accounts:
        accounts = [{}]
    for account in accounts:
        if not isinstance(account, dict):
            continue
        account_id = account.get("id")
        aid = "" if account_id is None else str(account_id)
        memory = _memory(aid)
        if memory.primed:
            continue
        _push_account(aid)
        try:
            pages: list[Any] = []
            if account_id is not None:
                pages.extend(_ledger_pages(client, account_id))
            if categories is not None:
                pages.append({"categories": categories})
            if pages:
                for page in pages:
                    note_payees(_collect_payees(page), aid)
                    _found, labels = learn_rows(page)
                    memory.labels.update(labels)
            memory.primed = True
        finally:
            _pop_account()
    learn([])


def seed(payloads: list[tuple[str, Any]]) -> dict[str, int]:
    """Seed the vault from backend payloads (bin/seed-louis-vault). Token counts by kind."""
    tok = learn([payload for _, payload in payloads])
    counts: dict[str, int] = {}
    for kind, _value in tok.forward:
        counts[kind] = counts.get(kind, 0) + 1
    return dict(sorted(counts.items()))


# Household books for the outside-audience editor named louis. These tools stay
# in _WRITE_TOOLS for every other caller, including local owner mode. An empty
# NMR_HOUSEHOLD_ACCOUNT_IDS grants nothing. Account 13 stays closed even when
# the allow list names it. accounts.business stays closed, and so does a name
# that contains business, llc, inc, parse, or studios. Same terms as the
# backend backfill in app.migrations.business_account_flag.
LOUIS_BOOK_DENIAL = {"status": 403, "code": "ACCESS_DENIED", "detail": "Access denied"}
LOUIS_BLOCKED_ACCOUNT_ID = 13
_BUSINESS_NAME_TERMS = ("business", "llc", "inc", "parse", "studios")
_LOUIS_READS = frozenset(
    {"read_transactions", "list_transactions", "get_transaction", "list_envelopes"}
)
_LOUIS_CATEGORY_WRITES = frozenset({"update_transaction", "categorize_rows"})
_LOUIS_SENSITIVE_KEYS = frozenset({"payee", "entries", "envelopes"})


def louis_book_access(name: str, arguments: dict | None, client: Any) -> str | None:
    """``allow``, ``deny``, or None when this call is not Louis's household books.

    None keeps the masked path. Deny does not call a category write.
    """
    if not _louis_editor(client):
        return None
    payload = arguments if isinstance(arguments, dict) else {}
    if name in _LOUIS_READS:
        return _louis_read_access(name, payload, client)
    if name in _LOUIS_CATEGORY_WRITES:
        return _louis_write_access(name, payload, client)
    return None


def louis_release(payload: Any, client: Any = None) -> Any:
    """Return a household payload, or a 403 when it is not those books.

    An error body is unchanged. Account 13, a business-flagged account, an
    account outside the allow list, or a ledger or envelope object with no
    allowlisted account replaces the whole body. A released page is capped.
    """
    if not isinstance(payload, dict):
        return dict(LOUIS_BOOK_DENIAL)
    status_code = payload.get("status")
    if isinstance(status_code, int) and status_code >= 400:
        return payload
    if _louis_payload_blocked(payload, client):
        return dict(LOUIS_BOOK_DENIAL)
    return _cap_louis_page(payload)


def _louis_editor(client: Any) -> bool:
    """The run-stdio-louis process: outside audience, editor, username louis."""
    if audience() != "outside":
        return False
    profile = _profile_for_bind(client)
    if profile is None or profile.get("is_automation"):
        return False
    if str(profile.get("role") or "").strip().lower() != "editor":
        return False
    return profile.get("username") == "louis"


def _louis_read_access(name: str, arguments: dict, client: Any) -> str:
    if name == "get_transaction":
        return "allow"
    if name == "list_transactions" and "account_id" not in arguments:
        return "deny"
    account_id = _positive_id(arguments.get("account_id"))
    if account_id is None or not _household_account_open(account_id, client):
        return "deny"
    return "allow"


def _household_account_open(account_id: int, client: Any) -> bool:
    if account_id == LOUIS_BLOCKED_ACCOUNT_ID:
        return False
    if account_id not in local_read.household_account_ids():
        return False
    return not _account_is_business(client, account_id)


def _account_is_business(client: Any, account_id: int) -> bool:
    """True when the account is flagged, unknown, or the account list is down."""
    records = _account_records(client)
    if records is None:
        return True
    record = records.get(account_id)
    if record is None:
        return True
    return record.get("business") is True or _business_name_matches(record.get("name"))


def _louis_write_access(name: str, arguments: dict, client: Any) -> str | None:
    if name == "update_transaction" and not _category_patch(arguments):
        return None
    if name == "categorize_rows":
        entry_ids = _categorize_ids(arguments)
        if entry_ids is None:
            return "deny"
    else:
        entry_id = _positive_id(arguments.get("id"))
        if entry_id is None:
            return "deny"
        entry_ids = [entry_id]
    allowed = local_read.household_account_ids()
    if not allowed:
        return "deny"
    for entry_id in entry_ids:
        account = _entry_account(client, entry_id)
        if account is None:
            return "deny"
        account_id, flagged = account
        if account_id not in allowed or flagged or account_id == LOUIS_BLOCKED_ACCOUNT_ID:
            return "deny"
    return "allow"


def _category_patch(arguments: dict) -> bool:
    """Category-only. A split update is not this grant and stays masked."""
    if "id" not in arguments or "splits" in arguments:
        return False
    keys = set(arguments) - {"id"}
    if not keys or not keys <= {"category", "category_id"}:
        return False
    category = arguments.get("category")
    if isinstance(category, str) and category.strip():
        return True
    category_id = arguments.get("category_id")
    return type(category_id) is int and category_id > 0


def _categorize_ids(arguments: dict) -> list[int] | None:
    rows = arguments.get("rows")
    if not isinstance(rows, list) or not rows:
        return None
    entry_ids: list[int] = []
    for row in rows:
        if not isinstance(row, dict) or not set(row) <= {"id", "category", "category_id"}:
            return None
        entry_id = _positive_id(row.get("id"))
        if entry_id is None:
            return None
        category = row.get("category")
        category_id = row.get("category_id")
        named = isinstance(category, str) and bool(category.strip())
        numbered = type(category_id) is int and category_id > 0
        if not named and not numbered:
            return None
        entry_ids.append(entry_id)
    return entry_ids


def _entry_account(client: Any, entry_id: int) -> tuple[int, bool] | None:
    try:
        row = client.get_transaction(entry_id)
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(row, dict):
        return None
    status_code = row.get("status")
    if isinstance(status_code, int) and status_code >= 400:
        return None
    entry = row.get("entry") if isinstance(row.get("entry"), dict) and "account_id" not in row else row
    if not isinstance(entry, dict):
        return None
    account_id = _positive_id(entry.get("account_id"))
    if account_id is None:
        return None
    if account_id == LOUIS_BLOCKED_ACCOUNT_ID:
        return account_id, True
    if entry.get("business") is True or _business_name_matches(entry.get("account_name")):
        return account_id, True
    if "business" in entry and isinstance(entry.get("account_name"), str):
        return account_id, False
    return account_id, _account_is_business(client, account_id)


def _account_records(client: Any) -> dict[int, dict] | None:
    try:
        accounts = client.list_accounts()
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(accounts, list):
        return None
    found: dict[int, dict] = {}
    for account in accounts:
        if not isinstance(account, dict):
            continue
        account_id = account.get("id")
        if type(account_id) is int and account_id > 0:
            found[account_id] = account
    return found


def _louis_payload_blocked(payload: Any, client: Any) -> bool:
    allowed = local_read.household_account_ids()
    state: dict[str, Any] = {
        "ids": set(),
        "bad": False,
        "business": False,
        "sensitive": False,
        "unnamed": set(),
    }

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if "account_id" in node:
                account_id = node.get("account_id")
                if type(account_id) is int and account_id > 0:
                    state["ids"].add(account_id)
                    named = isinstance(node.get("account_name"), str) and bool(node["account_name"].strip())
                    if (
                        not named
                        and _LOUIS_SENSITIVE_KEYS.intersection(node)
                    ):
                        state["unnamed"].add(account_id)
                elif account_id is not None:
                    state["bad"] = True
            if _record_is_closed(node):
                state["business"] = True
            if _LOUIS_SENSITIVE_KEYS.intersection(node):
                state["sensitive"] = True
            for value in node.values():
                walk(value)
            return
        if isinstance(node, list):
            for item in node:
                walk(item)

    walk(payload)
    if state["bad"] or state["business"]:
        return True
    account_ids = state["ids"]
    if any(
        account_id not in allowed or account_id == LOUIS_BLOCKED_ACCOUNT_ID
        for account_id in account_ids
    ):
        return True
    if state["sensitive"] and not account_ids:
        return True
    # An unnamed sensitive account is resolved from the account list.
    # A missing row fails closed.
    if not state["unnamed"]:
        return False
    records = _account_records(client) if client is not None else None
    if records is None:
        return True
    for account_id in state["unnamed"]:
        record = records.get(account_id)
        if (
            record is None
            or record.get("business") is True
            or _business_name_matches(record.get("name"))
            or account_id == LOUIS_BLOCKED_ACCOUNT_ID
        ):
            return True
    return False


def _business_name_matches(value: object) -> bool:
    if not isinstance(value, str):
        return False
    folded = value.casefold()
    return any(term in folded for term in _BUSINESS_NAME_TERMS)


def _record_is_closed(obj: dict) -> bool:
    """Account 13, a business flag, or an account name that matches the backfill."""
    if obj.get("business") is True or _business_name_matches(obj.get("account_name")):
        return True
    if ("type" in obj or "account_type" in obj) and _business_name_matches(obj.get("name")):
        return True
    if "account_id" in obj:
        return obj.get("account_id") == LOUIS_BLOCKED_ACCOUNT_ID
    if "type" in obj or "account_type" in obj:
        return obj.get("id") == LOUIS_BLOCKED_ACCOUNT_ID
    return False


def _cap_louis_page(payload: dict) -> dict:
    capped = payload
    for key in ("entries", "envelopes"):
        rows = payload.get(key)
        if isinstance(rows, list) and len(rows) > _PAGE_CAP:
            if capped is payload:
                capped = dict(payload)
            capped[key] = rows[:_PAGE_CAP]
    return capped


def _positive_id(value: object) -> int | None:
    if type(value) is int and value > 0:
        return value
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        try:
            parsed = int(value)
        except ValueError:
            return None
        return parsed if parsed > 0 else None
    return None
