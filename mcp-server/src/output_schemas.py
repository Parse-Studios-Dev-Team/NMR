"""Owner and masked output schemas for the four read tools.

The declared schema is a oneOf. An owner payload matches only the owner branch.
A masked payload matches only the masked branch. A mix, such as a sealed page
that still carries an exact amount or a raw id, matches neither.

Exact personal mode (``personal_mode.schema_personal``) advertises exact cents
on the masked money fields. Until the server adopts /health, that follows the
env predicate: ``NMR_DEPLOYMENT`` is exactly ``personal``, ``ENVIRONMENT`` is a
lab value, and ``NMR_CUSTOMER_TENANT`` is unset. Anything else advertises
dollar bands. Import does not call /health. A later label change fails closed
until the process adopts the new schema.
"""

from __future__ import annotations

from typing import Any

import personal_mode

# Same edges as privacy_gate._BANDS / _amount_band / _count_range.
_BAND = (
    "0-10|10-50|50-100|100-500|500-1000|1000-5000|"
    "5000-10000|10000-50000|50000-100000|100000\\+"
)
SIGNED_BAND = rf"^-?(?:{_BAND})$"
COUNT_BAND = rf"^(?:{_BAND})$"
CENTS = r"^-?\d+\.\d{2}$"
# Sealed handles are base64url. A caller who cannot be bound gets a 100-character
# stand-in that starts with '.'. An integer id matches neither.
HANDLE = r"^[A-Za-z0-9_.-]{100}$"
DATE = r"^\d{4}-\d{2}-\d{2}$"
MONTH = r"^\d{4}-\d{2}$"
# Vendor, a caller-bound Vendor token, or the unresolved-identity placeholder.
PAYEE_MASK = r"^(?:Vendor|Vendor-\d+|Acct-\d+|Vendor-[0-9a-f]{32}|masked)$"
CATEGORY_TOKEN = r"^(?:Category-\d+|masked)$"
# A value token is not a pattern. Text-N would let a caller tell values apart.
PROSE_MASK = r"^masked$"
STATUS = ["cleared", "planned", "pending", "posted", "slim"]
FACT_STATUS = ["yes", "no", "partial", "unknown"]


def _obj(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": properties,
        "required": required,
    }


def _cents(description: str | None = None) -> dict[str, Any]:
    schema: dict[str, Any] = {"type": "string", "pattern": CENTS}
    if description:
        schema["description"] = description
    return schema


def _band(description: str | None = None) -> dict[str, Any]:
    personal = personal_mode.schema_personal()
    schema: dict[str, Any] = {"type": "string", "pattern": CENTS if personal else SIGNED_BAND}
    if personal:
        schema["description"] = "Exact cents. Personal NMR only."
    elif description:
        schema["description"] = description
    return schema


def _nullable_cents(description: str | None = None) -> dict[str, Any]:
    return {"anyOf": [{"type": "null"}, _cents(description)]}


def _nullable_band(description: str | None = None) -> dict[str, Any]:
    return {"anyOf": [{"type": "null"}, _band(description)]}


def _pair(owner: dict[str, Any], masked: dict[str, Any]) -> dict[str, Any]:
    return {"oneOf": [owner, masked]}


_OWNER_ENTRY = _obj(
    {
        "id": {"type": "integer"},
        "account_id": {"type": "integer"},
        "account_name": {"type": "string"},
        "account_type": {"type": "string", "enum": ["checking", "savings", "cash"]},
        "payee": {"type": ["string", "null"]},
        "amount": _cents("Signed decimal. Negative = money out, positive = money in."),
        "occurred_on": {"type": "string", "pattern": DATE},
        "posted_on": {"anyOf": [{"type": "null"}, {"type": "string", "pattern": DATE}]},
        "status": {"type": "string", "enum": STATUS},
        "planned": {"type": "boolean"},
        "category": {"type": ["string", "null"]},
        "categories": {"type": "array", "items": {"type": "string"}},
        "memo": {"type": "string"},
    },
    [
        "id",
        "account_id",
        "payee",
        "amount",
        "occurred_on",
        "posted_on",
        "status",
        "planned",
        "category",
        "categories",
    ],
)

# The ledger "planned" flag is a boolean on the entry. Spend "planned" is money.
_MASKED_ENTRY = _obj(
    {
        "id": {"type": "string", "pattern": HANDLE},
        "account_name": {"type": "string", "pattern": PAYEE_MASK},
        "payee": {"type": "string", "pattern": PAYEE_MASK},
        "amount": _band("Signed dollar range. Never the cents."),
        "occurred_on": {"type": "string", "pattern": MONTH},
        "posted_on": {"anyOf": [{"type": "null"}, {"type": "string", "pattern": MONTH}]},
        "status": {"type": "string", "const": "masked"},
        "planned": {"type": "boolean"},
        "category": {"anyOf": [{"type": "null"}, {"type": "string", "pattern": CATEGORY_TOKEN}]},
        "categories": {"type": "array", "items": {"type": "string", "pattern": CATEGORY_TOKEN}},
        "memo": {"type": "string", "pattern": PROSE_MASK},
        "score": {"type": "string", "enum": ["low", "med", "high"]},
        "confidence": {"type": "string", "enum": ["low", "med", "high"]},
    },
    ["id", "payee", "amount"],
)

READ_TRANSACTIONS_OUTPUT = _pair(
    _obj(
        {
            "account_id": {"type": "integer"},
            "account_name": {"type": "string"},
            "account_type": {"type": "string", "enum": ["checking", "savings", "cash"]},
            "entries": {"type": "array", "items": _OWNER_ENTRY},
            "limit": {"type": "integer"},
            "offset": {"type": "integer"},
            "total": {"type": "integer"},
            "has_more": {"type": "boolean"},
        },
        ["account_id", "entries", "limit", "offset", "total", "has_more"],
    ),
    _obj(
        {
            "entries": {"type": "array", "items": _MASKED_ENTRY},
            "account_name": {"type": "string", "pattern": PAYEE_MASK},
            "total": {
                "type": "string",
                "pattern": COUNT_BAND,
                "description": "Count range. The lowest band is 0-10.",
            },
        },
        ["entries", "total"],
    ),
)

_OWNER_SPEND = _obj(
    {
        "category": {"type": ["string", "null"]},
        "amount": _cents("Signed net outflow: spent minus returned."),
        "spent": _nullable_cents("Cleared outflow in this category, or null when it is not stored"),
        "returned": _cents("Cleared unlinked inflow categorized here."),
        "planned": _cents("Unposted planned spend."),
        "budgeted": _nullable_cents("Stored envelope assigned, or null when no budget month"),
        "remaining": _nullable_cents("budgeted minus spent, or null when budgeted is null"),
    },
    ["category", "amount", "spent", "returned", "planned", "budgeted", "remaining"],
)

_MASKED_SPEND = _obj(
    {
        "id": {"type": "string", "pattern": HANDLE},
        "category": {"anyOf": [{"type": "null"}, {"type": "string", "pattern": CATEGORY_TOKEN}]},
        "amount": _band(),
        "spent": _nullable_band(),
        "returned": _nullable_band(),
        "planned": _band(),
        "budgeted": _nullable_band(),
        "remaining": _nullable_band(),
    },
    ["id", "category", "amount", "spent", "returned", "planned", "budgeted", "remaining"],
)

_OWNER_PARTS = _obj(
    {
        "from_last_month": _cents(),
        "cleared_income": _cents(),
        "planned_income": _cents(),
        "assigned_and_adjustments": _cents(),
    },
    ["from_last_month", "cleared_income", "planned_income", "assigned_and_adjustments"],
)

_MASKED_PARTS = _obj(
    {
        "from_last_month": _band(),
        "cleared_income": _band(),
        "planned_income": _band(),
        "assigned_and_adjustments": _band(),
    },
    ["from_last_month", "cleared_income", "planned_income", "assigned_and_adjustments"],
)

_MONTH_COMMON_REQUIRED = [
    "month",
    "income",
    "planned_income",
    "ready_to_assign",
    "from_last_month",
    "to_next_month",
    "spend_by_category",
]

READ_MONTH_SUMMARY_OUTPUT = _pair(
    _obj(
        {
            "account_id": {"type": "integer"},
            "account_name": {"type": "string"},
            "account_type": {"type": "string", "enum": ["checking", "savings", "cash"]},
            "month": {"type": "string", "pattern": MONTH},
            "income": _cents("Cleared inflows that are not linked transfers"),
            "planned_income": _cents("Planned inflows that are not linked transfers"),
            "ready_to_assign": _cents("Same Ready to assign as the Budget page for this month."),
            "from_last_month": _cents("Cash brought forward."),
            "to_next_month": _cents("Month-end cash walked forward."),
            "ready_to_assign_parts": _OWNER_PARTS,
            "ready_to_assign_without_planned_income": _cents(),
            "spend_by_category": {"type": "array", "items": _OWNER_SPEND},
        },
        ["account_id", *_MONTH_COMMON_REQUIRED],
    ),
    _obj(
        {
            "month": {"type": "string", "const": "masked"},
            "account_name": {"type": "string", "pattern": PAYEE_MASK},
            "income": _band(),
            "planned_income": _band(),
            "ready_to_assign": _band(),
            "from_last_month": _band(),
            "to_next_month": _band(),
            "ready_to_assign_parts": _MASKED_PARTS,
            "ready_to_assign_without_planned_income": _band(),
            "spend_by_category": {"type": "array", "items": _MASKED_SPEND},
        },
        _MONTH_COMMON_REQUIRED,
    ),
)

_OWNER_ACCOUNT = _obj(
    {
        "id": {"type": "integer"},
        "account_id": {"type": "integer"},
        "name": {"type": "string"},
        "account_name": {"type": "string"},
        "account_type": {"type": "string", "enum": ["checking", "savings", "cash"]},
        "available": _cents("Same available() as the app, as of as_of"),
        "projected": _cents("Same projected() as the app, as of as_of"),
    },
    ["id", "name", "available", "projected"],
)

_MASKED_ACCOUNT = _obj(
    {
        "name": {"type": "string", "pattern": PAYEE_MASK},
        "account_name": {"type": "string", "pattern": PAYEE_MASK},
        "available": _band(),
        "projected": _band(),
    },
    ["name", "available", "projected"],
)

READ_BALANCES_OUTPUT = _pair(
    _obj(
        {
            "as_of": {"type": "string", "pattern": DATE},
            "accounts": {"type": "array", "items": _OWNER_ACCOUNT},
        },
        ["as_of", "accounts"],
    ),
    _obj(
        {
            "as_of": {"type": "string", "pattern": MONTH},
            "accounts": {"type": "array", "items": _MASKED_ACCOUNT},
        },
        ["as_of", "accounts"],
    ),
)

_OWNER_FACT = _obj(
    {
        "topic": {"type": "string"},
        "status": {"type": "string", "enum": FACT_STATUS},
        "statement": {"type": "string"},
        "source": {"type": "string"},
    },
    ["topic", "status", "statement", "source"],
)

_MASKED_FACT = _obj(
    {
        "topic": {"type": "string", "pattern": PROSE_MASK},
        "status": {"type": "string", "enum": FACT_STATUS},
        "statement": {"type": "string", "pattern": PROSE_MASK},
        "source": {"type": "string", "pattern": PROSE_MASK},
    },
    ["topic", "status", "statement", "source"],
)

_PRIVACY_KEYS = [
    "facts",
    "public_internet",
    "public_internet_check",
    "public_internet_basis",
    "status_means",
    "plain_summary",
]

PRIVACY_STATUS_OUTPUT = _pair(
    _obj(
        {
            "facts": {"type": "array", "items": _OWNER_FACT},
            "public_internet": {"type": "boolean"},
            "public_internet_check": {"type": "string", "const": "best-effort"},
            "public_internet_basis": {"type": "string"},
            "status_means": {"type": "string"},
            "plain_summary": {"type": "string"},
        },
        _PRIVACY_KEYS,
    ),
    _obj(
        {
            "facts": {"type": "array", "items": _MASKED_FACT},
            "public_internet": {"type": "boolean"},
            "public_internet_check": {"type": "string", "pattern": PROSE_MASK},
            "public_internet_basis": {"type": "string", "pattern": PROSE_MASK},
            "status_means": {"type": "string", "pattern": PROSE_MASK},
            "plain_summary": {"type": "string", "pattern": PROSE_MASK},
        },
        _PRIVACY_KEYS,
    ),
)

_MASKED_OR_NULL = {"type": "string", "const": "masked"}

_LIST_OWNER_ENTRY = _obj(
    {
        "id": {"type": "integer"},
        "account_id": {"type": "integer"},
        "account_name": {"type": "string"},
        "account_type": {"type": "string", "enum": ["checking", "savings", "cash"]},
        "amount": _cents(),
        "occurred_on": {"type": "string", "pattern": DATE},
        "posted_on": {"anyOf": [{"type": "null"}, {"type": "string", "pattern": DATE}]},
        "payee": {"type": ["string", "null"]},
        "memo": {"type": ["string", "null"]},
        "category": {"type": ["string", "null"]},
        "status": {"type": "string", "enum": STATUS},
        "source": {"type": "string"},
        "import_key": {"type": ["string", "null"]},
        "processing": {"type": "boolean"},
        "splits": {"type": "array"},
        "suggestion": {},
        "linked_entry_id": {"type": ["integer", "null"]},
        "scheduled_id": {"type": ["integer", "null"]},
        "debt_id": {"type": ["integer", "null"]},
        "debt_name": {"type": ["string", "null"]},
        "debt_applied_amount": _nullable_cents(),
        "linked": {},
        "stale": {"type": "boolean"},
        "ref": {"type": "string"},
    },
    ["id", "amount", "occurred_on", "payee", "status"],
)

_LIST_MASKED_ENTRY = _obj(
    {
        "id": {"type": "string", "pattern": HANDLE},
        "account_name": {"type": "string", "pattern": PAYEE_MASK},
        "payee": {"type": "string", "pattern": PAYEE_MASK},
        "amount": _band(),
        "occurred_on": {"type": "string", "pattern": MONTH},
        "posted_on": {"anyOf": [{"type": "null"}, {"type": "string", "pattern": MONTH}]},
        "memo": {"anyOf": [{"type": "null"}, _MASKED_OR_NULL]},
        "status": _MASKED_OR_NULL,
        "planned": {"type": "boolean"},
        "category": {"anyOf": [{"type": "null"}, {"type": "string", "pattern": CATEGORY_TOKEN}]},
        "categories": {"type": "array", "items": {"type": "string", "pattern": CATEGORY_TOKEN}},
        "source": _MASKED_OR_NULL,
        "processing": {"type": "boolean"},
        "splits": {"type": "string", "pattern": COUNT_BAND},
        "suggestion": {
            "anyOf": [
                {"type": "null"},
                _obj(
                    {
                        "ok": {"type": "boolean"},
                        "category": {"anyOf": [{"type": "null"}, {"type": "string", "pattern": CATEGORY_TOKEN}]},
                        "reason": _MASKED_OR_NULL,
                        "rag_path": _MASKED_OR_NULL,
                    },
                    [],
                ),
            ]
        },
        "debt_name": {"anyOf": [{"type": "null"}, {"type": "string", "pattern": PAYEE_MASK}]},
        "debt_applied_amount": _nullable_band(),
        "linked": {
            "anyOf": [
                {"type": "null"},
                _obj(
                    {
                        "payee": {"type": "string", "pattern": PAYEE_MASK},
                        "amount": _band(),
                        "account_name": {"type": "string", "pattern": PAYEE_MASK},
                    },
                    [],
                ),
            ]
        },
        "stale": {"type": "boolean"},
        "ref": _MASKED_OR_NULL,
    },
    ["id", "payee", "amount"],
)

LIST_TRANSACTIONS_OUTPUT = _pair(
    _obj(
        {
            "entries": {"type": "array", "items": _LIST_OWNER_ENTRY},
            "limit": {"type": "integer"},
            "capped": {"type": "boolean"},
            "note": {"type": "string"},
        },
        ["entries", "limit", "capped", "note"],
    ),
    _obj(
        {
            "entries": {"type": "array", "items": _LIST_MASKED_ENTRY},
            "capped": {"type": "boolean"},
            "note": _MASKED_OR_NULL,
        },
        ["entries"],
    ),
)

_RECON_OWNER_ROW = _obj(
    {
        "id": {"type": "integer"},
        "amount": _cents(),
        "occurred_on": {"type": "string", "pattern": DATE},
        "payee": {"type": ["string", "null"]},
        "status": {"type": "string", "enum": STATUS},
    },
    ["id", "amount", "occurred_on", "payee", "status"],
)

_RECON_MASKED_ROW = _obj(
    {
        "id": {"type": "string", "pattern": HANDLE},
        "amount": _band(),
        "occurred_on": {"type": "string", "pattern": MONTH},
        "payee": {"type": "string", "pattern": PAYEE_MASK},
        "status": _MASKED_OR_NULL,
    },
    ["id", "amount", "payee", "status"],
)

_RETRIEVAL = _obj(
    {
        "provider": _MASKED_OR_NULL,
        "model": _MASKED_OR_NULL,
        "semantic": {"type": "boolean"},
        "index": _MASKED_OR_NULL,
    },
    [],
)

_SUGGESTION = _obj(
    {
        "ok": {"type": "boolean"},
        "category": {"anyOf": [{"type": "null"}, {"type": "string", "pattern": CATEGORY_TOKEN}]},
        "reason": _MASKED_OR_NULL,
        "citation_ids": {"type": "array"},
        "rag_path": _MASKED_OR_NULL,
        "retrieval": _RETRIEVAL,
    },
    [],
)

GET_RECONCILIATION_OUTPUT = _pair(
    _obj(
        {
            "statement_id": {"type": "integer"},
            "account_id": {"type": "integer"},
            "period_end": {"type": "string", "pattern": DATE},
            "ending_balance": _cents(),
            "available": _cents(),
            "gap": _cents(),
            "in_period_cleared": {"type": "array", "items": _RECON_OWNER_ROW},
            "unmatched_planned": {"type": "array", "items": _RECON_OWNER_ROW},
            "post_statement_cleared": {"type": "array", "items": _RECON_OWNER_ROW},
            "note": {"type": ["string", "null"]},
            "category_suggestions": {"type": "array"},
        },
        [
            "statement_id",
            "account_id",
            "period_end",
            "ending_balance",
            "available",
            "gap",
            "in_period_cleared",
            "unmatched_planned",
            "post_statement_cleared",
        ],
    ),
    _obj(
        {
            "period_end": {"type": "string", "pattern": MONTH},
            "ending_balance": _band(),
            "available": _band(),
            "gap": _band(),
            "in_period_cleared": {"type": "array", "items": _RECON_MASKED_ROW},
            "unmatched_planned": {"type": "array", "items": _RECON_MASKED_ROW},
            "post_statement_cleared": {"type": "array", "items": _RECON_MASKED_ROW},
            "note": {"anyOf": [{"type": "null"}, _MASKED_OR_NULL]},
            "category_suggestions": {"type": "array", "items": _SUGGESTION},
        },
        [
            "period_end",
            "ending_balance",
            "available",
            "gap",
            "in_period_cleared",
            "unmatched_planned",
            "post_statement_cleared",
        ],
    ),
)

# Reconcile counts are not the dollar bands. 0 through 5 share the lowest band.
RECONCILE_COUNT = r"^(?:0-5|6-10|11-25|26-50|51-100|101-500|500\+)$"
_RECONCILE_COUNT_FIELD = {
    "type": "string",
    "pattern": RECONCILE_COUNT,
    "description": "Count range. The lowest band is 0-5.",
}

_OWNER_BALANCE_CHECK = _obj(
    {
        "statement": _cents(),
        "ledger": _cents(),
        "ok": {"type": "boolean"},
    },
    ["statement", "ledger", "ok"],
)

_OWNER_STATEMENT_LINE = _obj(
    {
        "handle": {"type": "string"},
        "date": {"type": "string", "pattern": DATE},
        "amount": _cents(),
        "payee": {"type": "string"},
    },
    ["handle", "date", "amount", "payee"],
)

_OWNER_LEDGER_LINE = _obj(
    {
        "handle": {"type": "string"},
        "id": {"type": "integer"},
        "date": {"type": "string", "pattern": DATE},
        "amount": _cents(),
        "payee": {"type": "string"},
        "status": {"type": "string"},
    },
    ["handle", "id", "date", "amount", "payee", "status"],
)

_MASKED_RECONCILE_LINE = _obj(
    {
        "handle": {"type": "string", "pattern": HANDLE, "minLength": 100, "maxLength": 100},
        "side": {"type": "string", "enum": ["statement", "ledger"]},
        "amount": _band("Signed dollar range. Never the cents."),
        "date": {"type": "string", "pattern": MONTH},
    },
    ["handle", "side", "amount", "date"],
)

RECONCILE_STATEMENT_OUTPUT = _pair(
    _obj(
        {
            "run_id": {"type": "integer"},
            "account_id": {"type": "integer"},
            "period_start": {"type": "string", "pattern": DATE},
            "period_end": {"type": "string", "pattern": DATE},
            "matched_count": {"type": "integer"},
            "opening": _OWNER_BALANCE_CHECK,
            "closing": _OWNER_BALANCE_CHECK,
            "unmatched_statement": {"type": "array", "items": _OWNER_STATEMENT_LINE},
            "unmatched_ledger": {"type": "array", "items": _OWNER_LEDGER_LINE},
        },
        [
            "run_id",
            "account_id",
            "period_start",
            "period_end",
            "matched_count",
            "opening",
            "closing",
            "unmatched_statement",
            "unmatched_ledger",
        ],
    ),
    _obj(
        {
            "period_start": {"type": "string", "pattern": MONTH},
            "period_end": {"type": "string", "pattern": MONTH},
            "matched_count": _RECONCILE_COUNT_FIELD,
            "unmatched_statement_count": _RECONCILE_COUNT_FIELD,
            "unmatched_ledger_count": _RECONCILE_COUNT_FIELD,
            "opening_ok": {"type": "boolean"},
            "closing_ok": {"type": "boolean"},
            "opening_statement": _band(),
            "opening_ledger": _band(),
            "closing_statement": _band(),
            "closing_ledger": _band(),
            "lines": {"type": "array", "items": _MASKED_RECONCILE_LINE},
        },
        [
            "period_start",
            "period_end",
            "matched_count",
            "unmatched_statement_count",
            "unmatched_ledger_count",
            "opening_ok",
            "closing_ok",
            "opening_statement",
            "opening_ledger",
            "closing_statement",
            "closing_ledger",
            "lines",
        ],
    ),
)
