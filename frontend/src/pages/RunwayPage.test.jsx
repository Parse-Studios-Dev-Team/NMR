import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { SWRConfig } from "swr";
import { MemoryRouter } from "react-router-dom";
import { http, HttpResponse } from "msw";
import RunwayPage from "./RunwayPage.jsx";
import { server } from "../test/server.js";

function renderRunway() {
  return render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <MemoryRouter>
        <RunwayPage />
      </MemoryRouter>
    </SWRConfig>,
  );
}

const runway = {
  account_id: 1,
  as_of: "2026-11-11",
  horizon_days: 90,
  through: "2027-02-09",
  step: "week",
  cash_floor: "50.00",
  starting_balance: "4807.13",
  first_below_floor: { date: "2027-01-01", projected: "-715.40" },
  low_point: { date: "2027-01-03", projected: "-2484.19" },
  periods: [
    {
      start: "2026-11-11",
      end: "2026-11-17",
      projected: "7900.00",
      low: "4807.13",
      label: "CALM",
    },
    {
      start: "2027-01-01",
      end: "2027-01-07",
      projected: "-1900.00",
      low: "-2484.19",
      label: "SHORT",
    },
  ],
  variable_spend: [{ category: "Groceries", weekly_average: "126.40", lookback_days: 90 }],
  envelopes: [],
};

test("owner runway shows exact dollars, the first date below the floor, and week labels", async () => {
  server.use(
    http.get("/api/accounts", () =>
      HttpResponse.json({
        accounts: [{ id: 1, name: "Personal Checking", type: "checking", active: true }],
      }),
    ),
    http.get("/api/runway", () => HttpResponse.json(runway)),
  );
  renderRunway();
  expect(await screen.findByTestId("runway-starting")).toHaveTextContent("$4,807.13");
  expect(screen.getByTestId("runway-first-below")).toHaveTextContent("-$715.40");
  expect(screen.getByTestId("runway-first-below")).toHaveTextContent("Fri Jan 1");
  expect(screen.getByTestId("runway-low-point")).toHaveTextContent("-$2,484.19");
  expect(screen.getByTestId("runway-first-below")).toHaveTextContent("First below $50.00");
  const periods = screen.getAllByTestId("runway-period");
  expect(periods[0]).toHaveAttribute("data-label", "CALM");
  expect(periods[1]).toHaveAttribute("data-label", "SHORT");
  expect(screen.getByTestId("runway-variable")).toHaveTextContent("Groceries $126.40 / week");
});

test("the shared payday dip replaces the longer runway low", async () => {
  server.use(
    http.get("/api/accounts", () =>
      HttpResponse.json({
        accounts: [{ id: 1, name: "Personal Checking", type: "checking", active: true }],
      }),
    ),
    http.get("/api/runway", () =>
      HttpResponse.json({
        ...runway,
        payday: {
          left_to_assign: "1600.00",
          cash_floor: "50.00",
          next_dip: { date: "2027-01-01", projected: "-632.58" },
          ok_until_payday: false,
          next_payday: "2026-12-15",
        },
      }),
    ),
  );
  renderRunway();
  expect(await screen.findByTestId("runway-low-point")).toHaveTextContent("-$632.58");
  expect(screen.getByTestId("runway-low-point")).toHaveTextContent("Fri Jan 1");
  expect(screen.getByTestId("runway-low-point")).not.toHaveTextContent("-$2,484.19");
  expect(screen.getByTestId("ok-until-payday")).toHaveTextContent("Short before payday");
});

test("survive until shows the total gap and the peak-gap date", async () => {
  const seen = [];
  server.use(
    http.get("/api/accounts", () =>
      HttpResponse.json({
        accounts: [{ id: 1, name: "Personal Checking", type: "checking", active: true }],
      }),
    ),
    http.get("/api/runway", ({ request }) => {
      const url = new URL(request.url);
      seen.push(url.search);
      const goal = url.searchParams.get("goal_date");
      return HttpResponse.json({
        ...runway,
        alerts: [],
        months: [],
        levers: [],
        goal: goal
          ? { date: goal, total_gap: "9492.91", peak_gap: "9492.91", peak_gap_date: "2027-02-09" }
          : null,
      });
    }),
  );
  const user = userEvent.setup();
  renderRunway();
  await screen.findByTestId("runway-starting");
  expect(screen.queryByTestId("runway-goal-gap")).not.toBeInTheDocument();
  await user.type(screen.getByTestId("runway-goal"), "2027-02-09");
  expect(await screen.findByTestId("runway-total-gap")).toHaveTextContent("$9,492.91");
  expect(screen.getByTestId("runway-peak-gap")).toHaveTextContent("Tue Feb 9");
  expect(seen.some((query) => query.includes("goal_date=2027-02-09"))).toBe(true);
});

test("shortfall months and levers show exact dollars and stay suggestions", async () => {
  server.use(
    http.get("/api/accounts", () =>
      HttpResponse.json({
        accounts: [{ id: 1, name: "Personal Checking", type: "checking", active: true }],
      }),
    ),
    http.get("/api/runway", () =>
      HttpResponse.json({
        ...runway,
        alerts: [],
        auto_apply: false,
        months: [
          { month: "2026-11", low: "800.00", shortfall: "0.00" },
          { month: "2026-12", low: "-1328.38", shortfall: "1378.38" },
        ],
        levers: [
          {
            kind: "hardship",
            category: "Debt",
            payee: "Chase Sapphire",
            impact: "95.00",
            note: "May qualify for hardship. Not applied.",
            applied: false,
          },
          {
            kind: "subscription",
            category: "Entertainment",
            payee: "Netflix",
            impact: "15.49",
            note: "Optional. Not applied.",
            applied: false,
          },
        ],
      }),
    ),
  );
  renderRunway();
  const months = await screen.findAllByTestId("runway-month");
  expect(months[1]).toHaveTextContent("2026-12");
  expect(months[1]).toHaveTextContent("$1,378.38");
  const levers = screen.getAllByTestId("runway-lever");
  expect(levers[0]).toHaveTextContent("Chase Sapphire");
  expect(levers[0]).toHaveTextContent("$95.00");
  expect(levers[1]).toHaveTextContent("Netflix");
  expect(levers[1]).toHaveTextContent("$15.49");
  expect(screen.getByTestId("runway-levers")).toHaveTextContent("Nothing is changed");
});

test("pattern cards render only the alerts that apply, with exact figures", async () => {
  server.use(
    http.get("/api/accounts", () =>
      HttpResponse.json({
        accounts: [{ id: 1, name: "Personal Checking", type: "checking", active: true }],
      }),
    ),
    http.get("/api/runway", () =>
      HttpResponse.json({
        ...runway,
        alerts: [
          { id: "envelopes_spent", days_left: 19, paychecks_left: 1 },
          {
            id: "essentials_underfunded",
            categories: [{ category: "Groceries", gap: "342.10" }],
          },
          { id: "rta_held_for_rent", ready_to_assign: "1600.00", next_rent: "1650.00" },
          { id: "shortfall_month", month: "2027-01", low: "-2597.61", short_months: 2 },
        ],
      }),
    ),
  );
  renderRunway();
  expect(await screen.findByTestId("runway-alert-envelopes_spent")).toHaveTextContent("19 days and 1 paycheck left");
  expect(screen.getByTestId("runway-alert-essentials_underfunded")).toHaveTextContent("Groceries is short $342.10");
  expect(screen.getByTestId("runway-alert-rta_held_for_rent")).toHaveTextContent("$1,600.00");
  expect(screen.getByTestId("runway-alert-rta_held_for_rent")).toHaveTextContent("$1,650.00");
  expect(screen.getByTestId("runway-alert-shortfall_month")).toHaveTextContent("2027-01");
  expect(screen.getByTestId("runway-alert-shortfall_month")).toHaveTextContent("-$2,597.61");
  expect(screen.queryByText(/discretionary/i)).not.toBeInTheDocument();
});

test("horizon and step are sent to the runway endpoint", async () => {
  const seen = [];
  server.use(
    http.get("/api/accounts", () =>
      HttpResponse.json({
        accounts: [{ id: 1, name: "Personal Checking", type: "checking", active: true }],
      }),
    ),
    http.get("/api/runway", ({ request }) => {
      seen.push(new URL(request.url).search);
      return HttpResponse.json(runway);
    }),
  );
  const user = userEvent.setup();
  renderRunway();
  await screen.findByTestId("runway-starting");
  await user.selectOptions(screen.getByLabelText("Step"), "pay_period");
  await user.clear(screen.getByTestId("runway-horizon"));
  await user.type(screen.getByTestId("runway-horizon"), "21");
  await screen.findByTestId("runway-starting");
  expect(seen.some((query) => query.includes("horizon_days=90") && query.includes("step=week"))).toBe(true);
  expect(seen.some((query) => query.includes("step=pay_period"))).toBe(true);
  expect(seen.some((query) => query.includes("horizon_days=21"))).toBe(true);
});
