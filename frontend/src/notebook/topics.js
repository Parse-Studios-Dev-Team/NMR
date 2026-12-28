export const topics = [
  {
    slug: "overview",
    title: "Overview",
    summary: "Four household screens. One balance function. Notebook is arch-only.",
    why: [
      "V1 grew a second dashboard, weekend-spend widgets, and a second balance formula. V2 is a greenfield cut: Home, Ledger, Budget, Accounts. Anything else is either MCP or this notebook.",
      "The notebook is not a fifth household page. It is visible only to arch and super_admin so the daily-driver IA stays four screens.",
    ],
    how: [
      "React + MUI on paper tokens (NMR-280). SWR + axios talk to FastAPI. MCP is a thin HTTP client and must not compute balances.",
      "Every query is user-scoped through user_accounts. Writes are role-gated (viewer reads; editor/owner/arch write ledger; statements are owner/arch/admin).",
    ],
    invariants: [
      "One available() / projected() in backend/app/domain/balance.py.",
      "Signed amounts only: negative out, positive in.",
      "No Plaid, no CSV port, no client-side running total.",
    ],
    code: ["frontend/src/App.jsx", "backend/app/domain/balance.py", "AGENTS.md"],
  },
  {
    slug: "roles",
    title: "Roles",
    summary: "Six human roles. Automation is a flag. arch opens the notebook.",
    why: [
      "V1 had the same five household roles. V2 kept them (NMR-279) so an admin can run a house without a second permission path in MCP.",
      "arch is the sixth: owner-level writes plus this notebook. Only super_admin can assign it, same as promoting admins.",
    ],
    how: [
      "super_admin — bootstrap, assign any human role.",
      "admin — CRUD for owner/editor/viewer; cannot create admin or arch.",
      "owner — ledger, envelopes, statements on linked accounts.",
      "editor — ledger + envelopes; cannot record_statement.",
      "viewer — read only.",
      "arch — owner writes + Notebook nav. Not a user-manager.",
    ],
    invariants: [
      "is_automation is not a role. Admin list omits that user.",
      "Last super_admin cannot be demoted.",
      "MCP uses the same HTTP user; no second matrix.",
    ],
    code: ["backend/app/auth/roles.py", "backend/app/schema.py", "frontend/src/auth/roles.js"],
  },
  {
    slug: "balance",
    title: "Balance engine",
    summary: "available() is bank-like. projected() adds future planned.",
    why: [
      "V1 had cached current_balance, checkpoints, and helpers that disagreed. V2 has one function. If two callers disagree, the caller is wrong.",
    ],
    how: [
      "S = latest statement with period_end <= as_of. No statement as of that day → ending 0, unbounded past.",
      "available(account, as_of) = ending + cleared after period_end through as_of + unposted outflows through min(as_of, today) + fresh Processing inflows.",
      "projected(account, as_of) = available(today) + every planned row not yet posted (posted_on null or after today) and not already in available, either sign, any source, through as_of.",
    ],
    invariants: [
      "Unposted charges dated today or earlier reduce available, typed in or imported. In available, manual and stale inflows wait until they post; fresh Processing inflows count. Stale is a display flag.",
      "The forecast counts future planned income too: a typed-in paycheck dated after today moves projected. A future posted_on is still planned. Past-dated manual inflows stay out until they post.",
      "HTTP, MCP, and UI all call this. No client-side running total.",
    ],
    code: ["backend/app/domain/balance.py", "backend/tests/test_balance.py"],
  },
  {
    slug: "statements",
    title: "Statements",
    summary: "The bank is a document. record_statement does not invent cash.",
    why: [
      "Setting a balance in a form that overwrites a cache is how V1 drifted. The statement is a document: period_end + ending_balance from the bank.",
    ],
    how: [
      "POST /api/statements upserts by import_key or period_end.",
      "available() uses the latest statement with period_end <= as_of. Record the opening (beginning as of) and the close; a later close must not hide earlier history.",
      "Reconciliation lists unmatched planned and post-statement cleared. Gap ≠ 0 means fix the ledger, not the ending.",
    ],
    invariants: [
      "No silent seed overwrite.",
      "Editor cannot record_statement.",
      "Do not invent an opening from v1 current_balance.",
    ],
    code: ["backend/app/domain/statements.py", "frontend/src/pages/AccountsPage.jsx"],
  },
  {
    slug: "ledger",
    title: "Ledger",
    summary: "Two dates. Signed amounts. planned ≠ always Processing.",
    why: [
      "Banks post later than the purchase. V2 stores occurred_on and posted_on. Never parse dates from payee text.",
      "planned is one status with two meanings: bank Processing (import, no posted_on, counts in available) vs household Planned (manual/scheduled, projection only).",
    ],
    how: [
      "POST /api/ledger and /api/ledger/batch. Batch is idempotent on (account_id, import_key, client_id).",
      "Bank import: posted Date → posted_on. Never parse dates from the memo. Processing (no posting date) → planned, occurred_on = today. Always import them.",
      "Splits are the category surface. Category rules (NMR-287) apply when a new row has no splits.",
      "Ledger UI: Cleared; bank import planned with no posted_on → Processing (yellow italic); other planned → Planned (muted).",
    ],
    invariants: [
      "Negative = out. Positive = in.",
      "dismiss_duplicate_pair forgets a pair forever.",
      "v1-migrate + Example Bank import can double a merchant; those pairs sit on/before the statement so they do not move Available.",
    ],
    code: ["backend/app/domain/ledger.py", "frontend/src/pages/LedgerPage.jsx"],
  },
  {
    slug: "projection",
    title: "Projection / cash flow",
    summary: "One curve. Every point is projected(account, as_of).",
    why: [
      "V1 drew Cash Balance and a Budget Projection stress line that went red while cash was fine. V2 draws one curve from the only formula.",
    ],
    how: [
      "GET /api/projection walks today → horizon (default 30 days). Backward Year is the last 365 days.",
      "Lookback through a statement walks the bank document (import rows, posted_on). v1-migrate copies stay off that curve. After the latest close, points are available().",
      "Upcoming lists activity in the same window, income before expense on a shared day.",
    ],
    invariants: [
      "No second series. No client-side running total.",
      "Scheduled templates materialize planned rows so rent on the 3rd is visible before the bank posts.",
    ],
    code: ["backend/app/domain/projection.py", "frontend/src/components/CashFlowCard.jsx"],
  },
  {
    slug: "scheduled",
    title: "Scheduled templates",
    summary: "Templates write planned rows. The curve reads the rows.",
    why: [
      "If rent exists only as a template, the 9/3 dip is invisible. Materialize planned ledger rows on occurred_on.",
    ],
    how: [
      "Monthly + day_of_month. Materializer ensures a planned row per occurrence in the horizon. ON CONFLICT (scheduled_id, occurred_on).",
      "A nearby cleared bank row (same sign, within 3 days; exact amount, or within 5% when both are ≥ $100) fulfills leftover planned estimates — Cash App roommate rent drops the Roommate A/B line.",
      "NMR-283 (backlog) is the management UI: edit, pause, stop future planned without deleting history.",
    ],
    invariants: [
      "occurred_on comes from the server, not the client.",
      "Pause must be able to drop unposted planned rows.",
      "The cleared bank amount wins. Planned estimates do not double-count.",
    ],
    code: ["backend/app/domain/scheduled.py"],
  },
  {
    slug: "envelopes",
    title: "Envelopes / RTA",
    summary: "YNAB-shaped. Income minus assigned is ready to assign.",
    why: [
      "Cash-flow answers “can I cover the bills.” Envelopes answer “where is this month’s money supposed to go.” They share the ledger; they do not share a formula with available().",
    ],
    how: [
      "RTA = inflow (amount > 0 in the month, occurred_on) + leftover prior RTA − sum(assigned).",
      "Spent is the sum of outflow splits (entry amount < 0) in that category for the month. Inflows stay in RTA. Remaining = assigned − spent.",
    ],
    invariants: [
      "Do not invent a second spent function for MCP.",
      "Pink is brand, never overspent. Overspent is coral.",
    ],
    code: ["backend/app/domain/budget_math.py", "frontend/src/pages/BudgetPage.jsx"],
  },
  {
    slug: "import",
    title: "Import / idempotency",
    summary: "Writes are batched. import_key + client_id is the no-op.",
    why: [
      "A 40-line statement must be one call. Replaying it must not double cash.",
    ],
    how: [
      "POST /api/ledger/batch. Duplicate (account_id, import_key, client_id) returns existing ids.",
      "V1 migrate used import_key v1-migrate. Example Bank used bank-personal-checking-…. Same bank charge can exist twice with different payee strings.",
    ],
    invariants: [
      "Max 100 entries per batch.",
      "occurred_on required unless the batch has exactly one row (defaults to today).",
    ],
    code: ["backend/app/domain/ledger.py", "mcp-server/src/tools.py"],
  },
  {
    slug: "mcp",
    title: "MCP",
    summary: "Thin HTTP client. Sixteen tools. No second balance.",
    why: [
      "V1 grew a 50-tool catalog that invented numbers. V2 MCP copies HTTP.",
    ],
    how: [
      "get_snapshot.upcoming comes from GET /api/projection. available/projected from GET /api/accounts/{id}/balance.",
      "Deletes are confirm-gated. Automation token is is_automation, not a human role.",
    ],
    invariants: [
      "If MCP disagrees with HTTP, MCP is wrong.",
      "No Plaid tools.",
    ],
    code: ["mcp-server/src/server.py", "mcp-server/src/client.py"],
  },
  {
    slug: "category-matching",
    title: "Category matching",
    summary: "Rules first. RAG suggests. Confirm writes.",
    why: [
      "Loose contains rules (Cash App, Walgreens) replayed over categorized history and overwrote splits. Direction and amount windows came later and were not enough.",
      "Personal became the catch-all. New merchants got nothing or the wrong global rule.",
    ],
    how: [
      "Splits are the category on a row. V1 stored category on the ledger row; migrate copies that as a split when ledger_splits is empty.",
      "NMR-287 Slice A: category_rules (contains/equals/starts_with, amount window, credit/debit, priority). Apply only when the row has no splits.",
      "NMR-291 Slice B: retrieve similar categorized rows and suggest. Confirm writes the split and may mint an equals rule. Suggest never writes.",
      "Never replay rules over already-categorized rows. Default retag scope if we add one: Personal + uncategorized only.",
    ],
    invariants: [
      "Rules are the matcher for stable merchants (Publix → Groceries).",
      "RAG does not replace rules. RAG explains and handles first-seen payees.",
    ],
    code: ["backend/app/domain/categories.py", "Linear NMR-287"],
  },
  {
    slug: "rag",
    title: "Offline full RAG",
    summary: "Retrieve then generate. Local models. Never write money.",
    why: [
      "Vote-only retrieval is not RAG. Full RAG retrieves cited ledger rows, then a local instruct model writes from those citations.",
      "NMR-236 eval: retrieval 87% vs merchant-modal 65% on 3,445 V1 rows. The lift is first-seen payees. Wawa/Amazon stay ~0.61–0.68 — suggest only.",
      "The corpus is a bank ledger. Offline after one model download: no API keys, no egress.",
    ],
    how: [
      "Retrieve: user-scoped neighbours from ledger_embeddings (local hash of payee + amount). Top-5, same-sign preferred. ILIKE if embed is down.",
      "Generate: local Ollama on 127.0.0.1 (the configured local model, already on disk). JSON: category, reason, citation_ids. Ledger list stays vote-fast; selecting a row calls POST /api/rag/suggest.",
      "grounded_response: empty evidence → unknown; citation_ids must be a subset of retrieved ids.",
      "POST /api/rag/suggest is read-only (wrote: false). POST /api/rag/confirm writes the split and may mint an equals rule.",
      "NMR-297 / NMR-313: POST /api/rag/suggest-month retrieves last month's assignment history (including mid-month revisions), or last month's current envelopes when history is empty (V1 migrate). Confirm writes only through PUT /api/envelopes.",
      "Degrade: generator down → vote (categories) or copy last assigned (month); embed down → lexical retrieve / rules only. No last-month envelopes → empty month plan. No cloud APIs.",
    ],
    invariants: [
      "The generator never answers available() or projected() or Ready to Assign. RTA stays in backend/app/domain/budget_math.py.",
      "The generator never writes ledger_entries or envelopes. Suggest is wrote: false.",
      "Month citations are history or envelope ids. Never invent envelope totals.",
      "No global history fallback (that would leak another household).",
    ],
    code: [
      "backend/app/domain/rag.py",
      "backend/app/domain/budget_plan.py",
      "backend/app/routers/rag.py",
      "backend/tests/test_rag.py",
    ],
  },
];

export function topicBySlug(slug) {
  return topics.find((topic) => topic.slug === slug) || null;
}
