import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { SWRConfig } from "swr";
import { MemoryRouter } from "react-router-dom";
import { http, HttpResponse } from "msw";
import HomePage from "./HomePage.jsx";
import { ConnectionProvider } from "../offline/ConnectionContext.jsx";
import { CTA_SYNC, CTA_WAIT } from "../offline/copy.js";
import { SNAPSHOT_STORAGE_KEY } from "../offline/snapshotStore.js";
import { projectionWindow, todayIso } from "../projectionRange.js";
import { scheduledStatusLabel } from "../scheduledDisplay.js";
import { NMR } from "../theme.js";
import { freezeAppToday, monthEdgeCases, releaseAppToday } from "../test/freezeAppToday.js";
import { server } from "../test/server.js";

const september2026Edges = monthEdgeCases(2026, 9);

function ownerMe() {
  return http.get("/api/auth/me", () =>
    HttpResponse.json({
      id: 2,
      username: "owner",
      email: "owner@example.com",
      role: "owner",
      is_active: true,
      created_at: "2026-09-01T00:00:00Z",
    }),
  );
}

async function openScheduleDrawer(user) {
  const listDialog = await openScheduledList(user);
  await user.click(within(listDialog).getByRole("button", { name: /new schedule/i }));
  return screen.getByRole("dialog", { name: /new schedule/i });
}

async function openScheduledList(user) {
  await user.click(screen.getByRole("button", { name: /scheduled transactions/i }));
  return screen.getByRole("dialog", { name: /^scheduled$/i });
}

async function openLeftoverList(user) {
  await user.click(screen.getByRole("button", { name: /leftover money/i }));
  return screen.getByRole("dialog", { name: /^leftover$/i });
}

function renderHome(initialEntries = ["/"]) {
  return render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <MemoryRouter initialEntries={initialEntries}>
        <HomePage />
      </MemoryRouter>
    </SWRConfig>,
  );
}

test("home does not treat a failed accounts request as empty", async () => {
  server.use(
    http.get("/api/accounts", () =>
      HttpResponse.json({ detail: "Unauthorized" }, { status: 401 }),
    ),
  );

  renderHome();
  expect(await screen.findByText(/could not load accounts/i)).toBeInTheDocument();
  expect(screen.queryByText(/no accounts yet/i)).not.toBeInTheDocument();
});

test("home shows no accounts yet when the list is empty", async () => {
  server.use(http.get("/api/accounts", () => HttpResponse.json({ accounts: [] })));

  renderHome();
  expect(await screen.findByText(/no accounts yet/i)).toBeInTheDocument();
});

test("home available and rta match the http snapshot", async () => {
  server.use(
    http.get("/api/accounts", () =>
      HttpResponse.json({
        accounts: [{ id: 1, name: "Checking", type: "checking", active: true }],
      }),
    ),
    http.get("/api/accounts/1/balance", () =>
      HttpResponse.json({
        available: "987.50",
        projected: "800.00",
        period_end: "2026-08-01",
        ending_balance: "1000.00",
      }),
    ),
    http.get("/api/envelopes", () =>
      HttpResponse.json({
        account_id: 1,
        month: "2026-08",
        ready_to_assign: "1000.00",
        envelopes: [
          { category: "Groceries", assigned: "200.00", spent: "220.00", remaining: "-20.00" },
        ],
      }),
    ),
    http.get("/api/projection", () =>
      HttpResponse.json({
        points: [
          { date: "2026-08-01", projected: "987.50" },
          { date: "2026-08-02", projected: "950.00" },
          { date: "2026-08-03", projected: "800.00" },
        ],
        upcoming: [
          { date: "2026-08-03", payee: "Reimbursement", amount: "1454.68", projected: "3365.34" },
          { date: "2026-08-03", payee: "Rent", amount: "-2100.00", projected: "800.00" },
        ],
        summary: {
          low_point: { date: "2026-08-03", projected: "800.00" },
          first_negative: null,
          inflow: "0.00",
          outflow: "-2100.00",
        },
      }),
    ),
  );

  renderHome();
  expect(await screen.findByTestId("available")).toHaveTextContent("$987.50");
  expect(screen.getByTestId("available")).toHaveClass("nmr-hero-money");
  expect(screen.getByTestId("rta")).toHaveTextContent("$1,000.00");
  expect(screen.getByTestId("rta")).toHaveClass("nmr-hero-money");
  expect(screen.getByRole("heading", { name: "Home" })).toHaveClass("nmr-page-title");
  expect(screen.getByRole("heading", { name: /projected/i })).toBeInTheDocument();
  expect(screen.getByTestId("low-point")).toHaveTextContent("$800.00 · Mon Aug 3");
  expect(screen.getByTestId("next-dip-hero")).toHaveTextContent("Room to spend · $750.00");
  expect(screen.getByTestId("upcoming")).toHaveTextContent("Reimbursement");
  expect(screen.getByTestId("upcoming")).toHaveTextContent("$3,365.34");
  expect(screen.getByTestId("upcoming")).toHaveTextContent("Rent");
  expect(screen.getByTestId("upcoming")).toHaveTextContent("$800.00");
  expect(screen.getAllByText(/groceries/i).length).toBeGreaterThan(0);
  expect(screen.queryByText(/weekend spend/i)).not.toBeInTheDocument();
  expect(screen.queryByText(/agent note/i)).not.toBeInTheDocument();
  expect(screen.queryByRole("heading", { name: /hire/i })).not.toBeInTheDocument();
  expect(screen.queryByRole("heading", { name: /shop/i })).not.toBeInTheDocument();
});

test("home explains available vs ready to assign as different piles", async () => {
  server.use(
    http.get("/api/accounts", () =>
      HttpResponse.json({
        accounts: [{ id: 1, name: "Checking", type: "checking", active: true }],
      }),
    ),
    http.get("/api/accounts/1/balance", () =>
      HttpResponse.json({
        available: "58.80",
        projected: "58.80",
        period_end: null,
        ending_balance: "0.00",
      }),
    ),
    http.get("/api/envelopes", () =>
      HttpResponse.json({
        account_id: 1,
        month: "2026-09",
        ready_to_assign: "9824.65",
        envelopes: [],
      }),
    ),
    http.get("/api/projection", () => HttpResponse.json({ points: [], upcoming: [] })),
  );

  renderHome();
  expect(await screen.findByTestId("available")).toHaveTextContent("58.80");
  expect(screen.getByTestId("rta")).toHaveTextContent("$9,824.65");
  expect(screen.getByTestId("available-hint")).toHaveTextContent(
    /spendable cash in this account right now/i,
  );
  expect(screen.getByTestId("rta-hint")).toHaveTextContent(
    /budget dollars not yet put into envelopes this month/i,
  );
  expect(screen.getByTestId("available-rta-explain")).toHaveTextContent(
    /not the same pile of money/i,
  );
  expect(screen.getByTestId("available-wallet")).toBeInTheDocument();
  expect(screen.getByTestId("wallet-icon")).toBeInTheDocument();
  expect(screen.getByTestId("available-chip-spendable")).toHaveTextContent("Spendable now");
  expect(screen.getByTestId("available-chip-floor")).toHaveTextContent("Above floor");
  expect(screen.getByTestId("available-card")).toHaveStyle({ minHeight: "240px" });
  expect(screen.getByTestId("rta-card")).toHaveStyle({ minHeight: "240px" });
  expect(getComputedStyle(screen.getByTestId("available-card")).borderLeftWidth).not.toBe("6px");
  expect(getComputedStyle(screen.getByTestId("available-card")).borderLeftColor).not.toBe(
    "rgb(252, 234, 7)",
  );
  expect(screen.queryByText(/income this month/i)).not.toBeInTheDocument();
  expect(screen.queryByText(/budgeted/i)).not.toBeInTheDocument();
  expect(screen.queryByText(/rollover/i)).not.toBeInTheDocument();
});

test("home available chips adapt when below floor or not spendable", async () => {
  server.use(
    ...homeHandlers({
      available: "18.47",
      readyToAssign: "100.00",
      envelopes: [],
    }),
  );

  const { unmount } = renderHome();
  expect(await screen.findByTestId("available")).toHaveTextContent("18.47");
  expect(screen.getByTestId("available-chip-spendable")).toHaveTextContent("Spendable now");
  expect(screen.getByTestId("available-chip-floor")).toHaveTextContent("Below floor");
  expect(getComputedStyle(screen.getByTestId("available-card")).borderLeftWidth).not.toBe("6px");
  unmount();

  server.use(...homeHandlers({ available: "0.00", readyToAssign: "100.00", envelopes: [] }));
  renderHome();
  expect(await screen.findByTestId("available")).toHaveTextContent("0.00");
  expect(screen.getByTestId("available-chip-spendable")).toHaveTextContent("Not spendable");
  expect(screen.getByTestId("available-chip-floor")).toHaveTextContent("Below floor");
});

test("home available status twin pairs height with balanced rta and keeps rta yellow rail", async () => {
  server.use(
    ...homeHandlers({
      available: "107.65",
      envelopes: [
        {
          category: "Groceries",
          originally_budgeted: "200.00",
          added_mid_month: "0.00",
          assigned: "200.00",
          spent: "20.00",
          remaining: "180.00",
        },
      ],
    }),
  );

  renderHome();
  expect(await screen.findByTestId("available")).toHaveTextContent("107.65");
  expect(screen.getByTestId("available")).toHaveClass("nmr-hero-money");
  expect(screen.getByTestId("available-wallet")).toBeInTheDocument();
  expect(screen.getByTestId("available-chip-spendable")).toHaveTextContent("Spendable now");
  expect(screen.getByTestId("available-chip-floor")).toHaveTextContent("Above floor");
  expect(screen.getByTestId("rta")).toHaveTextContent("All assigned");
  expect(screen.getByTestId("available-card")).toHaveStyle({ minHeight: "240px" });
  expect(screen.getByTestId("rta-card")).toHaveStyle({ minHeight: "240px" });
  expect(screen.getByTestId("rta-card")).toHaveStyle({
    borderLeft: `6px solid ${NMR.yellow}`,
  });
  expect(getComputedStyle(screen.getByTestId("available-card")).borderLeftWidth).not.toBe("6px");
});

test("home negative rta says overassigned not unassigned", async () => {
  server.use(
    ...homeHandlers({
      readyToAssign: "-90.00",
      envelopes: [
        {
          category: "Dining out",
          originally_budgeted: "400.00",
          added_mid_month: "0.00",
          assigned: "400.00",
          spent: "490.00",
          remaining: "-90.00",
        },
      ],
    }),
  );

  renderHome();
  expect(await screen.findByTestId("rta")).toHaveTextContent("-$90.00");
  expect(screen.getByTestId("rta-hint")).toHaveTextContent(
    "Over-assigned this month · covering overspend",
  );
  expect(screen.queryByText(/not yet put into envelopes/i)).not.toBeInTheDocument();
  expect(screen.queryByText(/unassigned/i)).not.toBeInTheDocument();
  expect(screen.queryByText("All assigned")).not.toBeInTheDocument();
  expect(screen.queryByTestId("rta-balanced-chip")).not.toBeInTheDocument();
});

test("home balanced rta matches budget celebration copy", async () => {
  server.use(
    ...homeHandlers({
      envelopes: [
        {
          category: "Groceries",
          originally_budgeted: "200.00",
          added_mid_month: "0.00",
          assigned: "200.00",
          spent: "20.00",
          remaining: "180.00",
        },
      ],
    }),
  );

  renderHome();
  expect(await screen.findByText("All assigned")).toBeInTheDocument();
  expect(screen.getByTestId("rta")).toHaveTextContent("All assigned");
  expect(screen.getByTestId("rta")).toHaveClass("nmr-hero-money");
  expect(screen.getByTestId("rta-hint")).toHaveTextContent("Nothing left to place this month.");
  expect(screen.getByTestId("rta-balanced-chip")).toHaveTextContent("Balanced · $0 to assign");
  expect(screen.getByTestId("rta-balanced-check")).toBeInTheDocument();
  expect(screen.getByTestId("rta")).not.toHaveTextContent("0.00");
  expect(screen.queryByText("0.00")).not.toBeInTheDocument();
  expect(screen.queryByText(/not yet put into envelopes/i)).not.toBeInTheDocument();
  expect(screen.queryByText(/unassigned/i)).not.toBeInTheDocument();
});

test("home available and rta heroes use one grouped dollar format", async () => {
  server.use(
    ...homeHandlers({
      available: "6574.54",
      readyToAssign: "9824.65",
      envelopes: [],
    }),
  );

  renderHome();
  expect(await screen.findByTestId("available")).toHaveTextContent("$6,574.54");
  expect(screen.getByTestId("available")).toHaveClass("nmr-hero-money");
  expect(screen.getByTestId("rta")).toHaveTextContent("$9,824.65");
  expect(screen.getByTestId("rta")).toHaveClass("nmr-hero-money");
  expect(screen.getByTestId("available")).not.toHaveTextContent("6574.54");
  expect(screen.getByTestId("rta")).not.toHaveTextContent("9824.65");
});

function homeHandlers({
  envelopes,
  month = "2026-09",
  available = "500.00",
  readyToAssign = "0.00",
} = {}) {
  return [
    http.get("/api/accounts", () =>
      HttpResponse.json({
        accounts: [{ id: 1, name: "Checking", type: "checking", active: true }],
      }),
    ),
    http.get("/api/accounts/1/balance", () =>
      HttpResponse.json({ available, projected: available }),
    ),
    http.get("/api/envelopes", () =>
      HttpResponse.json({
        account_id: 1,
        month,
        ready_to_assign: readyToAssign,
        envelopes,
      }),
    ),
    http.get("/api/projection", () => HttpResponse.json({ points: [], upcoming: [] })),
  ];
}

const unfundedAtm = {
  category: "ATM",
  originally_budgeted: "0.00",
  added_mid_month: "0.00",
  assigned: "0.00",
  spent: "0.00",
  remaining: "0.00",
};

const leftoverDining = {
  category: "Dining",
  originally_budgeted: "100.00",
  added_mid_month: "0.00",
  assigned: "100.00",
  spent: "90.00",
  remaining: "10.00",
};

const leftoverInsurance = {
  category: "Insurance",
  originally_budgeted: "300.00",
  added_mid_month: "0.00",
  assigned: "300.00",
  spent: "270.00",
  remaining: "30.00",
};

const overspentPet = {
  category: "Pet",
  originally_budgeted: "0.00",
  added_mid_month: "0.00",
  assigned: "0.00",
  spent: "50.00",
  remaining: "-50.00",
};

test("home leftover is quiet empty when remaining is on track", async () => {
  server.use(
    ...homeHandlers({
      envelopes: [
        {
          category: "Groceries",
          originally_budgeted: "200.00",
          added_mid_month: "0.00",
          assigned: "200.00",
          spent: "20.00",
          remaining: "180.00",
        },
      ],
    }),
  );

  const user = userEvent.setup();
  renderHome();
  expect(await screen.findByTestId("available")).toHaveTextContent("$500.00");
  expect(screen.queryByRole("heading", { name: /^leftover$/i })).not.toBeInTheDocument();
  expect(screen.queryByText(/tight/i)).not.toBeInTheDocument();
  const dialog = await openLeftoverList(user);
  expect(within(dialog).getByTestId("leftover-empty")).toBeInTheDocument();
  expect(within(dialog).queryByText(/groceries/i)).not.toBeInTheDocument();
  expect(within(dialog).queryByRole("button", { name: /trim/i })).not.toBeInTheDocument();
});

test("home leftover excludes zero-assigned remaining zero", async () => {
  server.use(...homeHandlers({ envelopes: [unfundedAtm, leftoverDining] }));

  const user = userEvent.setup();
  renderHome();
  expect(await screen.findByTestId("available")).toHaveTextContent("500.00");
  const dialog = await openLeftoverList(user);
  expect(within(dialog).getByTestId("leftover-row-Dining")).toHaveTextContent("Dining");
  expect(within(dialog).queryByText(/atm/i)).not.toBeInTheDocument();
});

test("home leftover excludes overspent", async () => {
  server.use(...homeHandlers({ envelopes: [overspentPet] }));

  const user = userEvent.setup();
  renderHome();
  expect(await screen.findByTestId("available")).toHaveTextContent("500.00");
  const dialog = await openLeftoverList(user);
  expect(within(dialog).getByTestId("leftover-empty")).toBeInTheDocument();
  expect(within(dialog).queryByText(/pet/i)).not.toBeInTheDocument();
  expect(within(dialog).queryByText(/-50.00/)).not.toBeInTheDocument();
});

const cashAppPayback = {
  category: "Cash App Payback",
  originally_budgeted: "368.32",
  added_mid_month: "0.00",
  assigned: "368.32",
  spent: "368.32",
  remaining: "0.00",
  spent_cleared: "0.00",
  spent_planned: "368.32",
};

test("home leftover excludes allocated remaining zero filled by planned", async () => {
  server.use(...homeHandlers({ envelopes: [cashAppPayback, leftoverDining] }));

  const user = userEvent.setup();
  renderHome();
  expect(await screen.findByTestId("available")).toHaveTextContent("500.00");
  const dialog = await openLeftoverList(user);
  expect(within(dialog).getByTestId("leftover-row-Dining")).toBeInTheDocument();
  expect(within(dialog).queryByText(/cash app payback/i)).not.toBeInTheDocument();
});

test("home leftover is quiet empty when only allocated remaining zeros remain", async () => {
  server.use(...homeHandlers({ envelopes: [cashAppPayback] }));

  const user = userEvent.setup();
  renderHome();
  expect(await screen.findByTestId("available")).toHaveTextContent("$500.00");
  expect(screen.queryByRole("heading", { name: /^leftover$/i })).not.toBeInTheDocument();
  const dialog = await openLeftoverList(user);
  expect(within(dialog).getByTestId("leftover-empty")).toBeInTheDocument();
  expect(within(dialog).queryByText(/cash app payback/i)).not.toBeInTheDocument();
});

test("home leftover is quiet empty when only unfunded zeros remain", async () => {
  server.use(
    ...homeHandlers({
      envelopes: [
        unfundedAtm,
        {
          category: "Healthcare",
          originally_budgeted: "0.00",
          added_mid_month: "0.00",
          assigned: "200.00",
          spent: "0.00",
          remaining: "0.00",
        },
      ],
    }),
  );

  const user = userEvent.setup();
  renderHome();
  expect(await screen.findByTestId("available")).toHaveTextContent("$500.00");
  expect(screen.queryByRole("heading", { name: /^leftover$/i })).not.toBeInTheDocument();
  const dialog = await openLeftoverList(user);
  expect(within(dialog).getByTestId("leftover-empty")).toBeInTheDocument();
  expect(within(dialog).queryByText(/atm/i)).not.toBeInTheDocument();
  expect(within(dialog).queryByText(/healthcare/i)).not.toBeInTheDocument();
});

test("home leftover drawer lists remaining and trims it back to ready to assign", async () => {
  const puts = [];
  server.use(
    ownerMe(),
    ...homeHandlers({ envelopes: [leftoverInsurance] }),
    http.put("/api/envelopes", async ({ request }) => {
      const body = await request.json();
      puts.push(body);
      return HttpResponse.json({
        account_id: 1,
        month: body.month,
        ready_to_assign: "30.00",
        envelopes: [{ ...leftoverInsurance, assigned: body.assigned, spent: "270.00", remaining: "0.00" }],
      });
    }),
  );

  const user = userEvent.setup();
  renderHome();
  expect(await screen.findByText("All assigned")).toBeInTheDocument();
  expect(screen.getByTestId("rta")).toHaveTextContent("All assigned");
  expect(screen.getByTestId("low-pill-Insurance")).toHaveTextContent(/LOW · INSURANCE/i);
  expect(screen.queryByText(/tight/i)).not.toBeInTheDocument();
  const dialog = await openLeftoverList(user);
  expect(dialog).toHaveAccessibleName("Leftover");
  expect(within(dialog).getByTestId("drawer-subtitle")).toHaveTextContent(
    "Remaining you can return to Ready to assign",
  );
  const row = within(dialog).getByTestId("leftover-row-Insurance");
  expect(row).toHaveTextContent("Insurance");
  expect(row).toHaveTextContent("$30.00");
  expect(within(dialog).queryByRole("button", { name: /trim all/i })).not.toBeInTheDocument();
  await user.click(within(row).getByRole("button", { name: /^trim$/i }));
  expect(puts).toHaveLength(1);
  expect(puts[0]).toMatchObject({
    account_id: 1,
    category: "Insurance",
    assigned: "270.00",
  });
  expect(await screen.findByTestId("rta")).toHaveTextContent("30.00");
});

function twoAccountHomeHandlers() {
  return [
    http.get("/api/accounts", () =>
      HttpResponse.json({
        accounts: [
          { id: 1, name: "Checking", type: "checking", active: true },
          { id: 2, name: "Savings", type: "savings", active: true },
        ],
      }),
    ),
    http.get("/api/accounts/1/balance", () =>
      HttpResponse.json({ available: "987.50", projected: "800.00" }),
    ),
    http.get("/api/accounts/2/balance", () =>
      HttpResponse.json({ available: "250.00", projected: "240.00" }),
    ),
    http.get("/api/envelopes", ({ request }) => {
      const accountId = new URL(request.url).searchParams.get("account_id");
      if (accountId === "2") {
        return HttpResponse.json({
          account_id: 2,
          month: "2026-09",
          ready_to_assign: "50.00",
          envelopes: [],
        });
      }
      return HttpResponse.json({
        account_id: 1,
        month: "2026-09",
        ready_to_assign: "1000.00",
        envelopes: [
          { category: "Groceries", assigned: "200.00", spent: "220.00", remaining: "-20.00" },
        ],
      });
    }),
    http.get("/api/projection", ({ request }) => {
      const accountId = new URL(request.url).searchParams.get("account_id");
      if (accountId === "2") {
        return HttpResponse.json({
          points: [{ date: "2026-09-02", projected: "240.00" }],
          upcoming: [],
          summary: {
            low_point: { date: "2026-09-02", projected: "240.00" },
            first_negative: null,
            inflow: "0.00",
            outflow: "0.00",
          },
        });
      }
      return HttpResponse.json({
        points: [{ date: "2026-09-02", projected: "950.00" }],
        upcoming: [],
        summary: {
          low_point: { date: "2026-09-02", projected: "950.00" },
          first_negative: null,
          inflow: "0.00",
          outflow: "0.00",
        },
      });
    }),
  ];
}

test("home account switcher loads the selected account snapshot", async () => {
  server.use(...twoAccountHomeHandlers());
  const user = userEvent.setup();
  renderHome();
  expect(await screen.findByTestId("available")).toHaveTextContent("$987.50");
  expect(screen.getByTestId("rta")).toHaveTextContent("$1,000.00");
  expect(screen.getByTestId("low-point")).toHaveTextContent("950.00");

  await user.selectOptions(screen.getByLabelText(/^account$/i), "2");

  expect(await screen.findByTestId("available")).toHaveTextContent("250.00");
  expect(screen.getByTestId("rta")).toHaveTextContent("50.00");
  expect(screen.getByTestId("low-point")).toHaveTextContent("240.00");
  expect(sessionStorage.getItem("nmr.accountId")).toBe("2");
});

test("home restores the account stored in sessionStorage", async () => {
  sessionStorage.setItem("nmr.accountId", "2");
  server.use(...twoAccountHomeHandlers());
  renderHome();
  expect(await screen.findByTestId("available")).toHaveTextContent("250.00");
  expect(screen.getByTestId("rta")).toHaveTextContent("50.00");
  expect(screen.getByLabelText(/^account$/i)).toHaveDisplayValue("Savings");
});

test("home lists scheduled templates from http", async () => {
  server.use(
    http.get("/api/accounts", () =>
      HttpResponse.json({
        accounts: [{ id: 1, name: "Checking", type: "checking", active: true }],
      }),
    ),
    http.get("/api/accounts/1/balance", () =>
      HttpResponse.json({ available: "987.50", projected: "800.00" }),
    ),
    http.get("/api/envelopes", () =>
      HttpResponse.json({ ready_to_assign: "1000.00", envelopes: [] }),
    ),
    http.get("/api/projection", () => HttpResponse.json({ points: [], upcoming: [] })),
    http.get("/api/scheduled", () =>
      HttpResponse.json({
        scheduled: [
          { id: 4, payee: "Rent", amount: "-2100.00", day_of_month: 3, cadence: "monthly", active: true },
        ],
      }),
    ),
  );

  const user = userEvent.setup();
  renderHome();
  expect(await screen.findByTestId("available")).toHaveTextContent("987.50");
  expect(screen.queryByText("Rent")).not.toBeInTheDocument();
  expect(screen.queryByRole("heading", { name: /^scheduled$/i })).not.toBeInTheDocument();
  const dialog = await openScheduledList(user);
  const rent = { id: 4, payee: "Rent", amount: "-2100.00", day_of_month: 3, cadence: "monthly", active: true };
  expect(within(dialog).getByTestId("drawer-subtitle")).toHaveTextContent("Checking · monthly");
  expect(within(dialog).getByRole("button", { name: /^all$/i })).toHaveAttribute("aria-pressed", "true");
  expect(within(dialog).getByRole("button", { name: /^active$/i })).toHaveAttribute("aria-pressed", "false");
  expect(within(dialog).getByRole("button", { name: /^paused$/i })).toHaveAttribute("aria-pressed", "false");
  expect(within(dialog).getByText("Rent")).toBeInTheDocument();
  expect(within(dialog).getByText("-2100.00")).toBeInTheDocument();
  expect(within(dialog).getByTestId("scheduled-row-4")).toHaveTextContent("Monthly");
  expect(within(dialog).getByTestId("scheduled-row-4")).toHaveTextContent(scheduledStatusLabel(rent));
  expect(within(dialog).getByTestId("scheduled-row-4")).not.toHaveTextContent("Active");
  expect(within(dialog).queryByText(/day 3/i)).not.toBeInTheDocument();
  expect(within(dialog).queryByRole("button", { name: /save scheduled/i })).not.toBeInTheDocument();
  expect(within(dialog).queryByLabelText(/^payee/i)).not.toBeInTheDocument();
});

test("home lists paused templates muted with planned occurrences", async () => {
  server.use(
    http.get("/api/accounts", () =>
      HttpResponse.json({
        accounts: [{ id: 1, name: "Checking", type: "checking", active: true }],
      }),
    ),
    http.get("/api/accounts/1/balance", () =>
      HttpResponse.json({ available: "987.50", projected: "800.00" }),
    ),
    http.get("/api/envelopes", () =>
      HttpResponse.json({ ready_to_assign: "1000.00", envelopes: [] }),
    ),
    http.get("/api/projection", () => HttpResponse.json({ points: [], upcoming: [] })),
    http.get("/api/scheduled", () =>
      HttpResponse.json({
        scheduled: [
          {
            id: 46,
            payee: "Roommate A",
            amount: "1100.00",
            day_of_month: 3,
            cadence: "monthly",
            category: "Income",
            active: false,
            occurrences: [{ occurred_on: "2026-09-03", status: "planned" }],
          },
          {
            id: 99,
            payee: "Roommate A/B Rent & Utilities",
            amount: "1454.68",
            day_of_month: 3,
            cadence: "monthly",
            category: "Income",
            active: true,
            occurrences: [{ occurred_on: "2026-09-03", status: "planned" }],
          },
        ],
      }),
    ),
  );

  const user = userEvent.setup();
  renderHome();
  expect(await screen.findByTestId("available")).toHaveTextContent("987.50");
  const dialog = await openScheduledList(user);
  const paused = within(dialog).getByTestId("scheduled-row-46");
  expect(paused).toHaveTextContent("Roommate A");
  expect(paused).toHaveTextContent("Paused");
  expect(paused).toHaveTextContent("Income");
  expect(paused).not.toHaveTextContent("Next");
  expect(paused).toHaveStyle({ color: "var(--nmr-muted)", backgroundColor: "rgb(248, 241, 225)" });
  const active = within(dialog).getByTestId("scheduled-row-99");
  expect(active).toHaveTextContent("Roommate A/B Rent & Utilities");
  expect(active).toHaveTextContent(
    scheduledStatusLabel({
      id: 99,
      payee: "Roommate A/B Rent & Utilities",
      amount: "1454.68",
      day_of_month: 3,
      cadence: "monthly",
      category: "Income",
      active: true,
      occurrences: [{ occurred_on: "2026-09-03", status: "planned" }],
    }),
  );
  expect(active).not.toHaveTextContent("Paused");
  expect(active).not.toHaveTextContent("Active");
});

test("home year range asks for a year window and lists the running balance", async () => {
  const requestedTo = [];
  server.use(
    http.get("/api/accounts", () =>
      HttpResponse.json({
        accounts: [{ id: 1, name: "Checking", type: "checking", active: true }],
      }),
    ),
    http.get("/api/accounts/1/balance", () =>
      HttpResponse.json({ available: "2500.00", projected: "2500.00" }),
    ),
    http.get("/api/envelopes", () =>
      HttpResponse.json({ ready_to_assign: "0.00", envelopes: [] }),
    ),
    http.get("/api/projection", ({ request }) => {
      const to = new URL(request.url).searchParams.get("to");
      requestedTo.push(to);
      const start = new Date(`${to || "2026-10-02"}T00:00:00Z`);
      const yearEnd = new Date("2027-08-01T00:00:00Z");
      if (to && start >= yearEnd) {
        return HttpResponse.json({
          points: [
            { date: "2026-09-02", projected: "2500.00" },
            { date: "2027-03-03", projected: "1848.17" },
          ],
          upcoming: [
            {
              date: "2027-03-03",
              payee: "Acme Property",
              amount: "-2500.00",
              projected: "1848.17",
            },
          ],
          summary: {
            low_point: { date: "2027-03-03", projected: "1848.17" },
            first_negative: null,
            inflow: "0.00",
            outflow: "-2500.00",
          },
        });
      }
      return HttpResponse.json({
        points: [{ date: "2026-09-02", projected: "2500.00" }],
        upcoming: [
          {
            date: "2026-09-03",
            payee: "Acme Property",
            amount: "-2100.00",
            projected: "-217.17",
          },
        ],
        summary: {
          low_point: { date: "2026-09-03", projected: "-217.17" },
          first_negative: { date: "2026-09-03", projected: "-217.17" },
          inflow: "0.00",
          outflow: "-2100.00",
        },
      });
    }),
  );

  const user = userEvent.setup();
  renderHome();
  expect(await screen.findByTestId("upcoming")).toHaveTextContent("Thu Sep 3");
  expect(screen.getByTestId("upcoming")).toHaveTextContent("-$217.17");
  expect(screen.getByRole("button", { name: /^month$/i })).toHaveAttribute("aria-pressed", "true");

  await user.click(screen.getByRole("button", { name: /^year$/i }));

  expect(await screen.findByTestId("upcoming")).toHaveTextContent("Wed Mar 3");
  expect(screen.getByTestId("upcoming")).toHaveTextContent("$1,848.17");
  expect(screen.getByTestId("low-point")).toHaveTextContent("$1,848.17");
  expect(requestedTo.some((value) => value && value >= "2027-08-01")).toBe(true);
});

test("home backward year asks for the last 365 days through today", async () => {
  const requested = [];
  server.use(
    http.get("/api/accounts", () =>
      HttpResponse.json({
        accounts: [{ id: 1, name: "Checking", type: "checking", active: true }],
      }),
    ),
    http.get("/api/accounts/1/balance", () =>
      HttpResponse.json({ available: "2500.00", projected: "2500.00" }),
    ),
    http.get("/api/envelopes", () =>
      HttpResponse.json({ ready_to_assign: "0.00", envelopes: [] }),
    ),
    http.get("/api/projection", ({ request }) => {
      const url = new URL(request.url);
      requested.push({
        from: url.searchParams.get("from"),
        to: url.searchParams.get("to"),
      });
      const expected = projectionWindow(todayIso(), "backward", "year");
      if (url.searchParams.get("from") === expected.from) {
        return HttpResponse.json({
          from: expected.from,
          to: expected.to,
          points: [
            { date: "2026-01-01", projected: "800.00" },
            { date: "2026-09-02", projected: "2500.00" },
          ],
          history: [
            {
              account_id: 1,
              date: "2026-08-31",
              payee: "ACME PAYROLL",
              amount: "1800.00",
              projected: "2500.00",
            },
          ],
          upcoming: [],
          summary: {
            low_point: { date: "2026-01-01", projected: "800.00" },
            first_negative: null,
            inflow: "1800.00",
            outflow: "0.00",
          },
        });
      }
      return HttpResponse.json({
        points: [{ date: "2026-09-02", projected: "2500.00" }],
        upcoming: [],
        summary: {
          low_point: { date: "2026-09-02", projected: "2500.00" },
          first_negative: null,
          inflow: "0.00",
          outflow: "0.00",
        },
      });
    }),
  );

  const user = userEvent.setup();
  renderHome();
  expect(await screen.findByRole("button", { name: /^forward$/i })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  await user.click(screen.getByRole("button", { name: /^backward$/i }));
  await user.click(screen.getByRole("button", { name: /^year$/i }));
  expect(await screen.findByTestId("upcoming")).toHaveTextContent("ACME PAYROLL");
  expect(screen.getByTestId("upcoming")).toHaveTextContent("$2,500.00");
  const expected = projectionWindow(todayIso(), "backward", "year");
  expect(requested.some((row) => row.from === expected.from && row.to === expected.to)).toBe(
    true,
  );
});

test("home scheduled drawer posts next_date and lists the new row at the top", async () => {
  const posts = [];
  let templates = [
    {
      id: 4,
      payee: "Internet",
      amount: "-80.00",
      day_of_month: 1,
      cadence: "monthly",
      next_date: "2026-10-01",
      active: true,
    },
  ];
  let points = [{ date: "2026-09-02", projected: "950.00" }];
  let summary = {
    low_point: { date: "2026-09-02", projected: "950.00" },
    first_negative: null,
    inflow: "0.00",
    outflow: "0.00",
  };
  server.use(
    ownerMe(),
    http.get("/api/accounts", () =>
      HttpResponse.json({
        accounts: [{ id: 1, name: "Checking", type: "checking", active: true }],
      }),
    ),
    http.get("/api/accounts/1/balance", () =>
      HttpResponse.json({ available: "987.50", projected: "800.00" }),
    ),
    http.get("/api/envelopes", () =>
      HttpResponse.json({ ready_to_assign: "1000.00", envelopes: [] }),
    ),
    http.get("/api/categories", () =>
      HttpResponse.json({
        categories: [
          { id: 1, name: "Housing" },
          { id: 2, name: "Groceries" },
        ],
      }),
    ),
    http.get("/api/projection", () => HttpResponse.json({ points, upcoming: [], summary })),
    http.get("/api/scheduled", () => HttpResponse.json({ scheduled: templates })),
    http.post("/api/scheduled", async ({ request }) => {
      const body = await request.json();
      posts.push(body);
      const created = {
        id: 12,
        payee: body.payee,
        amount: body.amount,
        cadence: body.cadence,
        next_date: body.next_date,
        day_of_month: body.day_of_month ?? null,
        category: body.category,
        active: true,
      };
      templates = [created, ...templates];
      points = [
        { date: "2026-09-02", projected: "950.00" },
        { date: "2026-09-03", projected: "800.00" },
      ];
      summary = {
        low_point: { date: "2026-09-03", projected: "800.00" },
        first_negative: null,
        inflow: "0.00",
        outflow: "-2100.00",
      };
      return HttpResponse.json(created);
    }),
  );

  const user = userEvent.setup();
  renderHome();
  expect(await screen.findByTestId("available")).toHaveTextContent("987.50");
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(screen.queryByLabelText(/^payee/i)).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /new schedule/i })).not.toBeInTheDocument();

  const dialog = await openScheduleDrawer(user);
  expect(within(dialog).getByLabelText(/^cadence$/i)).toHaveValue("monthly");
  expect(within(dialog).getByLabelText(/next date/i)).toHaveValue(todayIso());
  expect(within(dialog).queryByRole("button", { name: /cancel/i })).not.toBeInTheDocument();
  expect(within(dialog).queryByLabelText(/^account$/i)).not.toBeInTheDocument();

  await user.type(within(dialog).getByLabelText(/^payee/i), "Rent");
  await user.type(within(dialog).getByLabelText(/^amount/i), "-2100.5");
  await user.tab();
  expect(within(dialog).getByLabelText(/^amount/i)).toHaveValue("-2100.50");
  await user.clear(within(dialog).getByLabelText(/^amount/i));
  await user.type(within(dialog).getByLabelText(/^amount/i), "-2100.00");
  await user.selectOptions(within(dialog).getByLabelText(/^category$/i), "Housing");
  await user.click(within(dialog).getByRole("button", { name: /save schedule/i }));

  expect(posts).toHaveLength(1);
  expect(posts[0]).toEqual({
    account_id: 1,
    payee: "Rent",
    amount: "-2100.00",
    cadence: "monthly",
    next_date: todayIso(),
    category: "Housing",
  });
  const listDialog = screen.getByRole("dialog", { name: /^scheduled$/i });
  const list = within(listDialog).getByTestId("scheduled-list");
  const rows = within(list).getAllByTestId(/scheduled-row-/);
  expect(rows[0]).toHaveTextContent("Rent");
  expect(rows[0]).toHaveTextContent("-2100.00");
  expect(within(rows[0]).getByTestId("scheduled-icon")).toHaveAttribute("width", "20");
  expect(rows[0]).toHaveTextContent("Monthly · Housing");
  expect(rows[0]).toHaveTextContent(scheduledStatusLabel({ cadence: "monthly", next_date: todayIso(), active: true }));
  expect(within(rows[0]).getByRole("switch")).toHaveAttribute("aria-checked", "true");
  expect(within(rows[0]).getByRole("button", { name: /^edit$/i })).toBeInTheDocument();
  expect(within(rows[0]).getByRole("button", { name: /^delete$/i })).toBeInTheDocument();
  expect(within(rows[0]).queryByRole("button", { name: /^pause$/i })).not.toBeInTheDocument();
  expect(within(listDialog).queryByRole("button", { name: /stop future/i })).not.toBeInTheDocument();
  expect(rows[1]).toHaveTextContent("Internet");
  expect(await screen.findByTestId("low-point")).toHaveTextContent("800.00");
});

test("a new paycheck schedule saved with the defaults starts a pay period", async () => {
  const posts = [];
  server.use(
    ownerMe(),
    http.get("/api/accounts", () =>
      HttpResponse.json({
        accounts: [{ id: 1, name: "Checking", type: "checking", active: true }],
      }),
    ),
    http.get("/api/accounts/1/balance", () =>
      HttpResponse.json({ available: "400.00", projected: "400.00" }),
    ),
    http.get("/api/envelopes", () =>
      HttpResponse.json({ ready_to_assign: "0.00", envelopes: [] }),
    ),
    http.get("/api/categories", () =>
      HttpResponse.json({ categories: [{ id: 4, name: "Income" }] }),
    ),
    http.get("/api/projection", () => HttpResponse.json({ points: [], upcoming: [], summary: {} })),
    http.get("/api/scheduled", () => HttpResponse.json({ scheduled: [] })),
    http.post("/api/scheduled", async ({ request }) => {
      const body = await request.json();
      posts.push(body);
      return HttpResponse.json({ id: 9, ...body, active: true, occurrences: [] });
    }),
  );

  const user = userEvent.setup();
  renderHome();
  expect(await screen.findByTestId("available")).toHaveTextContent("400.00");
  const dialog = await openScheduleDrawer(user);
  expect(within(dialog).getByLabelText(/what kind of money/i)).toHaveValue("");
  await user.type(within(dialog).getByLabelText(/^payee/i), "Paycheck");
  await user.type(within(dialog).getByLabelText(/^amount/i), "2000");
  expect(within(dialog).getByLabelText(/what kind of money/i)).toHaveValue("payroll");
  expect(within(dialog).getByTestId("schedule-preview")).toHaveTextContent(/paycheck of 2000/i);
  expect(within(dialog).getByText(/only paycheck and bonus start a new pay period/i)).toBeInTheDocument();
  await user.click(within(dialog).getByRole("button", { name: /save schedule/i }));
  expect(posts).toHaveLength(1);
  expect(posts[0].income_type).toBe("payroll");
  expect(posts[0].payee).toBe("Paycheck");
  expect(posts[0].amount).toBe("2000.00");
});

test("editing a schedule with no type does not save it as other", async () => {
  const patches = [];
  const paycheck = {
    id: 9,
    payee: "Paycheck",
    amount: "2000.00",
    cadence: "monthly",
    next_date: "2030-01-15",
    active: true,
    category: "Income",
    income_type: null,
    occurrences: [],
  };
  const sideGig = {
    id: 10,
    payee: "Side gig",
    amount: "50.00",
    cadence: "monthly",
    next_date: "2030-01-20",
    active: true,
    category: "",
    income_type: null,
    occurrences: [],
  };
  server.use(
    ...scheduledManageHandlers({
      templates: [paycheck, sideGig],
      projection: {
        points: [{ date: "2030-01-15", projected: "400.00" }],
        summary: { low_point: { date: "2030-01-15", projected: "400.00" } },
        upcoming: [],
      },
      onPatch: (body) => patches.push(body),
    }),
  );

  const user = userEvent.setup();
  renderHome();
  expect(await screen.findByTestId("available")).toBeInTheDocument();
  await openScheduledList(user);
  const paycheckRow = await screen.findByTestId("scheduled-row-9");
  await user.click(within(paycheckRow).getByRole("button", { name: /^edit$/i }));
  const dialog = screen.getByRole("dialog", { name: /edit schedule/i });
  expect(within(dialog).getByLabelText(/what kind of money/i)).toHaveValue("payroll");
  await user.click(within(dialog).getByRole("button", { name: /save schedule/i }));
  expect(patches.at(-1).income_type).toBe("payroll");

  const sideRow = await screen.findByTestId("scheduled-row-10");
  await user.click(within(sideRow).getByRole("button", { name: /^edit$/i }));
  const sideDialog = screen.getByRole("dialog", { name: /edit schedule/i });
  expect(within(sideDialog).getByLabelText(/what kind of money/i)).toHaveValue("other");
  await user.click(within(sideDialog).getByRole("button", { name: /save schedule/i }));
  expect(patches.at(-1).income_type).toBeUndefined();
});

test("home schedule drawer posts transfer_account_id for a linked transfer", async () => {
  const posts = [];
  server.use(
    ownerMe(),
    http.get("/api/accounts", () =>
      HttpResponse.json({
        accounts: [
          { id: 1, name: "Personal Checking", type: "checking", active: true },
          { id: 2, name: "Business Checking", type: "checking", active: true },
        ],
      }),
    ),
    http.get("/api/accounts/1/balance", () =>
      HttpResponse.json({ available: "987.50", projected: "800.00" }),
    ),
    http.get("/api/envelopes", () =>
      HttpResponse.json({ ready_to_assign: "1000.00", envelopes: [] }),
    ),
    http.get("/api/categories", () =>
      HttpResponse.json({ categories: [{ id: 3, name: "Transfer" }] }),
    ),
    http.get("/api/projection", () => HttpResponse.json({ points: [], upcoming: [], summary: {} })),
    http.get("/api/scheduled", () => HttpResponse.json({ scheduled: [] })),
    http.post("/api/scheduled", async ({ request }) => {
      const body = await request.json();
      posts.push(body);
      return HttpResponse.json({
        id: 83,
        ...body,
        active: true,
        occurrences: [],
      });
    }),
  );

  const user = userEvent.setup();
  renderHome();
  expect(await screen.findByTestId("available")).toHaveTextContent("987.50");
  const dialog = await openScheduleDrawer(user);
  const transferTo = within(dialog).getByLabelText(/^transfer to$/i);
  expect(transferTo.tagName).toBe("SELECT");
  expect(transferTo).toHaveValue("");
  expect(transferTo).toContainHTML("Business Checking");
  expect(transferTo).not.toContainHTML("Personal Checking");
  await user.type(within(dialog).getByLabelText(/^payee/i), "Transfer to Business Checking");
  await user.type(within(dialog).getByLabelText(/^amount/i), "-300.00");
  await user.selectOptions(within(dialog).getByLabelText(/^category$/i), "Transfer");
  await user.selectOptions(transferTo, "2");
  await user.click(within(dialog).getByRole("button", { name: /save schedule/i }));
  expect(posts).toEqual([
    {
      account_id: 1,
      payee: "Transfer to Business Checking",
      amount: "-300.00",
      cadence: "monthly",
      next_date: todayIso(),
      category: "Transfer",
      transfer_account_id: 2,
    },
  ]);
});

test("home schedule drawer escape discards a draft", async () => {
  server.use(
    ownerMe(),
    http.get("/api/accounts", () =>
      HttpResponse.json({
        accounts: [{ id: 1, name: "Checking", type: "checking", active: true }],
      }),
    ),
    http.get("/api/accounts/1/balance", () =>
      HttpResponse.json({ available: "987.50", projected: "800.00" }),
    ),
    http.get("/api/envelopes", () =>
      HttpResponse.json({ ready_to_assign: "1000.00", envelopes: [] }),
    ),
    http.get("/api/categories", () =>
      HttpResponse.json({ categories: [{ id: 1, name: "Housing" }] }),
    ),
    http.get("/api/projection", () => HttpResponse.json({ points: [], upcoming: [] })),
  );

  const user = userEvent.setup();
  renderHome();
  expect(await screen.findByTestId("available")).toHaveTextContent("987.50");
  await openScheduleDrawer(user);
  await user.type(screen.getByLabelText(/^payee/i), "Temp");
  await user.keyboard("{Escape}");
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  await openScheduleDrawer(user);
  expect(screen.getByLabelText(/^payee/i)).toHaveValue("");
  expect(screen.getByLabelText(/^cadence$/i)).toHaveValue("monthly");
  expect(screen.getByLabelText(/next date/i)).toHaveValue(todayIso());
});

test("home shows past due planned above upcoming and hides the section when empty", async () => {
  server.use(
    http.get("/api/accounts", () =>
      HttpResponse.json({
        accounts: [{ id: 1, name: "Checking", type: "checking", active: true }],
      }),
    ),
    http.get("/api/accounts/1/balance", () =>
      HttpResponse.json({ available: "1010.59", projected: "960.59" }),
    ),
    http.get("/api/envelopes", () =>
      HttpResponse.json({ ready_to_assign: "0.00", envelopes: [] }),
    ),
    http.get("/api/projection", () =>
      HttpResponse.json({
        points: [{ date: "2026-09-03", projected: "1010.59" }],
        overdue: [
          {
            date: "2026-09-01",
            payee: "Verizon Wireless",
            amount: "-422.25",
            projected: "1010.59",
          },
        ],
        upcoming: [
          {
            date: "2026-09-04",
            payee: "Wawa",
            amount: "-50.00",
            projected: "960.59",
          },
        ],
        summary: {
          low_point: { date: "2026-09-04", projected: "960.59" },
          first_negative: null,
          inflow: "0.00",
          outflow: "-50.00",
        },
      }),
    ),
  );

  renderHome();
  const overdue = await screen.findByTestId("overdue");
  expect(overdue).toHaveTextContent("Past due");
  expect(overdue).toHaveTextContent("Verizon Wireless");
  expect(overdue).toHaveTextContent("Tue Sep 1");
  expect(overdue).toHaveTextContent("-$422.25");
  expect(screen.getByTestId("upcoming")).toHaveTextContent("Wawa");
  expect(screen.getByTestId("upcoming")).not.toHaveTextContent("Verizon Wireless");
  expect(screen.getByTestId("upcoming")).not.toHaveTextContent("Past due");
  expect(screen.queryByTestId("processing")).not.toBeInTheDocument();
});

test("home shows processing above past due and does not file it under past due", async () => {
  server.use(
    http.get("/api/accounts", () =>
      HttpResponse.json({
        accounts: [{ id: 1, name: "Checking", type: "checking", active: true }],
      }),
    ),
    http.get("/api/accounts/1/balance", () =>
      HttpResponse.json({ available: "1004.70", projected: "924.70" }),
    ),
    http.get("/api/envelopes", () =>
      HttpResponse.json({ ready_to_assign: "0.00", envelopes: [] }),
    ),
    http.get("/api/projection", () =>
      HttpResponse.json({
        points: [{ date: "2026-09-05", projected: "924.70" }],
        processing: [
          {
            date: "2026-09-03",
            payee: "FUEL STOP #123",
            amount: "-8.00",
            projected: "1400.00",
          },
        ],
        overdue: [
          {
            date: "2026-09-01",
            payee: "Verizon Wireless",
            amount: "-422.25",
            projected: "1004.70",
          },
        ],
        upcoming: [
          {
            date: "2026-09-05",
            payee: "Spectrum",
            amount: "-80.00",
            projected: "924.70",
          },
        ],
        summary: {
          low_point: { date: "2026-09-05", projected: "924.70" },
          first_negative: null,
          inflow: "0.00",
          outflow: "-80.00",
        },
      }),
    ),
  );

  renderHome();
  const processing = await screen.findByTestId("processing");
  const overdue = screen.getByTestId("overdue");
  const upcoming = screen.getByTestId("upcoming");
  expect(processing).toHaveTextContent("Processing");
  expect(processing).toHaveTextContent("FUEL STOP #123");
  expect(processing).toHaveTextContent("-$8.00");
  expect(processing).toHaveTextContent("after $1,400.00");
  expect(overdue).toHaveTextContent("Past due");
  expect(overdue).toHaveTextContent("Verizon Wireless");
  expect(overdue).not.toHaveTextContent("MOBILE PURCHASE");
  expect(upcoming).toHaveTextContent("Spectrum");
  expect(upcoming).not.toHaveTextContent("MOBILE PURCHASE");
  expect(processing.compareDocumentPosition(overdue) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(overdue.compareDocumentPosition(upcoming) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
});

const groceriesOverspend = {
  category: "Groceries",
  originally_budgeted: "800.00",
  added_mid_month: "0.00",
  assigned: "800.00",
  spent: "1400.00",
  remaining: "-600.00",
};

const diningOverspend = {
  category: "Dining out",
  originally_budgeted: "400.00",
  added_mid_month: "0.00",
  assigned: "400.00",
  spent: "610.00",
  remaining: "-210.00",
};

test("home cover at zero rta is disabled and does not imply spending ready to assign", async () => {
  server.use(
    ownerMe(),
    ...homeHandlers({
      readyToAssign: "0.00",
      envelopes: [groceriesOverspend],
    }),
  );

  renderHome();
  expect(await screen.findByText("All assigned")).toBeInTheDocument();
  const strip = await screen.findByTestId("this-month");
  expect(strip).toHaveTextContent("Over by $600");
  const cover = screen.getByRole("button", { name: /cover \$600.00/i });
  expect(cover).toBeDisabled();
  expect(screen.getByTestId("issue-cover-hint-Groceries")).toHaveTextContent(/does not spend/i);
  expect(screen.getByTestId("issue-cover-hint-Groceries")).toHaveTextContent(/overspend/i);
  expect(screen.getByTestId("issue-cover-hint-Groceries")).toHaveStyle({ color: "var(--nmr-muted)" });
  expect(cover).not.toHaveStyle({ color: "var(--nmr-link)" });
});

test.each(september2026Edges)(
  "home cover at thin rta stays enabled and names the overspend path ($label)",
  async ({ day }) => {
    freezeAppToday(2026, 9, day);
    try {
      const puts = [];
      server.use(
        ownerMe(),
        ...homeHandlers({
          readyToAssign: "40.00",
          envelopes: [groceriesOverspend],
        }),
        http.put("/api/envelopes", async ({ request }) => {
          const body = await request.json();
          puts.push(body);
          return HttpResponse.json({
            account_id: 1,
            month: body.month,
            ready_to_assign: "40.00",
            envelopes: [{ ...groceriesOverspend, assigned: body.assigned, remaining: "0.00" }],
          });
        }),
      );

      const user = userEvent.setup();
      renderHome();
      expect(await screen.findByTestId("rta")).toHaveTextContent("40.00");
      expect(screen.getByTestId("issue-cover-hint-Groceries")).toHaveTextContent(/overspend path/i);
      expect(screen.getByTestId("issue-cover-hint-Groceries")).toHaveTextContent(
        /does not spend Ready to assign/i,
      );
      await user.click(screen.getByRole("button", { name: /cover \$600.00/i }));
      expect(puts).toEqual([
        { account_id: 1, month: "2026-09", category: "Groceries", assigned: "1400.00" },
      ]);
    } finally {
      releaseAppToday();
    }
  },
);

test.each(september2026Edges)(
  "home housing overspend why and cover include rolled-in extra ($label)",
  async ({ day }) => {
    freezeAppToday(2026, 9, day);
    try {
      const housingOverspend = {
        category: "Housing",
        originally_budgeted: "900.00",
        added_mid_month: "0.00",
        assigned: "900.00",
        rolled_in: "200.00",
        spent: "1650.00",
        remaining: "-550.00",
      };
      const puts = [];
      server.use(
        ownerMe(),
        ...homeHandlers({
          readyToAssign: "1000.00",
          envelopes: [housingOverspend],
        }),
        http.put("/api/envelopes", async ({ request }) => {
          const body = await request.json();
          puts.push(body);
          return HttpResponse.json({
            account_id: 1,
            month: body.month,
            ready_to_assign: "450.00",
            envelopes: [{ ...housingOverspend, assigned: body.assigned, remaining: "0.00" }],
          });
        }),
      );

      const user = userEvent.setup();
      renderHome();
      const strip = await screen.findByTestId("this-month");
      expect(strip).toHaveTextContent("Over by $550");
      expect(strip).toHaveTextContent("Budget $900 + rolled-in $200 → spent $1,650");
      expect(strip).not.toHaveTextContent("Budget $900 → spent $1,650");
      await user.click(screen.getByRole("button", { name: /cover \$550.00/i }));
      expect(puts).toEqual([
        { account_id: 1, month: "2026-09", category: "Housing", assigned: "1450.00" },
      ]);
    } finally {
      releaseAppToday();
    }
  },
);

test("home this-month strip renders an overspend card", async () => {
  server.use(
    ...homeHandlers({
      envelopes: [groceriesOverspend, diningOverspend],
    }),
  );

  renderHome();
  const strip = await screen.findByTestId("this-month");
  expect(strip).toHaveTextContent("This month");
  expect(strip).toHaveTextContent("Groceries");
  expect(strip).toHaveTextContent("Over by $600");
  expect(strip).toHaveTextContent("Budget $800 → spent $1,400");
  expect(strip).toHaveTextContent("Dining out");
  expect(strip).toHaveTextContent("Over by $210");
  expect(strip).not.toHaveTextContent("+$600");
  expect(strip).not.toHaveTextContent("+$210");
  expect(screen.getByTestId("upcoming")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /leftover money/i })).toBeInTheDocument();
});

test("home this-month strip skips transfer overspend", async () => {
  server.use(
    ...homeHandlers({
      envelopes: [
        {
          category: "Transfer",
          originally_budgeted: "0.00",
          added_mid_month: "0.00",
          assigned: "0.00",
          spent: "225.00",
          remaining: "-225.00",
        },
        groceriesOverspend,
      ],
    }),
  );

  renderHome();
  const strip = await screen.findByTestId("this-month");
  expect(strip).toHaveTextContent("Groceries");
  expect(strip).toHaveTextContent("Over by $600");
  expect(strip).not.toHaveTextContent("Transfer");
  expect(strip).not.toHaveTextContent("Over by $225");
  expect(strip).not.toHaveTextContent("Over by $200");
});

test("home hides this-month strip when only transfer is overspent", async () => {
  server.use(
    ...homeHandlers({
      envelopes: [
        {
          category: "Transfer",
          originally_budgeted: "0.00",
          added_mid_month: "0.00",
          assigned: "0.00",
          spent: "200.00",
          remaining: "-200.00",
        },
      ],
    }),
  );

  renderHome();
  expect(await screen.findByTestId("available")).toHaveTextContent("500.00");
  expect(screen.queryByTestId("this-month")).not.toBeInTheDocument();
  expect(screen.queryByText(/over by \$200/i)).not.toBeInTheDocument();
});

test("home hides this-month strip when the month has no issues", async () => {
  server.use(
    ...homeHandlers({
      envelopes: [
        {
          category: "Groceries",
          originally_budgeted: "200.00",
          added_mid_month: "0.00",
          assigned: "200.00",
          spent: "20.00",
          remaining: "180.00",
        },
      ],
    }),
  );

  renderHome();
  expect(await screen.findByTestId("available")).toHaveTextContent("500.00");
  expect(screen.queryByTestId("this-month")).not.toBeInTheDocument();
  expect(screen.queryByText(/^this month$/i)).not.toBeInTheDocument();
});

test("home this-month strip asks envelopes for the pinned open month", async () => {
  vi.useFakeTimers({ toFake: ["Date"], now: new Date(2026, 8, 15, 12, 0, 0) });
  const months = [];
  try {
    server.use(
      http.get("/api/accounts", () =>
        HttpResponse.json({
          accounts: [{ id: 1, name: "Checking", type: "checking", active: true }],
        }),
      ),
      http.get("/api/accounts/1/balance", () =>
        HttpResponse.json({ available: "500.00", projected: "500.00" }),
      ),
      http.get("/api/envelopes", ({ request }) => {
        months.push(new URL(request.url).searchParams.get("month"));
        return HttpResponse.json({
          account_id: 1,
          month: "2026-09",
          ready_to_assign: "0.00",
          envelopes: [groceriesOverspend],
        });
      }),
      http.get("/api/projection", () => HttpResponse.json({ points: [], upcoming: [] })),
    );

    renderHome();
    expect(await screen.findByTestId("this-month")).toHaveTextContent("Over by $600");
    expect(months).toContain("2026-09");
  } finally {
    vi.useRealTimers();
  }
});

test("home does not render a past due section when nothing is overdue", async () => {
  server.use(
    http.get("/api/accounts", () =>
      HttpResponse.json({
        accounts: [{ id: 1, name: "Checking", type: "checking", active: true }],
      }),
    ),
    http.get("/api/accounts/1/balance", () =>
      HttpResponse.json({ available: "200.00", projected: "-2365.34" }),
    ),
    http.get("/api/envelopes", () =>
      HttpResponse.json({ ready_to_assign: "0.00", envelopes: [] }),
    ),
    http.get("/api/projection", () =>
      HttpResponse.json({
        points: [{ date: "2026-09-03", projected: "200.00" }],
        overdue: [],
        upcoming: [
          {
            date: "2026-09-04",
            payee: "Rent",
            amount: "-2100.00",
            projected: "-2365.34",
          },
        ],
        summary: {
          low_point: { date: "2026-09-04", projected: "-2365.34" },
          first_negative: { date: "2026-09-04", projected: "-2365.34" },
          inflow: "0.00",
          outflow: "-2100.00",
        },
      }),
    ),
  );

  renderHome();
  expect(await screen.findByTestId("upcoming")).toHaveTextContent("Rent");
  expect(screen.queryByTestId("overdue")).not.toBeInTheDocument();
  expect(screen.queryByText("Past due")).not.toBeInTheDocument();
});

function scheduledManageHandlers({ templates, projection, onPatch, onDelete }) {
  let rows = templates;
  let points = projection.points;
  let summary = projection.summary;
  let upcoming = projection.upcoming || [];
  return [
    ownerMe(),
    http.get("/api/accounts", () =>
      HttpResponse.json({
        accounts: [{ id: 1, name: "Checking", type: "checking", active: true }],
      }),
    ),
    http.get("/api/accounts/1/balance", () =>
      HttpResponse.json({ available: "987.50", projected: "800.00" }),
    ),
    http.get("/api/envelopes", () =>
      HttpResponse.json({ ready_to_assign: "1000.00", envelopes: [] }),
    ),
    http.get("/api/categories", () =>
      HttpResponse.json({ categories: [{ id: 1, name: "Housing" }] }),
    ),
    http.get("/api/projection", () => HttpResponse.json({ points, upcoming, summary })),
    http.get("/api/scheduled", () => HttpResponse.json({ scheduled: rows })),
    http.patch("/api/scheduled/:id", async ({ params, request }) => {
      const body = await request.json();
      onPatch?.({ id: Number(params.id), ...body });
      rows = rows.map((row) =>
        row.id === Number(params.id) ? { ...row, ...body, occurrences: body.occurrences ?? row.occurrences } : row,
      );
      if (body.amount === "-2000.00") {
        points = [{ date: "2026-09-03", projected: "1365.34" }];
        summary = { ...summary, low_point: { date: "2026-09-03", projected: "1365.34" } };
      }
      if (body.active === false) {
        upcoming = [];
        points = [{ date: "2026-09-03", projected: "987.50" }];
        summary = { ...summary, low_point: { date: "2026-09-03", projected: "987.50" } };
      }
      if (body.active === true) {
        upcoming = [{ date: "2026-09-03", payee: "Rent", amount: "-2100.00", projected: "800.00" }];
        points = [{ date: "2026-09-03", projected: "800.00" }];
        summary = { ...summary, low_point: { date: "2026-09-03", projected: "800.00" } };
      }
      return HttpResponse.json(rows.find((row) => row.id === Number(params.id)));
    }),
    http.delete("/api/scheduled/:id/future", ({ params }) => {
      onDelete?.(Number(params.id));
      rows = rows.map((row) =>
        row.id === Number(params.id) ? { ...row, active: false, occurrences: [] } : row,
      );
      upcoming = [];
      points = [{ date: "2026-09-03", projected: "987.50" }];
      summary = { ...summary, low_point: { date: "2026-09-03", projected: "987.50" } };
      return HttpResponse.json({
        ...rows.find((row) => row.id === Number(params.id)),
        deleted: 2,
      });
    }),
    http.delete("/api/scheduled/:id", ({ params, request }) => {
      // The API only archives with ?confirm=true; without it the answer is a dry-run preview.
      if (new URL(request.url).searchParams.get("confirm") !== "true") {
        return HttpResponse.json({ dry_run: true, confirm_required: true, id: Number(params.id), action: "archive" });
      }
      onDelete?.(Number(params.id));
      rows = rows.map((row) =>
        row.id === Number(params.id)
          ? { ...row, active: false, archived_at: "2026-09-05T16:00:00.000Z", occurrences: [] }
          : row,
      );
      upcoming = [];
      points = [{ date: "2026-09-03", projected: "987.50" }];
      summary = { ...summary, low_point: { date: "2026-09-03", projected: "987.50" } };
      return HttpResponse.json({
        ...rows.find((row) => row.id === Number(params.id)),
        deleted_planned: 2,
      });
    }),
  ];
}

const rentTemplate = {
  id: 4,
  payee: "Rent",
  amount: "-2100.00",
  cadence: "monthly",
  next_date: "2026-09-03",
  day_of_month: 3,
  category: "Housing",
  active: true,
  occurrences: [
    { occurred_on: "2026-09-03", status: "planned" },
    { occurred_on: "2026-10-03", status: "planned" },
  ],
};

test("scheduled edit and delete are paper touch chips not 16px links", async () => {
  server.use(
    ...scheduledManageHandlers({
      templates: [rentTemplate],
      projection: {
        points: [{ date: "2026-09-03", projected: "800.00" }],
        upcoming: [{ date: "2026-09-03", payee: "Rent", amount: "-2100.00", projected: "800.00" }],
        summary: {
          low_point: { date: "2026-09-03", projected: "800.00" },
          first_negative: null,
          inflow: "0.00",
          outflow: "-2100.00",
        },
      },
    }),
  );

  const user = userEvent.setup();
  renderHome();
  expect(await screen.findByTestId("available")).toHaveTextContent("987.50");
  const dialog = await openScheduledList(user);
  const row = within(dialog).getByTestId("scheduled-row-4");
  const edit = within(row).getByRole("button", { name: /^edit$/i });
  const remove = within(row).getByRole("button", { name: /^delete$/i });
  expect(edit).toHaveClass("nmr-paper-link", "nmr-paper-link--edit", "nmr-paper-link--touch");
  expect(remove).toHaveClass("nmr-paper-link", "nmr-paper-link--delete", "nmr-paper-link--touch");
  expect(edit).not.toHaveClass("MuiButton-root");
  expect(edit).not.toHaveClass("MuiFab-root");
  expect(remove).not.toHaveClass("MuiButton-root");
  expect(remove).not.toHaveClass("MuiFab-root");
});

test("home edit drawer patches scheduled and refreshes projection", async () => {
  const patches = [];
  server.use(
    ...scheduledManageHandlers({
      templates: [rentTemplate],
      projection: {
        points: [{ date: "2026-09-03", projected: "800.00" }],
        upcoming: [{ date: "2026-09-03", payee: "Rent", amount: "-2100.00", projected: "800.00" }],
        summary: {
          low_point: { date: "2026-09-03", projected: "800.00" },
          first_negative: null,
          inflow: "0.00",
          outflow: "-2100.00",
        },
      },
      onPatch: (body) => patches.push(body),
    }),
  );

  const user = userEvent.setup();
  renderHome();
  expect(await screen.findByTestId("available")).toHaveTextContent("987.50");
  const listDialog = await openScheduledList(user);
  const row = within(listDialog).getByTestId("scheduled-row-4");
  expect(row).toHaveTextContent(scheduledStatusLabel(rentTemplate));
  await user.click(within(row).getByRole("button", { name: /^edit$/i }));
  const dialog = screen.getByRole("dialog", { name: /edit schedule/i });
  expect(within(dialog).getByLabelText(/^payee/i)).toHaveValue("Rent");
  expect(within(dialog).getByLabelText(/^amount/i)).toHaveValue("-2100.00");
  expect(within(dialog).getByLabelText(/^cadence$/i)).toHaveValue("monthly");
  expect(within(dialog).getByLabelText(/^category$/i)).toHaveValue("Housing");
  expect(within(dialog).getByLabelText(/next date/i)).toHaveValue("2026-09-03");
  expect(within(dialog).queryByRole("button", { name: /cancel/i })).not.toBeInTheDocument();

  await user.clear(within(dialog).getByLabelText(/^amount/i));
  await user.type(within(dialog).getByLabelText(/^amount/i), "-2000");
  await user.tab();
  await user.click(within(dialog).getByRole("button", { name: /save schedule/i }));

  expect(patches).toEqual([
    {
      id: 4,
      payee: "Rent",
      amount: "-2000.00",
      cadence: "monthly",
      next_date: "2026-09-03",
      category: "Housing",
    },
  ]);
  const updated = screen.getByRole("dialog", { name: /^scheduled$/i });
  expect(within(updated).getByTestId("scheduled-row-4")).toHaveTextContent("-2000.00");
  expect(screen.getByTestId("low-point")).toHaveTextContent("$1,365.34");
});

test("home toggle patches active and refresh projection", async () => {
  const patches = [];
  server.use(
    ...scheduledManageHandlers({
      templates: [rentTemplate],
      projection: {
        points: [{ date: "2026-09-03", projected: "800.00" }],
        upcoming: [{ date: "2026-09-03", payee: "Rent", amount: "-2100.00", projected: "800.00" }],
        summary: {
          low_point: { date: "2026-09-03", projected: "800.00" },
          first_negative: null,
          inflow: "0.00",
          outflow: "-2100.00",
        },
      },
      onPatch: (body) => patches.push(body),
    }),
  );

  const user = userEvent.setup();
  renderHome();
  expect(await screen.findByTestId("available")).toHaveTextContent("987.50");
  const dialog = await openScheduledList(user);
  const row = within(dialog).getByTestId("scheduled-row-4");
  expect(within(row).queryByRole("button", { name: /^pause$/i })).not.toBeInTheDocument();
  expect(within(row).queryByRole("button", { name: /^resume$/i })).not.toBeInTheDocument();
  await user.click(within(row).getByRole("switch", { name: /pause rent/i }));
  expect(patches).toEqual([{ id: 4, active: false }]);
  const paused = await within(dialog).findByTestId("scheduled-row-4");
  expect(paused).toHaveTextContent("Paused");
  expect(paused).not.toHaveTextContent("Next");
  expect(within(paused).getByRole("switch")).toHaveAttribute("aria-checked", "false");
  expect(screen.getByTestId("low-point")).toHaveTextContent("987.50");

  await user.click(within(paused).getByRole("switch", { name: /resume rent/i }));
  expect(patches[1]).toEqual({ id: 4, active: true });
  const resumed = await within(dialog).findByTestId("scheduled-row-4");
  expect(resumed).toHaveTextContent(scheduledStatusLabel({ ...rentTemplate, active: true }));
  expect(resumed).not.toHaveTextContent("Active");
  expect(within(resumed).getByRole("switch")).toHaveAttribute("aria-checked", "true");
  expect(screen.getByTestId("low-point")).toHaveTextContent("800.00");
});

test("home delete confirms and moves the schedule to historical", async () => {
  const deleted = [];
  vi.spyOn(window, "confirm").mockReturnValue(true);
  server.use(
    ...scheduledManageHandlers({
      templates: [rentTemplate],
      projection: {
        points: [{ date: "2026-09-03", projected: "800.00" }],
        upcoming: [{ date: "2026-09-03", payee: "Rent", amount: "-2100.00", projected: "800.00" }],
        summary: {
          low_point: { date: "2026-09-03", projected: "800.00" },
          first_negative: null,
          inflow: "0.00",
          outflow: "-2100.00",
        },
      },
      onDelete: (id) => deleted.push(id),
    }),
  );

  const user = userEvent.setup();
  renderHome();
  expect(await screen.findByTestId("available")).toHaveTextContent("987.50");
  const dialog = await openScheduledList(user);
  expect(within(dialog).getByText("Toggle = on/off. Delete moves a schedule to Historical · cleared history stays.")).toBeInTheDocument();
  const row = within(dialog).getByTestId("scheduled-row-4");
  expect(row).toHaveTextContent(scheduledStatusLabel(rentTemplate));
  expect(within(row).queryByRole("button", { name: /stop future/i })).not.toBeInTheDocument();
  await user.click(within(row).getByRole("button", { name: /^delete$/i }));
  expect(window.confirm).toHaveBeenCalled();
  expect(deleted).toEqual([4]);
  expect(within(dialog).queryByTestId("scheduled-list")?.textContent).not.toMatch(/Rent/);
  const historical = within(dialog).getByTestId("scheduled-historical-list");
  expect(within(historical).getByTestId("scheduled-row-4")).toHaveTextContent("Historical");
  expect(within(historical).getByTestId("scheduled-row-4")).not.toHaveTextContent("Next");
  expect(within(historical).queryByRole("button", { name: /^delete$/i })).not.toBeInTheDocument();
  expect(screen.getByTestId("low-point")).toHaveTextContent("987.50");
});

test("home delete does nothing when confirm is cancelled", async () => {
  const deleted = [];
  vi.spyOn(window, "confirm").mockReturnValue(false);
  server.use(
    ...scheduledManageHandlers({
      templates: [rentTemplate],
      projection: {
        points: [{ date: "2026-09-03", projected: "800.00" }],
        upcoming: [],
        summary: {
          low_point: { date: "2026-09-03", projected: "800.00" },
          first_negative: null,
          inflow: "0.00",
          outflow: "-2100.00",
        },
      },
      onDelete: (id) => deleted.push(id),
    }),
  );

  const user = userEvent.setup();
  renderHome();
  expect(await screen.findByTestId("available")).toHaveTextContent("987.50");
  const dialog = await openScheduledList(user);
  await user.click(within(within(dialog).getByTestId("scheduled-row-4")).getByRole("button", { name: /^delete$/i }));
  expect(deleted).toEqual([]);
  expect(within(dialog).getByTestId("scheduled-row-4")).toHaveTextContent(scheduledStatusLabel(rentTemplate));
});

test("home viewer can see templates but cannot write", async () => {
  server.use(
    http.get("/api/accounts", () =>
      HttpResponse.json({
        accounts: [{ id: 1, name: "Checking", type: "checking", active: true }],
      }),
    ),
    http.get("/api/accounts/1/balance", () =>
      HttpResponse.json({ available: "987.50", projected: "800.00" }),
    ),
    http.get("/api/envelopes", () =>
      HttpResponse.json({ ready_to_assign: "1000.00", envelopes: [] }),
    ),
    http.get("/api/projection", () => HttpResponse.json({ points: [], upcoming: [] })),
    http.get("/api/scheduled", () => HttpResponse.json({ scheduled: [rentTemplate] })),
  );

  const user = userEvent.setup();
  renderHome();
  expect(await screen.findByTestId("available")).toHaveTextContent("987.50");
  expect(screen.queryByRole("button", { name: /new schedule/i })).not.toBeInTheDocument();
  const dialog = await openScheduledList(user);
  expect(within(dialog).getByTestId("scheduled-row-4")).toHaveTextContent("Rent");
  expect(within(dialog).queryByRole("button", { name: /^edit$/i })).not.toBeInTheDocument();
  expect(within(dialog).queryByRole("button", { name: /^delete$/i })).not.toBeInTheDocument();
  expect(within(dialog).queryByRole("switch")).not.toBeInTheDocument();
  expect(within(dialog).queryByRole("button", { name: /^pause$/i })).not.toBeInTheDocument();
  expect(within(dialog).queryByRole("button", { name: /stop future/i })).not.toBeInTheDocument();
  expect(within(dialog).queryByText(/toggle = on\/off/i)).not.toBeInTheDocument();
  expect(within(dialog).queryByText(/delete moves a schedule/i)).not.toBeInTheDocument();
  expect(within(dialog).queryByText(/you can return/i)).not.toBeInTheDocument();
  expect(within(dialog).queryByText(/^trim$/i)).not.toBeInTheDocument();
});

test("home leftover drawer hides return-to-trim copy for viewers", async () => {
  server.use(...homeHandlers({ envelopes: [leftoverInsurance] }));

  const user = userEvent.setup();
  renderHome();
  expect(await screen.findByText("All assigned")).toBeInTheDocument();
  const dialog = await openLeftoverList(user);
  expect(within(dialog).getByTestId("leftover-row-Insurance")).toHaveTextContent("Insurance");
  expect(within(dialog).queryByRole("button", { name: /^trim$/i })).not.toBeInTheDocument();
  expect(within(dialog).queryByText(/you can return/i)).not.toBeInTheDocument();
  expect(within(dialog).queryByText(/ready to assign/i)).not.toBeInTheDocument();
});

test("home viewer scheduled empty state has no write helper", async () => {
  server.use(
    http.get("/api/accounts", () =>
      HttpResponse.json({
        accounts: [{ id: 1, name: "Checking", type: "checking", active: true }],
      }),
    ),
    http.get("/api/accounts/1/balance", () =>
      HttpResponse.json({ available: "987.50", projected: "800.00" }),
    ),
    http.get("/api/envelopes", () =>
      HttpResponse.json({ ready_to_assign: "1000.00", envelopes: [] }),
    ),
    http.get("/api/projection", () => HttpResponse.json({ points: [], upcoming: [] })),
    http.get("/api/scheduled", () => HttpResponse.json({ scheduled: [] })),
  );

  const user = userEvent.setup();
  renderHome();
  expect(await screen.findByTestId("available")).toHaveTextContent("987.50");
  const dialog = await openScheduledList(user);
  expect(within(dialog).getByText("No schedules on this account")).toBeInTheDocument();
  expect(within(dialog).queryByRole("button", { name: /new schedule/i })).not.toBeInTheDocument();
  expect(within(dialog).queryByText(/toggle = on\/off/i)).not.toBeInTheDocument();
  expect(within(dialog).queryByText(/add a monthly template/i)).not.toBeInTheDocument();
  expect(within(dialog).queryByText(/ready to flip/i)).not.toBeInTheDocument();
});

test("home scheduled empty state is quiet with a drawer new schedule cta", async () => {
  server.use(
    ownerMe(),
    http.get("/api/accounts", () =>
      HttpResponse.json({
        accounts: [{ id: 1, name: "Checking", type: "checking", active: true }],
      }),
    ),
    http.get("/api/accounts/1/balance", () =>
      HttpResponse.json({ available: "987.50", projected: "800.00" }),
    ),
    http.get("/api/envelopes", () =>
      HttpResponse.json({ ready_to_assign: "1000.00", envelopes: [] }),
    ),
    http.get("/api/projection", () => HttpResponse.json({ points: [], upcoming: [] })),
    http.get("/api/scheduled", () => HttpResponse.json({ scheduled: [] })),
  );

  const user = userEvent.setup();
  renderHome();
  expect(await screen.findByTestId("available")).toHaveTextContent("987.50");
  expect(screen.queryByRole("button", { name: /new schedule/i })).not.toBeInTheDocument();
  const dialog = await openScheduledList(user);
  expect(within(dialog).getByText("No schedules on this account")).toBeInTheDocument();
  expect(within(dialog).getByRole("button", { name: /new schedule/i })).toBeInTheDocument();
  expect(within(dialog).getByText(/add a monthly template and it will show up here/i)).toBeInTheDocument();
  expect(within(dialog).queryByRole("button", { name: /^all$/i })).not.toBeInTheDocument();
  expect(within(dialog).queryByText(/toggle = on\/off/i)).not.toBeInTheDocument();
  expect(within(dialog).queryByTestId("empty-icon-calendar")).not.toBeInTheDocument();
  await user.click(within(dialog).getByRole("button", { name: /new schedule/i }));
  expect(screen.getByRole("dialog", { name: /new schedule/i })).toBeInTheDocument();
  expect(screen.getByLabelText(/^payee/i)).toBeInTheDocument();
});

test("home scheduled drawer shows new schedule at the top when templates exist", async () => {
  server.use(
    ownerMe(),
    http.get("/api/accounts", () =>
      HttpResponse.json({
        accounts: [{ id: 1, name: "Checking", type: "checking", active: true }],
      }),
    ),
    http.get("/api/accounts/1/balance", () =>
      HttpResponse.json({ available: "987.50", projected: "800.00" }),
    ),
    http.get("/api/envelopes", () =>
      HttpResponse.json({ ready_to_assign: "1000.00", envelopes: [] }),
    ),
    http.get("/api/projection", () => HttpResponse.json({ points: [], upcoming: [] })),
    http.get("/api/scheduled", () =>
      HttpResponse.json({
        scheduled: [
          { id: 4, payee: "Rent", amount: "-2100.00", day_of_month: 3, cadence: "monthly", active: true },
        ],
      }),
    ),
  );

  const user = userEvent.setup();
  renderHome();
  expect(await screen.findByTestId("available")).toHaveTextContent("987.50");
  expect(screen.queryByRole("button", { name: /new schedule/i })).not.toBeInTheDocument();
  const dialog = await openScheduledList(user);
  expect(within(dialog).getByRole("button", { name: /new schedule/i })).toBeInTheDocument();
  await user.click(within(dialog).getByRole("button", { name: /new schedule/i }));
  expect(screen.getByRole("dialog", { name: /new schedule/i })).toBeInTheDocument();
});

test("home toolbar drawer actions use outline buttons", async () => {
  server.use(
    http.get("/api/accounts", () =>
      HttpResponse.json({
        accounts: [{ id: 1, name: "Checking", type: "checking", active: true }],
      }),
    ),
    http.get("/api/accounts/1/balance", () =>
      HttpResponse.json({ available: "500.00", projected: "500.00" }),
    ),
    http.get("/api/envelopes", () =>
      HttpResponse.json({ ready_to_assign: "0.00", envelopes: [] }),
    ),
    http.get("/api/projection", () => HttpResponse.json({ points: [], upcoming: [] })),
    http.get("/api/scheduled", () => HttpResponse.json({ scheduled: [] })),
  );

  renderHome();
  expect(await screen.findByTestId("available")).toHaveTextContent("500.00");
  const scheduled = screen.getByRole("button", { name: /scheduled transactions/i });
  const leftover = screen.getByRole("button", { name: /leftover money/i });
  expect(scheduled).toHaveStyle({
    backgroundColor: "rgb(255, 255, 255)",
    borderRadius: "10px",
  });
  expect(leftover).toHaveStyle({
    backgroundColor: "rgb(255, 255, 255)",
    borderRadius: "10px",
  });
});

test("home scheduled chips filter active and paused rows", async () => {
  server.use(
    ownerMe(),
    http.get("/api/accounts", () =>
      HttpResponse.json({
        accounts: [{ id: 1, name: "Checking", type: "checking", active: true }],
      }),
    ),
    http.get("/api/accounts/1/balance", () =>
      HttpResponse.json({ available: "987.50", projected: "800.00" }),
    ),
    http.get("/api/envelopes", () =>
      HttpResponse.json({ ready_to_assign: "1000.00", envelopes: [] }),
    ),
    http.get("/api/projection", () => HttpResponse.json({ points: [], upcoming: [] })),
    http.get("/api/scheduled", () =>
      HttpResponse.json({
        scheduled: [
          { ...rentTemplate, id: 4, payee: "Rent", active: true },
          {
            id: 46,
            payee: "Spotify (old V1)",
            amount: "-10.00",
            cadence: "monthly",
            category: "Subscriptions",
            active: false,
          },
        ],
      }),
    ),
  );

  const user = userEvent.setup();
  renderHome();
  expect(await screen.findByTestId("available")).toHaveTextContent("987.50");
  const dialog = await openScheduledList(user);
  expect(within(dialog).getByTestId("scheduled-row-4")).toBeInTheDocument();
  expect(within(dialog).getByTestId("scheduled-row-46")).toBeInTheDocument();

  await user.click(within(dialog).getByRole("button", { name: /^active$/i }));
  expect(within(dialog).getByRole("button", { name: /^active$/i })).toHaveAttribute("aria-pressed", "true");
  expect(within(dialog).getByTestId("scheduled-row-4")).toBeInTheDocument();
  expect(within(dialog).queryByTestId("scheduled-row-46")).not.toBeInTheDocument();

  await user.click(within(dialog).getByRole("button", { name: /^paused$/i }));
  expect(within(dialog).getByRole("button", { name: /^paused$/i })).toHaveAttribute("aria-pressed", "true");
  expect(within(dialog).queryByTestId("scheduled-row-4")).not.toBeInTheDocument();
  const paused = within(dialog).getByTestId("scheduled-row-46");
  expect(paused).toBeInTheDocument();
  expect(within(paused).getByRole("button", { name: /^edit$/i })).toHaveStyle({ color: "var(--nmr-link)" });
  expect(within(paused).getByRole("button", { name: /^delete$/i })).toHaveStyle({ color: "var(--nmr-expense-text)" });
});

test("home scheduled drawer sort orders rows by name", async () => {
  server.use(
    ownerMe(),
    http.get("/api/accounts", () =>
      HttpResponse.json({
        accounts: [{ id: 1, name: "Checking", type: "checking", active: true }],
      }),
    ),
    http.get("/api/accounts/1/balance", () =>
      HttpResponse.json({ available: "987.50", projected: "800.00" }),
    ),
    http.get("/api/envelopes", () =>
      HttpResponse.json({ ready_to_assign: "1000.00", envelopes: [] }),
    ),
    http.get("/api/projection", () => HttpResponse.json({ points: [], upcoming: [] })),
    http.get("/api/scheduled", () =>
      HttpResponse.json({
        scheduled: [
          {
            id: 1,
            payee: "YouTube Premium",
            amount: "-35.00",
            cadence: "monthly",
            category: "Subscriptions",
            active: true,
            next_date: "2026-09-08",
          },
          {
            id: 2,
            payee: "ACME PAYROLL",
            amount: "1800.00",
            cadence: "every_2_weeks",
            category: "Income",
            active: true,
            next_date: "2026-09-15",
          },
        ],
      }),
    ),
  );

  const user = userEvent.setup();
  renderHome();
  expect(await screen.findByTestId("available")).toHaveTextContent("987.50");
  const dialog = await openScheduledList(user);
  const list = within(dialog).getByTestId("scheduled-list");
  let rows = within(list).getAllByTestId(/scheduled-row-/);
  expect(rows[0]).toHaveTextContent("YouTube Premium");
  expect(rows[1]).toHaveTextContent("ACME PAYROLL");

  await user.click(within(dialog).getByLabelText(/^sort$/i));
  await user.click(screen.getByRole("option", { name: /name a–z/i }));
  rows = within(list).getAllByTestId(/scheduled-row-/);
  expect(rows[0]).toHaveTextContent("ACME PAYROLL");
  expect(rows[1]).toHaveTextContent("YouTube Premium");
});

const carriedSnapshot = {
  version: 1,
  savedAt: "2026-09-04T20:12:00.000Z",
  accounts: { accounts: [{ id: 1, name: "Checking", type: "checking", active: true }] },
  balances: { 1: { available: "4280.00", projected: "4000.00" } },
  envelopes: {
    1: {
      account_id: 1,
      month: "2026-09",
      ready_to_assign: "80.00",
      envelopes: [
        { category: "Groceries", assigned: "200.00", spent: "195.00", remaining: "5.00" },
        { category: "Dining", assigned: "100.00", spent: "98.00", remaining: "2.00" },
      ],
    },
  },
  month: "2026-09",
  warnings: {
    tight: [
      { accountId: 1, category: "Groceries", remaining: "5.00" },
      { accountId: 1, category: "Dining", remaining: "2.00" },
    ],
  },
};

function renderHomeConnected({
  online = true,
  now = new Date("2026-09-04T20:12:00.000Z"),
  timeZone = "America/New_York",
} = {}) {
  return render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <MemoryRouter>
        <ConnectionProvider online={online} now={now} timeZone={timeZone}>
          <HomePage />
        </ConnectionProvider>
      </MemoryRouter>
    </SWRConfig>,
  );
}

test("state B offline home browses the carried snapshot read-only", async () => {
  localStorage.setItem(SNAPSHOT_STORAGE_KEY, JSON.stringify(carriedSnapshot));
  server.use(ownerMe());
  renderHomeConnected({ online: false, now: new Date("2026-09-04T20:22:00.000Z") });

  expect(await screen.findByTestId("connection-banner")).toHaveTextContent(
    "Offline · browsing snapshot from Fri 4:12 PM",
  );
  expect(screen.getByTestId("available")).toHaveTextContent("$4,280.00");
  expect(screen.getByTestId("low-pill-Groceries")).toHaveTextContent(/LOW · GROCERIES/i);
  expect(screen.getByTestId("low-pill-Dining")).toHaveTextContent(/LOW · DINING/i);
  expect(screen.getByTestId("last-synced")).toHaveTextContent("Last synced · Fri 4:12 PM");
  expect(screen.getByTestId("snapshot-cta")).toHaveTextContent(CTA_WAIT);
  expect(screen.getByTestId("snapshot-cta")).toBeDisabled();
  expect(screen.queryByRole("button", { name: /new schedule/i })).not.toBeInTheDocument();
});

test("state D stale home shows sync now after reconnect", async () => {
  localStorage.setItem(
    SNAPSHOT_STORAGE_KEY,
    JSON.stringify({ ...carriedSnapshot, savedAt: "2026-09-01T14:04:00.000Z" }),
  );
  server.use(ownerMe());
  const user = userEvent.setup();
  renderHomeConnected({ online: true, now: new Date("2026-09-04T20:12:00.000Z") });

  expect(await screen.findByTestId("connection-banner")).toHaveTextContent(
    "Snapshot is 3 days old · sync on home wifi for a fresh copy",
  );
  expect(screen.getByTestId("available")).toHaveTextContent("$4,280.00");
  expect(screen.getByTestId("last-synced")).toHaveTextContent("Last synced · Tue 10:04 AM");
  expect(screen.getByRole("button", { name: CTA_SYNC })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /new schedule/i })).not.toBeInTheDocument();
  const leftover = await openLeftoverList(user);
  expect(within(leftover).queryByRole("button", { name: /^trim$/i })).not.toBeInTheDocument();
});

test.each(september2026Edges)(
  "home scheduled drawer jumps to this month planned ledger row ($label)",
  async ({ day }) => {
    freezeAppToday(2026, 9, day);
    try {
      server.use(
        http.get("/api/accounts", () =>
          HttpResponse.json({
            accounts: [{ id: 1, name: "Checking", type: "checking", active: true }],
          }),
        ),
        http.get("/api/accounts/1/balance", () =>
          HttpResponse.json({ available: "987.50", projected: "800.00" }),
        ),
        http.get("/api/envelopes", () =>
          HttpResponse.json({ ready_to_assign: "1000.00", envelopes: [] }),
        ),
        http.get("/api/projection", () => HttpResponse.json({ points: [], upcoming: [] })),
        http.get("/api/scheduled", () =>
          HttpResponse.json({
            scheduled: [
              {
                id: 4,
                payee: "Rent",
                amount: "-2100.00",
                cadence: "monthly",
                category: "Housing",
                active: true,
                occurrences: [
                  { id: 88, occurred_on: "2026-09-03", status: "planned" },
                  { id: 91, occurred_on: "2026-10-03", status: "planned" },
                ],
              },
            ],
          }),
        ),
      );

      const user = userEvent.setup();
      renderHome();
      expect(await screen.findByTestId("available")).toHaveTextContent("987.50");
      const dialog = await openScheduledList(user);
      const jump = within(dialog).getByRole("link", { name: /view planned row/i });
      expect(jump).toHaveAttribute("href", "/ledger?account_id=1&month=2026-09&entry=88");
    } finally {
      releaseAppToday();
    }
  },
);

test("schedule query opens that schedule on its account", async () => {
  server.use(
    http.get("/api/accounts", () =>
      HttpResponse.json({
        accounts: [
          { id: 1, name: "Checking", type: "checking", active: true },
          { id: 2, name: "Savings", type: "savings", active: true },
        ],
      }),
    ),
    http.get("/api/accounts/:id/balance", () =>
      HttpResponse.json({ available: "100.00", projected: "80.00" }),
    ),
    http.get("/api/envelopes", () =>
      HttpResponse.json({ ready_to_assign: "0.00", envelopes: [] }),
    ),
    http.get("/api/projection", () => HttpResponse.json({ points: [], upcoming: [] })),
    http.get("/api/scheduled", ({ request }) => {
      const accountId = new URL(request.url).searchParams.get("account_id");
      if (accountId === "2") {
        return HttpResponse.json({
          scheduled: [
            {
              id: 9,
              payee: "Transfer to Business Checking",
              amount: "-300.00",
              cadence: "monthly",
              active: true,
              occurrences: [],
            },
          ],
        });
      }
      return HttpResponse.json({ scheduled: [] });
    }),
  );

  renderHome(["/?scheduled=1&schedule=9&account_id=2"]);
  expect(await screen.findByLabelText(/^account$/i)).toHaveDisplayValue("Savings");
  const dialog = await screen.findByRole("dialog", { name: /^scheduled$/i });
  expect(await within(dialog).findByTestId("scheduled-row-9")).toHaveAttribute(
    "data-schedule-focus",
    "true",
  );
});

test("home scheduled query opens the scheduled list", async () => {
  server.use(
    http.get("/api/accounts", () =>
      HttpResponse.json({
        accounts: [{ id: 1, name: "Checking", type: "checking", active: true }],
      }),
    ),
    http.get("/api/accounts/1/balance", () =>
      HttpResponse.json({ available: "987.50", projected: "800.00" }),
    ),
    http.get("/api/envelopes", () =>
      HttpResponse.json({ ready_to_assign: "1000.00", envelopes: [] }),
    ),
    http.get("/api/projection", () => HttpResponse.json({ points: [], upcoming: [] })),
    http.get("/api/scheduled", () => HttpResponse.json({ scheduled: [] })),
  );

  renderHome(["/?scheduled=1"]);
  expect(await screen.findByRole("dialog", { name: /^scheduled$/i })).toBeInTheDocument();
});

test("home envelopes follow the stored budget month not only the calendar", async () => {
  vi.useFakeTimers({ toFake: ["Date"], now: new Date(2026, 8, 13, 12, 0, 0) });
  const requested = [];
  const projectionMonths = [];
  sessionStorage.setItem("nmr.selectedMonth", "2026-10");
  try {
    server.use(
      ownerMe(),
      http.get("/api/accounts", () =>
        HttpResponse.json({
          accounts: [{ id: 1, name: "Checking", type: "checking", active: true }],
        }),
      ),
      http.get("/api/accounts/1/balance", () =>
        HttpResponse.json({ available: "987.50", projected: "800.00" }),
      ),
      http.get("/api/envelopes", ({ request }) => {
        requested.push(new URL(request.url).searchParams.get("month"));
        return HttpResponse.json({
          account_id: 1,
          month: "2026-10",
          ready_to_assign: "214.00",
          envelopes: [leftoverInsurance, groceriesOverspend],
        });
      }),
      http.get("/api/projection", ({ request }) => {
        const url = new URL(request.url);
        projectionMonths.push({
          month: url.searchParams.get("month"),
          from: url.searchParams.get("from"),
          to: url.searchParams.get("to"),
        });
        if (url.searchParams.get("from") === "2026-10-01") {
          return HttpResponse.json({
            from: "2026-10-01",
            to: "2026-10-31",
            points: [
              { date: "2026-10-01", projected: "800.00" },
              { date: "2026-10-11", projected: "59.99" },
            ],
            upcoming: [
              {
                date: "2026-10-11",
                payee: "Acme Property",
                amount: "-2100.00",
                projected: "59.99",
              },
            ],
            summary: {
              low_point: { date: "2026-10-11", projected: "59.99" },
              first_negative: null,
              leftover_discretionary: "1203.00",
              envelope_remaining: "1328.51",
            },
          });
        }
        return HttpResponse.json({
          points: [
            { date: "2026-09-05", projected: "517.32" },
            { date: "2026-09-30", projected: "2636.35" },
          ],
          upcoming: [],
          summary: {
            low_point: { date: "2026-09-12", projected: "59.99" },
            first_negative: null,
            leftover_discretionary: "1203.00",
            envelope_remaining: "1328.51",
          },
        });
      }),
      http.get("/api/scheduled", () => HttpResponse.json({ scheduled: [] })),
    );

    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderHome();
    expect(await screen.findByTestId("available")).toBeInTheDocument();
    expect(screen.getByTestId("budget-month-stepper")).toBeInTheDocument();
    expect(screen.getByTestId("budget-month")).toHaveTextContent("October 2026");
    expect(requested).toContain("2026-10");
    expect(requested).not.toContain("2026-09");
    expect(
      projectionMonths.some(
        (row) => row.from === "2026-10-01" && row.to === "2026-10-31" && row.month === "2026-10",
      ),
    ).toBe(true);
    expect(projectionMonths.every((row) => row.month === "2026-10")).toBe(true);
    expect(screen.getByTestId("rta")).toHaveTextContent("$214.00");
    expect(screen.getByTestId("rta-hint")).toHaveTextContent(
      /budget dollars not yet put into envelopes in october/i,
    );
    const strip = screen.getByTestId("this-month");
    expect(strip).toHaveTextContent("October");
    expect(strip).not.toHaveTextContent("This month");
    expect(strip).toHaveTextContent("Over by $600");
    expect(screen.queryByTestId("low-pill-Insurance")).not.toBeInTheDocument();
    expect(screen.getByTestId("low-point")).toHaveTextContent("$59.99 · Sun Oct 11");
    expect(screen.getByTestId("upcoming")).toHaveTextContent("Acme Property");
    expect(screen.queryByTestId("cash-flow-month-notice")).not.toBeInTheDocument();
    expect(screen.queryByText(/cash flow is from today/i)).not.toBeInTheDocument();
    expect(screen.queryByTestId("month-end-budget-callout")).not.toBeInTheDocument();
    expect(screen.getByTestId("honesty-chip")).toHaveTextContent(
      /climb ignores \$30 leftover in envelopes this month \(\$30 Insurance\)/i,
    );
    expect(screen.queryByTestId("processing")).not.toBeInTheDocument();
    const leftover = await openLeftoverList(user);
    expect(within(leftover).getByTestId("leftover-empty")).toBeInTheDocument();
    expect(within(leftover).queryByRole("button", { name: /^trim$/i })).not.toBeInTheDocument();
    expect(within(leftover).getByTestId("drawer-subtitle")).toHaveTextContent(
      /leftover is for the open calendar month/i,
    );
  } finally {
    vi.useRealTimers();
  }
});

test("home month stepper walks the shared selected month", async () => {
  vi.useFakeTimers({ toFake: ["Date"], now: new Date(2026, 8, 13, 12, 0, 0) });
  const requested = [];
  const projectionWindows = [];
  try {
    server.use(
      http.get("/api/accounts", () =>
        HttpResponse.json({
          accounts: [{ id: 1, name: "Checking", type: "checking", active: true }],
        }),
      ),
      http.get("/api/accounts/1/balance", () =>
        HttpResponse.json({ available: "500.00", projected: "500.00" }),
      ),
      http.get("/api/envelopes", ({ request }) => {
        requested.push(new URL(request.url).searchParams.get("month"));
        return HttpResponse.json({
          account_id: 1,
          month: new URL(request.url).searchParams.get("month"),
          ready_to_assign: "0.00",
          envelopes: [],
        });
      }),
      http.get("/api/projection", ({ request }) => {
        const url = new URL(request.url);
        projectionWindows.push({
          month: url.searchParams.get("month"),
          from: url.searchParams.get("from"),
          to: url.searchParams.get("to"),
        });
        if (url.searchParams.get("from") === "2026-10-01") {
          return HttpResponse.json({
            from: "2026-10-01",
            to: "2026-10-31",
            points: [
              { date: "2026-10-01", projected: "500.00" },
              { date: "2026-10-11", projected: "120.00" },
            ],
            upcoming: [],
            summary: {
              low_point: { date: "2026-10-11", projected: "120.00" },
              first_negative: null,
            },
          });
        }
        return HttpResponse.json({
          points: [{ date: "2026-09-13", projected: "500.00" }],
          upcoming: [],
          summary: {
            low_point: { date: "2026-09-13", projected: "500.00" },
            first_negative: null,
          },
        });
      }),
    );

    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderHome();
    expect(await screen.findByTestId("budget-month")).toHaveTextContent("September 2026");
    expect(screen.queryByTestId("cash-flow-month-notice")).not.toBeInTheDocument();
    expect(screen.getByTestId("low-point")).toHaveTextContent("Sep 13");
    await user.click(screen.getByRole("button", { name: /next month/i }));
    expect(await screen.findByTestId("budget-month")).toHaveTextContent("October 2026");
    expect(requested).toContain("2026-09");
    expect(requested).toContain("2026-10");
    expect(sessionStorage.getItem("nmr.selectedMonth")).toBe("2026-10");
    expect(
      projectionWindows.some(
        (row) => row.from === "2026-10-01" && row.to === "2026-10-31" && row.month === "2026-10",
      ),
    ).toBe(true);
    expect(await screen.findByTestId("low-point")).toHaveTextContent("$120.00 · Sun Oct 11");
    expect(screen.getByTestId("honesty-chip")).toHaveTextContent("Month not started");
    expect(screen.queryByTestId("cash-flow-month-notice")).not.toBeInTheDocument();
    expect(screen.queryByText(/cash flow is from today/i)).not.toBeInTheDocument();
  } finally {
    vi.useRealTimers();
  }
});

test("forward on a closed month starts at today for month quarter and year", async () => {
  vi.useFakeTimers({ toFake: ["Date"], now: new Date(2026, 9, 1, 12, 0, 0) });
  sessionStorage.setItem("nmr.selectedMonth", "2026-09");
  const projectionWindows = [];
  try {
    server.use(
      http.get("/api/accounts", () =>
        HttpResponse.json({
          accounts: [{ id: 1, name: "Personal Checking", type: "checking", active: true }],
        }),
      ),
      http.get("/api/accounts/1/balance", () =>
        HttpResponse.json({ available: "1435.00", projected: "1435.00" }),
      ),
      http.get("/api/envelopes", () =>
        HttpResponse.json({
          account_id: 1,
          month: "2026-09",
          ready_to_assign: "0.00",
          envelopes: [],
        }),
      ),
      http.get("/api/projection", ({ request }) => {
        const url = new URL(request.url);
        const from = url.searchParams.get("from");
        const to = url.searchParams.get("to");
        projectionWindows.push({ from, to });
        return HttpResponse.json({
          from,
          to,
          points: [
            { date: from, projected: "1435.00" },
            { date: to, projected: "900.00" },
          ],
          upcoming: [],
          summary: {
            low_point: { date: to, projected: "900.00" },
            first_negative: null,
          },
        });
      }),
    );

    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderHome();
    expect(await screen.findByTestId("budget-month")).toHaveTextContent("September 2026");
    expect(screen.getByRole("button", { name: /^forward$/i })).toHaveAttribute("aria-pressed", "true");
    expect(projectionWindows).toEqual(
      expect.arrayContaining([{ from: "2026-10-01", to: "2026-10-31" }]),
    );
    await user.click(screen.getByRole("button", { name: /^quarter$/i }));
    expect(projectionWindows).toEqual(
      expect.arrayContaining([{ from: "2026-10-01", to: "2026-12-30" }]),
    );
    await user.click(screen.getByRole("button", { name: /^year$/i }));
    expect(projectionWindows).toEqual(
      expect.arrayContaining([{ from: "2026-10-01", to: "2027-10-01" }]),
    );
    expect(projectionWindows.every((row) => row.from === "2026-10-01")).toBe(true);
    expect(screen.getByTestId("low-point")).not.toHaveTextContent("Sep 29");
  } finally {
    sessionStorage.removeItem("nmr.selectedMonth");
    vi.useRealTimers();
  }
});

test("opening schedules does not apply the projection", async () => {
  vi.useFakeTimers({ toFake: ["Date"], now: new Date(2026, 9, 1, 12, 0, 0) });
  sessionStorage.setItem("nmr.selectedMonth", "2026-11");
  const applied = [];
  try {
    server.use(
      ownerMe(),
      http.get("/api/accounts", () =>
        HttpResponse.json({
          accounts: [{ id: 1, name: "Checking", type: "checking", active: true }],
        }),
      ),
      http.get("/api/accounts/1/balance", () =>
        HttpResponse.json({ available: "40.00", projected: "40.00" }),
      ),
      http.get("/api/envelopes", () =>
        HttpResponse.json({ account_id: 1, month: "2026-11", ready_to_assign: "0.00", envelopes: [] }),
      ),
      http.post("/api/projection/apply", async ({ request }) => {
        applied.push(await request.json());
        return HttpResponse.json({ dry_run: true, would_retire: [], retired: [] });
      }),
    );

    renderHome();
    expect(await screen.findByTestId("budget-month")).toHaveTextContent("November 2026");
    await waitFor(() => expect(applied.length).toBeGreaterThan(0));
    expect(applied.some((body) => body.dry_run === false)).toBe(false);
    expect(applied.every((body) => body.dry_run === true)).toBe(true);
  } finally {
    sessionStorage.removeItem("nmr.selectedMonth");
    vi.useRealTimers();
  }
});

test("apply shows the rows it would retire before it writes", async () => {
  vi.useFakeTimers({ toFake: ["Date"], now: new Date(2030, 5, 1, 12, 0, 0) });
  sessionStorage.setItem("nmr.selectedMonth", "2030-06");
  const applied = [];
  try {
    server.use(
      ownerMe(),
      http.get("/api/accounts", () =>
        HttpResponse.json({
          accounts: [{ id: 1, name: "Checking", type: "checking", active: true }],
        }),
      ),
      http.get("/api/accounts/1/balance", () =>
        HttpResponse.json({ available: "40.00", projected: "40.00" }),
      ),
      http.get("/api/envelopes", () =>
        HttpResponse.json({ account_id: 1, month: "2030-06", ready_to_assign: "0.00", envelopes: [] }),
      ),
      http.post("/api/projection/apply", async ({ request }) => {
        const body = await request.json();
        applied.push(body);
        if (body.dry_run) {
          return HttpResponse.json({
            dry_run: true,
            preview_token: "preview-2030",
            would_retire: [
              { id: 9, payee: "Cedar Power", amount: "-48.00", occurred_on: "2030-06-18", reason: "planned" },
            ],
          });
        }
        return HttpResponse.json({ dry_run: false, retired: [], would_retire: [] });
      }),
    );
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderHome();
    expect(await screen.findByText("Cedar Power")).toBeInTheDocument();
    expect(applied.some((body) => body.dry_run === false)).toBe(false);
    await user.click(screen.getByRole("button", { name: /apply projection/i }));
    await waitFor(() => expect(applied.some((body) => body.dry_run === false && body.preview_token === "preview-2030")).toBe(true));
  } finally {
    sessionStorage.removeItem("nmr.selectedMonth");
    vi.useRealTimers();
  }
});

test("forward year on a future month stays inside 365 days and materializes for an owner", async () => {
  vi.useFakeTimers({ toFake: ["Date"], now: new Date(2026, 9, 1, 12, 0, 0) });
  sessionStorage.setItem("nmr.selectedMonth", "2026-11");
  const projectionWindows = [];
  const applied = [];
  try {
    server.use(
      ownerMe(),
      http.get("/api/accounts", () =>
        HttpResponse.json({
          accounts: [{ id: 1, name: "Personal Checking", type: "checking", active: true }],
        }),
      ),
      http.get("/api/accounts/1/balance", () =>
        HttpResponse.json({ available: "4584.02", projected: "4584.02" }),
      ),
      http.get("/api/envelopes", () =>
        HttpResponse.json({
          account_id: 1,
          month: "2026-11",
          ready_to_assign: "0.00",
          envelopes: [],
        }),
      ),
      http.post("/api/projection/apply", async ({ request }) => {
        const body = await request.json();
        applied.push(body);
        if (body.dry_run) {
          return HttpResponse.json({ dry_run: true, preview_token: "sample-preview", would_retire: [] });
        }
        return HttpResponse.json({ dry_run: false, retired: [], would_retire: [] });
      }),
      http.get("/api/projection", ({ request }) => {
        const url = new URL(request.url);
        projectionWindows.push({
          from: url.searchParams.get("from"),
          to: url.searchParams.get("to"),
        });
        const from = url.searchParams.get("from");
        const to = url.searchParams.get("to");
        return HttpResponse.json({
          from,
          to,
          points: [
            { date: from, projected: "4584.02" },
            { date: to, projected: "1000.00" },
          ],
          upcoming: [{ date: "2026-11-01", payee: "Rent", amount: "-1650.00", projected: "2934.02" }],
          summary: {
            low_point: { date: to, projected: "1000.00" },
            first_negative: null,
          },
        });
      }),
    );

    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderHome();
    expect(await screen.findByTestId("budget-month")).toHaveTextContent("November 2026");
    await user.click(screen.getByRole("button", { name: /^year$/i }));
    expect(await screen.findByText("Rent")).toBeInTheDocument();
    const apply = screen.getByRole("button", { name: /apply projection/i });
    await waitFor(() => expect(apply).toBeEnabled());
    await user.click(apply);
    const yearWindow = [...projectionWindows].reverse().find((row) => row.from === "2026-11-01");
    expect(yearWindow).toBeTruthy();
    expect(yearWindow.to).toBe("2027-10-01");
    expect(yearWindow.to < "2027-11-01").toBe(true);
    await waitFor(() =>
      expect(
        applied.some(
          (body) =>
            body.dry_run === false &&
            body.to === "2026-12-30" &&
            body.preview_token === "sample-preview" &&
            body.account_id === 1,
        ),
      ).toBe(true),
    );
    expect(applied.some((body) => body.dry_run === false && body.to === "2027-10-01")).toBe(false);
    expect(screen.getByTestId("chart-x-start").textContent).toMatch(/2026/);
    expect(screen.getByTestId("chart-x-dip").textContent).toMatch(/2027/);
    expect(screen.queryByTestId("chart-x-end")).not.toBeInTheDocument();
  } finally {
    sessionStorage.removeItem("nmr.selectedMonth");
    vi.useRealTimers();
  }
});

test("a projection 400 shows the error instead of an empty plan list", async () => {
  vi.useFakeTimers({ toFake: ["Date"], now: new Date(2026, 9, 1, 12, 0, 0) });
  sessionStorage.setItem("nmr.selectedMonth", "2027-11");
  try {
    server.use(
      http.get("/api/accounts", () =>
        HttpResponse.json({
          accounts: [{ id: 1, name: "Checking", type: "checking", active: true }],
        }),
      ),
      http.get("/api/accounts/1/balance", () =>
        HttpResponse.json({ available: "100.00", projected: "100.00" }),
      ),
      http.get("/api/envelopes", () =>
        HttpResponse.json({ ready_to_assign: "0.00", envelopes: [] }),
      ),
    );
    renderHome();
    expect(await screen.findByTestId("projection-error")).toHaveTextContent(/365 days/i);
    expect(screen.queryByText(/no planned activity/i)).not.toBeInTheDocument();
  } finally {
    sessionStorage.removeItem("nmr.selectedMonth");
    vi.useRealTimers();
  }
});

test("home past month cash flow uses that month's path not today's available", async () => {
  vi.useFakeTimers({ toFake: ["Date"], now: new Date(2026, 8, 17, 12, 0, 0) });
  const projectionWindows = [];
  try {
    server.use(
      http.get("/api/accounts", () =>
        HttpResponse.json({
          accounts: [{ id: 1, name: "Checking", type: "checking", active: true }],
        }),
      ),
      http.get("/api/accounts/1/balance", () =>
        HttpResponse.json({ available: "4694.02", projected: "4694.02" }),
      ),
      http.get("/api/envelopes", ({ request }) =>
        HttpResponse.json({
          account_id: 1,
          month: new URL(request.url).searchParams.get("month"),
          ready_to_assign: "0.00",
          envelopes: [],
        }),
      ),
      http.get("/api/projection", ({ request }) => {
        const url = new URL(request.url);
        projectionWindows.push({
          month: url.searchParams.get("month"),
          from: url.searchParams.get("from"),
          to: url.searchParams.get("to"),
        });
        if (url.searchParams.get("from") === "2026-08-01") {
          return HttpResponse.json({
            from: "2026-08-01",
            to: "2026-08-31",
            points: [
              { date: "2026-08-01", projected: "5000.00" },
              { date: "2026-08-03", projected: "2434.66" },
              { date: "2026-08-31", projected: "4211.22" },
            ],
            upcoming: [],
            summary: {
              low_point: { date: "2026-08-03", projected: "2434.66" },
              first_negative: null,
              unscheduled_remaining: "0.00",
            },
          });
        }
        return HttpResponse.json({
          points: [{ date: "2026-09-17", projected: "4694.02" }],
          upcoming: [],
          summary: {
            low_point: { date: "2026-09-17", projected: "4694.02" },
            first_negative: null,
          },
        });
      }),
    );

    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderHome();
    expect(await screen.findByTestId("available")).toHaveTextContent("$4,694.02");
    await user.click(screen.getByRole("button", { name: /previous month/i }));
    expect(await screen.findByTestId("budget-month")).toHaveTextContent("August 2026");
    expect(
      projectionWindows.some(
        (row) => row.from === "2026-09-17" && row.to === "2026-10-17" && row.month === "2026-08",
      ),
    ).toBe(true);
    expect(
      projectionWindows.some((row) => row.from === "2026-08-01" && row.month === "2026-08"),
    ).toBe(false);
    await user.click(screen.getByRole("button", { name: /^backward$/i }));
    expect(
      projectionWindows.some(
        (row) => row.from === "2026-08-01" && row.to === "2026-08-31" && row.month === "2026-08",
      ),
    ).toBe(true);
    expect(await screen.findByTestId("low-point")).toHaveTextContent("$2,434.66 · Mon Aug 3");
    expect(screen.getByTestId("available")).toHaveTextContent("$4,694.02");
    expect(screen.getByTestId("low-point")).not.toHaveTextContent("$4,694.02");
    expect(screen.queryByTestId("cash-flow-month-notice")).not.toBeInTheDocument();
  } finally {
    vi.useRealTimers();
  }
});

test("honesty strip sits under month stepper before issues and the cash-flow chart", async () => {
  vi.useFakeTimers({ toFake: ["Date"], now: new Date(2026, 8, 17, 12, 0, 0) });
  try {
    server.use(
      http.get("/api/projection", () =>
        HttpResponse.json({
          points: [
            { date: "2026-09-01", projected: "500.00" },
            { date: "2026-09-30", projected: "2300.00" },
          ],
          upcoming: [],
          summary: {
            low_point: { date: "2026-09-12", projected: "200.00" },
            first_negative: null,
          },
        }),
      ),
      ...homeHandlers({
        envelopes: [leftoverInsurance, groceriesOverspend],
      }),
    );

    renderHome();
    const honesty = await screen.findByTestId("honesty-chip");
    expect(honesty).toHaveTextContent(
      /climb ignores \$30 leftover in envelopes this month \(\$30 Insurance\)/i,
    );
    const stepper = screen.getByTestId("budget-month-stepper");
    const issues = screen.getByTestId("this-month");
    const chart = screen.getByRole("img", { name: /projected from/i });
    expect(stepper.compareDocumentPosition(honesty) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(honesty.compareDocumentPosition(issues) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(honesty.compareDocumentPosition(chart) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(chart.compareDocumentPosition(honesty) & Node.DOCUMENT_POSITION_FOLLOWING).toBeFalsy();
    expect(screen.getByTestId("curve-underlay")).toBeInTheDocument();
  } finally {
    vi.useRealTimers();
  }
});

test("home does not show month not started when the month has ledger activity", async () => {
  vi.useFakeTimers({ toFake: ["Date"], now: new Date(2026, 8, 17, 12, 0, 0) });
  try {
    server.use(
      http.get("/api/accounts", () =>
        HttpResponse.json({
          accounts: [{ id: 1, name: "Checking", type: "checking", active: true }],
        }),
      ),
      http.get("/api/accounts/1/balance", () =>
        HttpResponse.json({ available: "225.00", projected: "225.00" }),
      ),
      http.get("/api/envelopes", () =>
        HttpResponse.json({
          account_id: 1,
          month: "2026-09",
          ready_to_assign: "0.00",
          has_ledger_activity: true,
          month_income: "0.00",
          envelopes: [],
        }),
      ),
      http.get("/api/projection", () =>
        HttpResponse.json({
          points: [{ date: "2026-09-17", projected: "225.00" }],
          upcoming: [],
          summary: {
            low_point: { date: "2026-09-17", projected: "225.00" },
            first_negative: null,
          },
        }),
      ),
    );

    renderHome();
    expect(await screen.findByTestId("budget-month")).toHaveTextContent("September 2026");
    expect(await screen.findByTestId("available")).toHaveTextContent("$225.00");
    expect(screen.queryByText("Month not started")).not.toBeInTheDocument();
    expect(screen.queryByTestId("honesty-chip")).not.toBeInTheDocument();
  } finally {
    vi.useRealTimers();
  }
});


