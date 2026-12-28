import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { SWRConfig } from "swr";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { http, HttpResponse } from "msw";
import { addUtcDays, todayIso } from "../projectionRange.js";
import BillsPage from "./BillsPage.jsx";
import CashFlowPage from "./CashFlowPage.jsx";
import { server } from "../test/server.js";

function ownerMe() {
  return http.get("/api/auth/me", () =>
    HttpResponse.json({ id: 2, username: "owner", email: "owner@example.com", role: "owner", is_active: true }),
  );
}

function renderRoute(path) {
  return render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/cash-flow" element={<CashFlowPage />} />
          <Route path="/scheduled" element={<BillsPage />} />
        </Routes>
      </MemoryRouter>
    </SWRConfig>,
  );
}

function seedProjection(today) {
  const payday = addUtcDays(today, 11);
  const bill1 = addUtcDays(today, 3);
  const bill2 = addUtcDays(today, 6);
  const afterBill = addUtcDays(today, 15);

  server.use(
    ownerMe(),
    http.get("/api/accounts", () =>
      HttpResponse.json({
        accounts: [{ id: 1, name: "Personal Checking", type: "checking", active: true }],
      }),
    ),
    http.get("/api/accounts/1/balance", () =>
      HttpResponse.json({ available: "4000.00", posted: "4000.00", projected: "4000.00" }),
    ),
    http.get("/api/floor/policy", () =>
      HttpResponse.json({
        emergency_floor: "1000.00",
        cash_floor: "100.00",
        checking_threshold: "1500.00",
        sweep_step: "500.00",
        opening_amount: "50.00",
        opening_on: "2026-10-01",
      }),
    ),
    http.get("/api/runway", () =>
      HttpResponse.json({
        cash_floor: "100.00",
        payday: { next_payday: payday },
        payday_dates: [payday],
      }),
    ),
    http.get("/api/scheduled", () =>
      HttpResponse.json({
        scheduled: [
          { id: 10, payee: "Electric Co", amount: "-140.00", cadence: "monthly", next_date: bill1, active: true, category: "Utilities" },
        ],
      }),
    ),
    http.get("/api/projection", ({ request }) => {
      const to = new URL(request.url).searchParams.get("to") || addUtcDays(today, 30);
      const totalDays = Math.max(14, Math.round((Date.parse(`${to}T00:00:00Z`) - Date.parse(`${today}T00:00:00Z`)) / 86400000));
      const points = Array.from({ length: totalDays + 1 }, (_, d) => {
        let bal = 4000;
        if (d >= 3) bal -= 140;
        if (d >= 6) bal -= 128;
        if (d >= 11) bal += 2450;
        if (d >= 15) bal -= 80;
        return { date: addUtcDays(today, d), projected: bal.toFixed(2) };
      });
      return HttpResponse.json({
        today,
        from: today,
        to,
        points,
        upcoming: [
          { id: 1, date: bill1, payee: "Electric Co", amount: "-140.00", status: "planned", scheduled_id: 10, category: "Utilities" },
          { id: 2, date: bill2, payee: "Car Insurance", amount: "-128.00", status: "planned", scheduled_id: null, category: "Insurance" },
          { id: 3, date: payday, payee: "Payroll", amount: "2450.00", status: "planned", scheduled_id: 12, category: "Income" },
          { id: 4, date: afterBill, payee: "Internet Co", amount: "-80.00", status: "planned", scheduled_id: 13, category: "Utilities" },
        ],
        projected_occurrences: [],
        overdue: [],
        processing: [],
      });
    }),
  );
}

test("Cash Flow page displays incoming, outflows, net cushion, and range switcher with zero Accountant strip", async () => {
  const today = todayIso();
  seedProjection(today);
  const user = userEvent.setup();
  renderRoute("/cash-flow");

  expect(await screen.findByTestId("cash-in")).toHaveTextContent("$2,450");
  expect(screen.getByTestId("cash-out")).toHaveTextContent("$268");
  expect(screen.getByTestId("cf-pinch")).toHaveTextContent("$3,732");
  expect(screen.queryByTestId("cashflow-accountant-strip")).not.toBeInTheDocument();

  await user.click(screen.getByRole("button", { name: "30d" }));
  expect(screen.getByRole("button", { name: "30d" })).toHaveAttribute("aria-pressed", "true");
});

test("Scheduled Bills includes recurring + non-recurring outflows before payday and supports creating a schedule", async () => {
  const today = todayIso();
  seedProjection(today);
  const posts = [];
  server.use(
    http.post("/api/scheduled", async ({ request }) => {
      const body = await request.json();
      posts.push(body);
      return HttpResponse.json({ id: 99, ...body, active: true });
    }),
  );

  const user = userEvent.setup();
  renderRoute("/scheduled");

  // 140 + 128 = 268 due before payday (both scheduled Electric Co + non-recurring Car Insurance)
  expect(await screen.findByTestId("bills-pre-total")).toHaveTextContent("$268");
  expect(screen.getByTestId("bills-post-total")).toHaveTextContent("$80");

  await user.click(screen.getByRole("button", { name: /\+ add schedule/i }));
  const drawer = await screen.findByTestId("schedule-edit-drawer");
  await user.type(within(drawer).getByLabelText(/payee/i), "Water Utility");
  await user.type(within(drawer).getByLabelText(/amount/i), "55.00");
  await user.click(within(drawer).getByRole("button", { name: /save schedule/i }));

  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0]).toMatchObject({ payee: "Water Utility", amount: "-55.00", cadence: "monthly" });
});
