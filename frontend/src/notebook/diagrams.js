export const mcpDiagram = {
  flow: [
    { title: "Agent", text: "asks for numbers & actions", accent: "pink" },
    { title: "MCP server", text: "16 tools only · thin wrapper", accent: "yellow" },
    { title: "HTTP API", text: "same routes the app already uses", accent: "teal" },
    { title: "The books", text: "one balance · source of truth", accent: "navy" },
  ],
  caption: "If MCP and HTTP disagree → HTTP wins. MCP never invents a second balance.",
  examples: [
    {
      id: "upcoming",
      steps: [
        "Agent calls get_snapshot.upcoming",
        "MCP hits GET /api/projection",
        "Books answer — MCP just relays",
      ],
      accent: "teal",
    },
    {
      id: "available",
      steps: [
        "Agent asks available/projected",
        "MCP hits GET /api/accounts/{id}/balance",
        "Same number the UI shows",
      ],
      accent: "pink",
    },
  ],
  guardrails: [
    { label: "Deletes", value: "confirm-gated" },
    { label: "Automation", value: "is_automation ≠ human role" },
    { label: "Plaid", value: "no Plaid tools in MCP" },
  ],
  why: "Why: V1 grew a 50-tool catalog that invented numbers. V2 MCP only copies HTTP.",
};

export const overviewDiagram = {
  flow: [
    { title: "Four screens", text: "Home · Ledger · Budget · Accounts", accent: "pink" },
    { title: "HTTP API", text: "SWR + axios → FastAPI", accent: "yellow" },
    { title: "One balance", text: "available() · projected()", accent: "teal" },
    { title: "Notebook", text: "arch-only · not a fifth page", accent: "navy" },
  ],
  caption: "Household users never see Notebook. Four screens stay the product.",
  examples: [
    {
      id: "home-balance",
      steps: [
        "Home asks for cash",
        "GET /api/accounts/{id}/balance",
        "Same available() MCP uses",
      ],
      accent: "teal",
    },
    {
      id: "notebook-gate",
      steps: [
        "Arch opens /notebook",
        "Role gate: arch or super_admin",
        "Viewer is sent home",
      ],
      accent: "pink",
    },
  ],
  guardrails: [
    { label: "Amounts", value: "negative out · positive in" },
    { label: "Plaid", value: "no Plaid, no CSV port" },
    { label: "Totals", value: "no client-side running total" },
  ],
  why: "Why: V1 grew a second dashboard and a second balance. V2 is four screens.",
};

export const rolesDiagram = {
  flow: [
    { title: "Household", text: "owner · editor · viewer", accent: "pink" },
    { title: "Write gates", text: "editor ≠ record_statement", accent: "yellow" },
    { title: "Automation", text: "is_automation is a flag", accent: "teal" },
    { title: "arch", text: "owner writes + Notebook", accent: "navy" },
  ],
  caption: "Six human roles. Automation is not a role. MCP uses the same HTTP user.",
  examples: [
    {
      id: "editor-statement",
      steps: [
        "Editor posts a ledger row",
        "Allowed — editor writes ledger",
        "record_statement → 403",
      ],
      accent: "teal",
    },
    {
      id: "admin-list",
      steps: [
        "Admin opens the user list",
        "Household roles only",
        "is_automation user is omitted",
      ],
      accent: "pink",
    },
  ],
  guardrails: [
    { label: "super_admin", value: "last one cannot be demoted" },
    { label: "arch", value: "not a user-manager" },
    { label: "MCP", value: "no second permission matrix" },
  ],
  why: "Why: V1 had five household roles. V2 kept them so admin can run a house without a second MCP path.",
};

export const balanceDiagram = {
  flow: [
    { title: "Statement S", text: "latest period_end ≤ as_of", accent: "pink" },
    { title: "Cleared", text: "after period_end through as_of", accent: "yellow" },
    { title: "Processing", text: "bank import, no posted_on, ≤ today", accent: "teal" },
    { title: "available()", text: "projected() adds household planned", accent: "navy" },
  ],
  caption: "available is bank-like. projected adds household planned. One function — if two callers disagree, the caller is wrong.",
  examples: [
    {
      id: "tesla",
      steps: [
        "Tesla Supercharge imported, no posted_on",
        "Status is planned (Processing)",
        "Dips available — already in the bank's cash",
      ],
      accent: "teal",
    },
    {
      id: "verizon",
      steps: [
        "Sep 26 Verizon is planned",
        "occurred_on is still in the future",
        "projected only — available unchanged",
      ],
      accent: "pink",
    },
  ],
  guardrails: [
    { label: "No statement", value: "ending 0 · unbounded past" },
    { label: "Future planned", value: "does not change available" },
    { label: "Callers", value: "HTTP, MCP, and UI all call this" },
  ],
  why: "Why: V1 had cached current_balance, checkpoints, and helpers that disagreed.",
};

export const statementsDiagram = {
  flow: [
    { title: "Bank document", text: "period_end + ending_balance", accent: "pink" },
    { title: "record_statement", text: "upsert by import_key or period_end", accent: "yellow" },
    { title: "available()", text: "latest close ≤ as_of", accent: "teal" },
    { title: "Reconcile", text: "gap ≠ 0 → fix the ledger", accent: "navy" },
  ],
  caption: "The bank is a document. record_statement does not invent cash.",
  examples: [
    {
      id: "upsert",
      steps: [
        "POST /api/statements",
        "Match import_key or period_end",
        "Opening and close both stay",
      ],
      accent: "teal",
    },
    {
      id: "gap",
      steps: [
        "Reconciliation lists unmatched planned",
        "and post-statement cleared",
        "Gap ≠ 0 means fix the ledger, not the ending",
      ],
      accent: "pink",
    },
  ],
  guardrails: [
    { label: "Seed", value: "no silent overwrite" },
    { label: "Editor", value: "cannot record_statement" },
    { label: "v1", value: "do not invent opening from current_balance" },
  ],
  why: "Why: Setting a balance in a form that overwrites a cache is how V1 drifted.",
};

export const ledgerDiagram = {
  flow: [
    { title: "Two dates", text: "occurred_on + posted_on", accent: "pink" },
    { title: "Import", text: "Date → posted_on · Processing → today", accent: "yellow" },
    { title: "Status", text: "Cleared · Processing · Planned", accent: "teal" },
    { title: "Books", text: "signed amounts · splits", accent: "navy" },
  ],
  caption: "Two dates, both stored. Never parse dates from payee text. planned ≠ always Processing.",
  examples: [
    {
      id: "processing",
      steps: [
        "Bank row has no posting date",
        "Import as planned, occurred_on = today",
        "Counts in available — already in the bank's cash",
      ],
      accent: "teal",
    },
    {
      id: "future-planned",
      steps: [
        "Scheduled rent, occurred_on in the future",
        "UI shows Planned (muted)",
        "Projection only — available unchanged",
      ],
      accent: "pink",
    },
  ],
  guardrails: [
    { label: "Sign", value: "negative = out · positive = in" },
    { label: "Duplicates", value: "dismiss_duplicate_pair forgets forever" },
    { label: "Dates", value: "never parse from the memo" },
  ],
  why: "Why: Banks post later than the purchase. V2 stores both dates.",
};

export const projectionDiagram = {
  flow: [
    { title: "Today", text: "available(today) is the start", accent: "pink" },
    { title: "Walk as_of", text: "today → horizon (default 30)", accent: "yellow" },
    { title: "projected()", text: "every point is the same function", accent: "teal" },
    { title: "One curve", text: "upcoming lists the same window", accent: "navy" },
  ],
  caption: "One curve. Every point is projected(account, as_of). No second series.",
  examples: [
    {
      id: "forward",
      steps: [
        "GET /api/projection",
        "Walks today → horizon",
        "Each point is projected(account, as_of)",
      ],
      accent: "teal",
    },
    {
      id: "lookback",
      steps: [
        "Backward Year is the last 365 days",
        "Through a statement walks the bank document",
        "v1-migrate copies stay off that curve",
      ],
      accent: "pink",
    },
  ],
  guardrails: [
    { label: "Series", value: "no second curve" },
    { label: "Client", value: "no running total in the UI" },
    { label: "Templates", value: "materialize planned so rent shows" },
  ],
  why: "Why: V1 drew Cash Balance and a Budget Projection that went red while cash was fine.",
};

export const scheduledDiagram = {
  flow: [
    { title: "Template", text: "monthly + day_of_month", accent: "pink" },
    { title: "Materializer", text: "ON CONFLICT (scheduled_id, occurred_on)", accent: "yellow" },
    { title: "Planned row", text: "occurred_on from the server", accent: "teal" },
    { title: "Fulfill", text: "nearby cleared bank row wins", accent: "navy" },
  ],
  caption: "Templates write planned rows. The curve reads the rows — not the templates.",
  examples: [
    {
      id: "rent",
      steps: [
        "Rent template, day_of_month = 3",
        "Materializer writes a planned row",
        "9/3 dip is visible before the bank posts",
      ],
      accent: "teal",
    },
    {
      id: "cash-app",
      steps: [
        "Cash App roommate rent clears",
        "Same sign, within 3 days",
        "Fulfills the leftover Roommate A/B estimate",
      ],
      accent: "pink",
    },
  ],
  guardrails: [
    { label: "Dates", value: "occurred_on comes from the server" },
    { label: "Pause", value: "must drop unposted planned rows" },
    { label: "Amount", value: "cleared bank amount wins" },
  ],
  why: "Why: If rent exists only as a template, the 9/3 dip is invisible.",
};

export const envelopesDiagram = {
  flow: [
    { title: "Inflow", text: "amount > 0 this month", accent: "pink" },
    { title: "RTA", text: "inflow + leftover − assigned", accent: "yellow" },
    { title: "Assigned", text: "where this month's money goes", accent: "teal" },
    { title: "Remaining", text: "assigned − spent (outflow splits)", accent: "navy" },
  ],
  caption: "YNAB-shaped. Envelopes share the ledger with cash-flow; they do not share available().",
  examples: [
    {
      id: "rta",
      steps: [
        "Paycheck posts (amount > 0)",
        "RTA = inflow + leftover prior RTA − assigned",
        "Inflows stay in RTA — not spent",
      ],
      accent: "teal",
    },
    {
      id: "spent",
      steps: [
        "Grocery split on an outflow",
        "Spent is sum of outflow splits",
        "Remaining = assigned − spent",
      ],
      accent: "pink",
    },
  ],
  guardrails: [
    { label: "MCP", value: "no second spent function" },
    { label: "Pink", value: "brand, never overspent" },
    { label: "Overspent", value: "coral" },
  ],
  why: "Why: Cash-flow answers “can I cover the bills.” Envelopes answer “where is this month’s money supposed to go.”",
};

export const importDiagram = {
  flow: [
    { title: "Batch", text: "POST /api/ledger/batch", accent: "pink" },
    { title: "Key", text: "account_id + import_key + client_id", accent: "yellow" },
    { title: "Replay", text: "duplicate returns existing ids", accent: "teal" },
    { title: "Books", text: "one call · no double cash", accent: "navy" },
  ],
  caption: "Writes are batched. Replaying a 40-line statement must not double cash.",
  examples: [
    {
      id: "replay",
      steps: [
        "POST /api/ledger/batch",
        "Same (account_id, import_key, client_id)",
        "Returns existing ids — no-op",
      ],
      accent: "teal",
    },
    {
      id: "double-payee",
      steps: [
        "v1-migrate copies a charge",
        "Example Bank import copies the same charge",
        "Different payee strings — two rows can exist",
      ],
      accent: "pink",
    },
  ],
  guardrails: [
    { label: "Size", value: "max 100 entries per batch" },
    { label: "occurred_on", value: "required unless the batch is one row" },
    { label: "Replay", value: "must not double cash" },
  ],
  why: "Why: A 40-line statement must be one call. Replaying it must not double cash.",
};

export const categoryMatchingDiagram = {
  flow: [
    { title: "New row", text: "no splits yet", accent: "pink" },
    { title: "Rules", text: "contains / equals / starts_with", accent: "yellow" },
    { title: "RAG suggest", text: "first-seen payees · wrote: false", accent: "teal" },
    { title: "Confirm", text: "writes the split · may mint equals", accent: "navy" },
  ],
  caption: "Rules first. RAG suggests. Confirm writes. Never replay over categorized rows.",
  examples: [
    {
      id: "publix",
      steps: [
        "New Publix row has no splits",
        "Equals/contains rule matches",
        "Split written: Groceries",
      ],
      accent: "teal",
    },
    {
      id: "first-seen",
      steps: [
        "First-seen payee, no rule",
        "RAG suggests from similar rows",
        "Confirm writes the split — suggest never writes",
      ],
      accent: "pink",
    },
  ],
  guardrails: [
    { label: "Replay", value: "never over already-categorized rows" },
    { label: "Rules", value: "matcher for stable merchants" },
    { label: "RAG", value: "does not replace rules" },
  ],
  why: "Why: Loose contains rules replayed over categorized history and overwrote splits.",
};

export const ragDiagram = {
  flow: [
    { title: "Retrieve", text: "user-scoped neighbours · top-5", accent: "pink" },
    { title: "Generate", text: "local Ollama · cited JSON", accent: "yellow" },
    { title: "Suggest", text: "POST /api/rag/suggest · wrote: false", accent: "teal" },
    { title: "Confirm", text: "writes split or envelopes", accent: "navy" },
  ],
  caption: "Retrieve then generate. Local models. The generator never answers available() or projected() or Ready to Assign.",
  examples: [
    {
      id: "suggest-row",
      steps: [
        "Select a ledger row",
        "POST /api/rag/suggest",
        "wrote: false · citation_ids ⊂ retrieved",
      ],
      accent: "teal",
    },
    {
      id: "suggest-month",
      steps: [
        "POST /api/rag/suggest-month",
        "Retrieves last month's history or current envelopes",
        "Confirm writes only through PUT /api/envelopes",
      ],
      accent: "pink",
    },
  ],
  guardrails: [
    { label: "Money", value: "never answers available / projected / RTA" },
    { label: "Writes", value: "suggest is wrote: false" },
    { label: "Scope", value: "no global history fallback" },
  ],
  why: "Why: Vote-only retrieval is not RAG. Full RAG retrieves cited rows, then a local model writes from those citations.",
};

const diagramsBySlug = {
  overview: overviewDiagram,
  roles: rolesDiagram,
  balance: balanceDiagram,
  statements: statementsDiagram,
  ledger: ledgerDiagram,
  projection: projectionDiagram,
  scheduled: scheduledDiagram,
  envelopes: envelopesDiagram,
  import: importDiagram,
  mcp: mcpDiagram,
  "category-matching": categoryMatchingDiagram,
  rag: ragDiagram,
};

export function diagramForSlug(slug) {
  return diagramsBySlug[slug] ?? null;
}
