import { setupServer } from "msw/node";
import { http, HttpResponse } from "msw";

export const server = setupServer(
  http.get("/api/auth/me", () =>
    HttpResponse.json({
      id: 1,
      username: "viewer",
      email: "viewer@example.com",
      role: "viewer",
      is_active: true,
      created_at: "2026-09-01T00:00:00Z",
    }),
  ),
  http.get("/api/accounts", () => HttpResponse.json({ accounts: [] })),
  http.get("/api/accounts/:id/balance", ({ request }) =>
    HttpResponse.json({
      available: "0.00",
      projected: "0.00",
      as_of: new URL(request.url).searchParams.get("as_of"),
    }),
  ),
  http.get("/api/debts", () => HttpResponse.json({ debts: [] })),
  http.get("/api/ops/backup", () => new HttpResponse(null, { status: 404 })),
  http.get("/api/ops/build", () =>
    HttpResponse.json({
      version: null,
      build_date: null,
      database: "ok",
      backup: { status: "none", last_success_at: null },
    }),
  ),
  http.get("/api/connection", () =>
    HttpResponse.json({
      lan_url: "http://10.0.0.42:3010",
      lan_urls: ["http://10.0.0.42:3010"],
      bind: "127.0.0.1",
      frontend_port: 3010,
      auth_required: true,
      public_internet: false,
      posture:
        "NMR listens on this computer only. Set NMR_BIND_HOST=0.0.0.0 to open it on home wifi. Sign-in still required.",
    }),
  ),
  http.get("/api/ledger", () => HttpResponse.json({ entries: [], limit: 50, capped: false })),
  http.get("/api/reconciliation", () =>
    HttpResponse.json({
      ending_balance: "0.00",
      available: "0.00",
      gap: "0.00",
      unmatched_planned: [],
    }),
  ),
  http.get("/api/scheduled", () => HttpResponse.json({ scheduled: [] })),
  http.get("/api/runway", () =>
    HttpResponse.json({ periods: [], cash_floor: null, payday: null }),
  ),
  http.get("/api/projection", () => HttpResponse.json({ points: [], upcoming: [] })),
  http.get("/api/envelopes", () => HttpResponse.json({ envelopes: [], ready_to_assign: "0.00" })),
  http.get("/api/categories", () => HttpResponse.json({ categories: [] })),
  http.get("/api/floor/policy", () =>
    HttpResponse.json({
      emergency_floor: "1000.00",
      cash_floor: "1000.00",
      checking_threshold: "1500.00",
      sweep_step: "500.00",
      opening_amount: "50.00",
      opening_on: "2026-10-01",
    }),
  ),
  http.get("/api/floor/line", () =>
    HttpResponse.json({
      cap: "1500.00",
      opening: "50.00",
      opening_on: "2026-10-01",
      safe_to_spend_floor: "1000.00",
      pay_period_end: null,
      steps: [],
      points: [],
    }),
  ),
  http.get("/api/floor", () =>
    HttpResponse.json({
      account_name: "Personal Checking",
      balance: "50.00",
      checking_available: "0.00",
      sweep_reminder: null,
      opening: { amount: "50.00", effective_on: "2026-10-01", applies: true },
      policy: {
        emergency_floor: "1000.00",
        cash_floor: "1000.00",
        checking_threshold: "1500.00",
        sweep_step: "500.00",
      },
      transfers: [],
      projection: [],
    }),
  ),
  http.get("/api/category-rules", () => HttpResponse.json({ rules: [] })),
  http.post("/api/projection/apply", () =>
    HttpResponse.json({ account_id: 1, dry_run: false, would_retire: [], retired: [] }),
  ),
  http.delete("/api/ledger/:id", () => HttpResponse.json({ deleted: true })),
  http.post("/api/rag/suggest", () =>
    HttpResponse.json({
      ok: false,
      category: "",
      reason: "",
      citation_ids: [],
      model_available: false,
      wrote: false,
    }),
  ),
);
