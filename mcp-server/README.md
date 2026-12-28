# NMR-V2 MCP

Thin client over the V2 HTTP API. It does not compute balances.

Point Claude, Cursor, or Codex at **this** server, not v1. They are three desks for one Accountant. V1 stays running until you have used V2 for a real month.

Persona (source of truth): [accountant/INSTRUCTIONS.md](./accountant/INSTRUCTIONS.md). Attach guide: [ATTACH.md](./ATTACH.md).

## Tests

From the repository root, `make mcp-test` runs this package's tests (`cd mcp-server && python3 -m pytest`).

## Ports and env

V2 local stack (avoids v1): backend `8010`, frontend `3010`, Postgres `5433`.

| Variable | Purpose |
| --- | --- |
| `NMR_API_BASE_URL` | V2 backend, e.g. `http://localhost:8010` |
| `NMR_AGENT_SECRET` | Shared secret for the `is_automation` user at `POST /api/agent/auth` |
| `NMR_AGENT_SECRET_PREV` | Optional previous shared secret during rotation |
| `NMR_AGENT_USER_SECRET` | Per-user credential. When set, it is sent instead of `NMR_AGENT_SECRET` and the server acts as that normal user |
| `NMR_RECONCILE_CARVEOUT` | Backend only. Optional `username#users.id=account_id` pairs, the same format as `NMR_LEDGER_WRITE_CARVEOUT`. Editor agents only. A credential id is not a key. MCP forwards the caller token and does not read this. |
| `NMR_LOCAL_READ` | Only `bin/run-stdio-owner` sets this to `stdio`, after it has sourced `.env`. Do not put it in `.env`. Every other launcher unsets it. |
| `NMR_HOUSEHOLD_ACCOUNT_IDS` | Comma-separated account ids an agent may receive. Unset, empty, or malformed fails closed: local mode serves nothing unmasked, and agent reads omit every account. |
| `PARSE_PRIVACY_ROOT` | Absolute privacy vault for the masked gate, mode 700. Unset uses `$HOME/.nmr/privacy`. A relative path or a symlink refuses to start. Local mode does not use this directory as its allow switch. |
| `NMR_MCP_TRANSPORT` | `bin/run-stdio-owner` sets `stdio`. Unset is not stdio. Any other value keeps the local profile closed. |

`NMR_AGENT_USER_SECRET` is issued once by an admin (`POST /api/admin/users/{id}/agent-credential` or `scripts/issue-agent-credential.py`). It is stored hashed. It never maps to the automation user, so `user_accounts` grants apply and role checks are not bypassed. Leave it unset to keep the shared automation login.

## Local read on stdio

A local model can read household amounts through `bin/run-stdio-owner` only. That script sets `NMR_LOCAL_READ=stdio`, `NMR_MCP_TRANSPORT=stdio`, and `NMR_LOCAL_READ_ENTRY=owner` after it sources `.env`, so a value in `.env` cannot turn local mode on. `bin/run-stdio`, `bin/run-stdio-coordinator`, the HTTP API, and the Docker image ignore the flag. The process does not open a port. `GET /health` must say `personal`. Any other deployment fails closed.

The local owner profile allows owner writes: `add_transactions`, `assign_envelope`, and `budget_guard_rebalance` succeed only for account ids in `NMR_HOUSEHOLD_ACCOUNT_IDS`. An out-of-scope account returns 403. `bin/run-stdio` stays masked and read-only. Accounts the agent may see are `NMR_HOUSEHOLD_ACCOUNT_IDS` on the API process (comma-separated ids). Unset or empty serves the agent nothing. Anything not on the list is omitted. `accounts.business` is not the filter. Stdio launchers require `mcp-server/.venv` with `httpx` from `requirements.txt`.

`PARSE_PRIVACY_ROOT` is the masked-gate vault, an absolute directory, mode 700, and not a symlink. When it is unset, `run-stdio` creates `$HOME/.nmr/privacy` and prints that it did. A relative path, a file, or a missing home refuses to start. Logs do not include amounts or a custom vault path.

Envelope, month, transaction, and balance reads include `account_name` and, on the local profile, `account_type` next to `account_id`. The masked profile uses the name `Vendor` and does not return an account type.

On the local profile, `list_envelopes` returns the category names and `list_scheduled` returns each template's payee, amount, and next date. The masked profile still replaces categories with `Category-N` and replaces a scheduled list with one copied slot (10 copies when there are fewer than 10 templates, otherwise 25). Those copies are not extra bills. `get_snapshot` takes an optional `account_id`. Accounts outside the allow list are left out of the snapshot in both profiles.

```bash
export NMR_HOUSEHOLD_ACCOUNT_IDS=21,22
bin/run-stdio-owner
```

Use the household's own account ids. Do not commit them, and do not put `NMR_LOCAL_READ` in `.env`.

`NMR_RECONCILE_CARVEOUT` is the only masked reconcile exception, and only the backend reads it. It uses the same `username#users.id=account_id` text as `NMR_LEDGER_WRITE_CARVEOUT`, and the same parser. A credential id is not a key. The caller must be an editor agent with a live credential. MCP posts the caller's own token and masks a success. Example accounts are 11 and 12:

```bash
NMR_RECONCILE_CARVEOUT=accountant#15=11,accountant#15=12
```

Replace `15` with the accountant's `users.id`. Set it on the backend. MCP does not parse it. A masked success is verdicts (`opening_ok`, `closing_ok`), count ranges whose lowest band is `0-5`, amount ranges, period months (`YYYY-MM`), and one sealed 100-character handle per unmatched line (`side` is `statement` or `ledger`). There is no exact amount, no day-level date, no payee, no category or envelope name, and no row id. People resolve unmatched lines in the NMR app. Every refusal the backend returns reaches the agent as the same closed 403.

A per-user agent can delete a linked transfer only when that user is granted both accounts. If the other account is outside the grant, the delete returns 403 and both rows stay. The shared `NMR_AGENT_SECRET` automation user can delete the pair only because it is granted the accounts it should see. Grant both accounts to the login that is supposed to delete transfers between them. Do not add a second permission for this.

```bash
export NMR_API_BASE_URL=http://localhost:8010
export NMR_AGENT_SECRET=...
python src/server.py
```

Do not expect `nmr_v2_mcp` to stay Up. Compose builds the image; default `up` does not start it. Attach locally with `python src/server.py` and `NMR_API_BASE_URL=http://localhost:8010`.

The backend seeds an `automation` user. Grant that user `user_accounts` rows for every account the agent should see.

## Intent and local feedback

`send_feedback` is the only tool that takes `intent`. It is an optional string of at most 120 characters. The server removes it before the privacy gate, before authorization, and before the HTTP call. A stray `intent` on any other tool is discarded and is not forwarded. A closed profile and a local write refusal stay the same whether `intent` is present or not. Intent is not written to `egress.log` or any other privacy audit log.

`send_feedback` records a structured report: `kind` (`bug`, `wrong_answer`, `confusing`, `slow`, or `other`), `tool` (a registered tool name), `note` (at most 200 characters), and optional `intent`. It appends one JSONL object to `mcp-server/data/mcp-feedback.jsonl`, or to `$NMR_DATA_DIR/mcp-feedback.jsonl`, or to `NMR_MCP_FEEDBACK_LOG` when that path is set. The directory is gitignored. A missing directory is created mode `0700`. An existing directory is left unchanged. The file is created mode `0600`. A symlink in that path is refused. The file stops accepting lines at 1 MB, and that check is held under the same lock as the append. Line separators inside a record are escaped so each physical line is one JSON object.

The tool requires the same signed-in session as the other write tools. A revoked credential is refused and nothing is written. The note is not sent to the API, to Langfuse, or to any other service. A closed profile and local owner mode refuse it with the same denial as every other write.

The call is rejected when the note contains a digit in any script, a number word, a currency symbol or word, an email, a phone number, or the words card, acct, routing, or ssn. The reply does not echo the note. Intent that fails the same check is left out of the line. Do not include merchant or payee names. The tool does not detect them.

From the repo root, `make mcp-test` runs the MCP server tests (`cd mcp-server && python3 -m pytest`).

## Registered tools

- `send_feedback` — local JSONL only, after sign-in. `kind` is `bug`, `wrong_answer`, `confusing`, `slow`, or `other`. `note` is at most 200 characters. Notes with numbers or account details are rejected. Do not include merchant or payee names.

- `get_auth_status`
- `get_snapshot` — `upcoming` from `GET /api/projection`; `ready_to_assign` and `envelopes` from `GET /api/envelopes`
- `assign_envelope` / `list_envelopes` / `list_envelope_history` / `get_ready_to_assign`
- `upsert_scheduled` / `list_scheduled`
- `list_categories` / `merge_categories`
- `record_statement` / `get_reconciliation` — statement is a document. `available` = ending balance + cleared rows after `period_end`. In-period cleared rows are listed, not added. Gap is that trace minus the ledger cleared balance (prior statement ending plus cleared rows after it). Gap ≠ 0 means an in-period cleared row is missing or doubled; fix rows, not the statement number.
- `get_server_capabilities` (same list and order as `list_tools`)
- `add_transactions` — `POST /api/ledger/batch` (at most 100 entries; amounts are signed, negative = out, positive = in; split amounts are positive)
- `read_balances` — side-effect-free available and projected balances for every granted account, as of `as_of` (default today). Same `available()` and `projected()` as `GET /api/accounts/{id}/balance`. Pass `account_id` to read one granted account; an ungranted account is access denied and is omitted from the list. Does not open or update budget months.
- `read_transactions` / `read_month_summary` — side-effect-free activity reads for one granted account. `read_transactions` lists payee, signed amount, `occurred_on`, `posted_on`, planned-vs-cleared, and category (`uncategorized: true` for rows with no category; `from` / `to` / `limit` / `offset` page the list). The response includes `total` and `has_more`. `limit` above 100 is capped at 100. `read_month_summary` returns posted income and category activity for `YYYY-MM`. `income` is cleared unlinked inflows. Each category has `spent` (cleared outflow), `returned` (cleared unlinked inflow in that category), and `amount` (signed net outflow: `spent` minus `returned`). Planned rows are separate (`planned_income`, per-category `planned`) and are not part of the actuals. Each category includes `budgeted` and `remaining` (`budgeted` minus `spent`) when that budget month is already stored; otherwise those fields are null. `ready_to_assign`, `from_last_month`, and `to_next_month` are the Budget page figures for that month. Uncategorized outflows use a null category. Neither prunes planned rows, writes embeddings, nor creates or updates budget months. Ungranted accounts are access denied.
- `list_transactions` / `update_transaction` / `delete_transaction` / `remove_import_batch`
- `dismiss_duplicate_pair`

There are no `sync_plaid_*`, `link_plaid_*`, `calibrate_account_balance`, `set_balance_checkpoint`, `recalculate_account_balance`, or CSV import tools. Those stay in v1.

## Tool errors

Every tool error is one object with these three fields:

```json
{"status": 400, "code": "MAX_ENTRIES", "detail": "Max 100 entries per call"}
```

- `status` is the HTTP status.
- `code` is a stable token. It does not change when the sentence in `detail` is edited.
- `detail` is that sentence, or the backend's detail when the failure came from HTTP.

Named codes:

| Code | When |
| --- | --- |
| `MAX_ENTRIES` | More than 100 entries in one `add_transactions` call |
| `SPLIT_AMOUNTS_MUST_BE_POSITIVE` | A split amount is not positive |
| `ACCESS_DENIED` | A 403 or 404 on a row or account this login cannot see. `detail` is `Access denied`. `status` stays 403 or 404 |
| `INSUFFICIENT_PERMISSIONS` | The backend refused the role |
| `CONFIRM_REQUIRED` | Delete or stop without `confirm: true` |
| `ACCOUNT_ID_REQUIRED` | A category rule with no `account_id` |
| `GLOBAL_RULES_HTTP_ONLY` | `is_global` on the category-rule tool |
| `MONTH_CLOSE_REFUSED` | Closing a budget month returned 409 |
| `BAD_ARGUMENTS` | `ask_owner`, `apply_owner_answers`, or `voice_query` is missing a required field |
| `NOT_IMPLEMENTED` | The tool name is not in the catalog |
| `PRIVACY_GATE_UNAVAILABLE` | The privacy gate is on and cannot run |
| `PRIVACY_GATE_BLOCKED` | A raw value was still present after masking |

Any other HTTP failure uses the status: `BAD_REQUEST` (400), `UNAUTHORIZED` (401), `FORBIDDEN` (403), `NOT_FOUND` (404), `CONFLICT` (409), `VALIDATION_ERROR` (422), `UNAVAILABLE` (503). Anything else is `REQUEST_FAILED`.

## After a v1 migrate

`python -m app.migrate_v1 --source-url "$V1_DATABASE_URL"` copies accounts, grants, categories, ledger, monthly scheduled, and budget envelopes. It does **not** copy Plaid tables, checkpoints, CSV sessions, or `current_balance`. For each account the script prints `needs statement` — call `record_statement` from a real statement header. Do not invent a seed from v1's cached balance.

## Privacy gate for staff and outside agents

Staff (`bin/run-stdio-coordinator`, `NMR_SESSION_AUDIENCE=staff`) and outside agents
(`bin/run-stdio`, `NMR_SESSION_AUDIENCE=outside`) are masked by default.
`NMR_PRIVACY_GATE` does not have to be `on`. Every tool result (and error body)
goes through Parse's `pipeline.privacy` gate (`egress.mask_outbound`) before the
session sees it, and tool arguments go back through `egress.restore_inbound` before
they reach the backend. Payees, vendors, account names/numbers, people and emails
become `Vendor-N` / `Acct-N` / `Person-N` / `Email-N`; memos and debt notes become
`Text-N`; category names stay real. A masked result then uses dollar ranges
(never exact cents), low/med/high scores, and count ranges. the owner's personal
NMR is the exception: when ``GET /health`` reports ``personal``, masked
dollar fields leave as exact cents. The launchers unset ``NMR_DEPLOYMENT``
and do not decide the mode themselves. A customer label, or a health check
that cannot be reached, keeps the bands. With no ``NMR_API_BASE_URL``, the
process falls back to ``NMR_DEPLOYMENT`` set to the exact string ``personal``.
Personal mode does not need ``PARSE_PIPELINE_ROOT``. With that variable unset
it uses the in-repo gate. Customer mode still requires the pipeline checkout.
Spaces and any other case stay customer. ``ENVIRONMENT`` is stripped and
lowercased, and personal mode allows only an empty value, ``test``,
``development``, or ``local-lab``. ``NMR_CUSTOMER_TENANT`` refuses personal
mode. Counts, scores, payees, and
account identifiers stay masked there too. Any other value, including unset,
is a customer deployment and keeps the ranges. A verified owner
sees exact cents, exact scores, exact counts, and real names. The NMR app,
database and human reports keep real values.

The server masks when `NMR_SESSION_AUDIENCE` is unset or not `owner`, and when
`owner` is set but `client.me()` is not a human owner role (`owner`, `admin`,
or `super_admin`). `arch` stays masked. An automation login stays masked even
if its role is owner-class, because `/api/auth/me` returns `is_automation`.
`bin/run-stdio` logs in as the automation viewer, so it always stays masked.
Unmasking needs a human owner's per-user agent secret plus
`NMR_SESSION_AUDIENCE=owner`. That owner-agent session can write the owner's
linked accounts (ledger, envelopes, imports, statements, categories, scheduled
items). A masked session keeps the handle, confirm, clear-posted, reconcile,
and what-if guards. The automation accountant can export and build a month
package, and cannot write. Dollar amounts in a masked result are ranges, including whole
dollars, one decimal, and `$1,906.28` as one figure. Scores, probabilities,
and percents are low, med, or high. Counts are ranges. Every standalone
number in free text is ranged too (HTTP error details included), except an
ISO date, a year from 1990 through 2100, or an explicit `ID:` reference.
Counts, including `total`, `limit`, and `offset`, are ranges. Lists are the
rows the backend returned. Payees and category labels learned for one account,
caller, or privacy scope are not applied to another.

Questions and error text also scrub capitalized phrases that are not in the
whitelist in `privacy_gate._PROPER_NOUN_OK` (function words, months, weekdays,
and `Vendor` / `Account` / `Category` / `Envelope` / `ID`). What stays is
lowercase wording, that whitelist, a real ISO date, a year from 1990 through
2100, and an `ID:` reference when the sentence has no money word. A date,
year, or `ID:` next to a money word is ranged. `2600-2600`, `2600-`, and a
date-shaped value that is not a real date (`2600-84-27`) are ranged.
`$2_600` and the same separators (comma, apostrophe, space) are one amount.
Category and envelope names stay as written, including `Dining Out` and
`Emergency Fund`.

`bin/run-stdio` starts the masked outside-agent session. Existing client configs
can keep calling the public stdio launcher.

Each result appends one audit line to `$PARSE_PRIVACY_ROOT/<scope>/privacy/egress.log`
(counts by kind, `raw_hits: 0`, never values). Scope is `accountant` for the
accountant and `staff` for the coordinator. Fail closed: no key, no pipeline, or
raw PII left after tokenizing means the tool returns an error with kinds only.

Needs, for every masked session: `PARSE_PIPELINE_ROOT` (pipeline checkout on
`development`), a vault key file (`$PARSE_VAULT_KEY_FILE`, default
`$PARSE_PRIVACY_ROOT/$NMR_PRIVACY_SCOPE.key`, mode 600), and `cryptography`
(`pip install -r requirements.txt`). The accountant keeps scope `accountant`. The
coordinator uses scope `staff`. The vault seed command teaches the long-lived
`accountant` vault NMR's payees, vendors and accounts through the API (prints
counts only).

`src/privacy_gate.py` has no MCP dependency (`learn_rows`, `mask_result`,
`unmask_arguments`, `learn`), so the same calls can later run at ingestion (the
"gate at the door" design) without changing this server.

Proof test (fake data only, needs the pipeline checkout): `PARSE_PIPELINE_ROOT=... pytest tests/test_privacy_gate_proof.py`.
Default-config test (no pipeline checkout): `pytest tests/test_privacy_gate_default.py`.

## Langfuse tracing (local NMR-V2)

Each tool call can emit a span to the self-hosted Langfuse project NMR-V2
(`parse-nmr-v2-lab`). Tracing is fail-open: if keys are missing, the SDK is
absent, or Langfuse is down, the MCP server still serves tools, and flush
never blocks the client.

Spans record the tool name, duration, `ok` or `error`, the exception class,
a stable error `code`, and count ranges (not exact totals). Every count is
`0-5`, `6-10`, `11-25`, `26-50`, `51-100`, `101-500`, or `500+`. Zero through
five share `0-5`. Input and output are populated from an allowlist: tool,
agent (`accountant`, or `NMR_TRACE_AGENT` when that value is `coordinator`,
`backend`, or `mcp`), status, guard fields, and those count bands. Payloads, account names, raw amounts, merchant text, memos,
category names, and error `detail` are dropped. A mask function is a backstop
and does not write a vault. The OTEL service name is `parse-studios-nmr-v2-mcp`.
`service.version` is the git sha in `NMR_GIT_SHA` when that value is hex,
otherwise the literal `unversioned`. Model generations (Ollama chat and embeddings)
are recorded by the backend, not this server.

How to read per-tool latency percentiles, error rates, and caller breakdowns
in the Langfuse UI and the Metrics API: [docs/langfuse-mcp-observability.md](../docs/langfuse-mcp-observability.md).

Set the NMR-V2 key names from `langfuse-projects.env` (values are not stored
in this repo):

- `NMRV2_LANGFUSE_PUBLIC_KEY`
- `NMRV2_LANGFUSE_SECRET_KEY`
- `NMRV2_LANGFUSE_HOST` (default `http://localhost:3300`; use
  `http://host.docker.internal:3300` if this server runs in Docker)
- `NMRV2_PROJECT_ID` (optional; `parse-nmr-v2-lab`)

`bin/run-stdio` and the other stdio launchers source
`bin/_load-nmrv2-langfuse`, which reads only those names from
`$LANGFUSE_PROJECTS_ENV` or `$HOME/parse-dev/langchain-poc/langfuse-projects.env`
and exports them. The Python module then reads the env vars. It loads the
file itself only when `LANGFUSE_PROJECTS_ENV` is set, so a bare
`python src/server.py` or the test suite cannot pick up lab keys by accident.
`user_id`, the session id prefix, and the trace tag are the caller label
(`accountant` by default; `bin/run-stdio-coordinator` sets `coordinator`). The
session id is one per stdio process and includes the local date. Unlisted
caller text is dropped and the label stays `accountant`.

A live accountant (or other) `src/server.py` process must be restarted before it
picks this up. To verify without touching the live process:

```bash
cd mcp-server
python scripts/langfuse_smoke.py
```
