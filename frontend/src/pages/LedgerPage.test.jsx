import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { SWRConfig } from "swr";
import { MemoryRouter } from "react-router-dom";
import { http, HttpResponse } from "msw";
import { addUtcDays, todayIso } from "../projectionRange.js";
import LedgerPage from "./LedgerPage.jsx";
import { server } from "../test/server.js";

function asRole(role) {
  server.use(
    http.get("/api/auth/me", () =>
      HttpResponse.json({ id: 2, username: role, email: `${role}@example.com`, role, is_active: true }),
    ),
  );
}

function renderLedger(initial = "/ledger") {
  return render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <MemoryRouter initialEntries={[initial]}>
        <LedgerPage />
      </MemoryRouter>
    </SWRConfig>,
  );
}

const sampleAccounts = [
  { id: 1, name: "Personal Checking", type: "checking", active: true, first_ledger_month: "2026-10" },
  { id: 2, name: "Reserve Savings", type: "savings", active: true, first_ledger_month: "2026-10" },
];

const sampleEntries = [
  {
    id: 1,
    account_id: 1,
    payee: "Corner Market",
    amount: "-86.24",
    occurred_on: "2026-12-20",
    posted_on: "2026-12-20",
    status: "cleared",
    splits: [{ category: "Groceries", amount: "86.24" }],
  },
  {
    id: 2,
    account_id: 1,
    payee: "Payroll",
    amount: "2450.00",
    occurred_on: "2026-12-19",
    posted_on: "2026-12-19",
    status: "cleared",
    splits: [{ category: "Income", amount: "2450.00" }],
  },
];

test("Register renders Account column, grouped rows, search, category filter, and recategorize side drawer", async () => {
  const patches = [];
  asRole("owner");
  server.use(
    http.get("/api/accounts", () => HttpResponse.json({ accounts: sampleAccounts })),
    http.get("/api/categories", () =>
      HttpResponse.json({ categories: [{ id: 1, name: "Groceries" }, { id: 2, name: "Dining" }] }),
    ),
    http.get("/api/ledger", () =>
      HttpResponse.json({ entries: sampleEntries, limit: 200, capped: false }),
    ),
    http.patch("/api/ledger/1", async ({ request }) => {
      const body = await request.json();
      patches.push(body);
      return HttpResponse.json({ entry: { ...sampleEntries[0], ...body } });
    }),
  );

  const user = userEvent.setup();
  renderLedger();

  expect(await screen.findByText("Corner Market")).toBeInTheDocument();
  expect(screen.getByText("Payroll")).toBeInTheDocument();
  expect(screen.getByRole("columnheader", { name: /^account$/i })).toBeInTheDocument();
  expect(screen.queryByRole("columnheader", { name: /^status$/i })).not.toBeInTheDocument();

  await user.type(screen.getByLabelText(/search register/i), "Corner");
  expect(screen.getByText("Corner Market")).toBeInTheDocument();
  expect(screen.queryByText("Payroll")).not.toBeInTheDocument();

  await user.click(screen.getByText("Corner Market"));
  const drawer = await screen.findByTestId("tx-inspect-drawer");
  await user.selectOptions(within(drawer).getByLabelText(/^category$/i), "Dining");
  await user.click(within(drawer).getByRole("button", { name: /save category/i }));

  await waitFor(() => expect(patches).toHaveLength(1));
  expect(patches[0]).toMatchObject({ splits: [{ category: "Dining", amount: "86.24" }] });
});

test("Add transaction defaults today-or-earlier to cleared, switches future dates to planned, and honors manual status override", async () => {
  const posts = [];
  const today = todayIso();
  const futureDate = addUtcDays(today, 5);
  asRole("owner");
  server.use(
    http.get("/api/accounts", () => HttpResponse.json({ accounts: sampleAccounts })),
    http.get("/api/ledger", () => HttpResponse.json({ entries: [], limit: 200, capped: false })),
    http.post("/api/ledger", async ({ request }) => {
      const body = await request.json();
      posts.push(body);
      return HttpResponse.json({ entry: { id: posts.length + 10, ...body, splits: [] } });
    }),
  );

  const user = userEvent.setup();
  renderLedger();

  await user.click(await screen.findByRole("button", { name: /add transaction/i }));
  const drawer = await screen.findByTestId("tx-edit-drawer");
  expect(within(drawer).getByLabelText(/status/i)).toHaveValue("cleared");

  // Changing to future date auto-switches untouched status to planned
  const dateInput = within(drawer).getByLabelText(/occurred on/i);
  await user.clear(dateInput);
  await user.type(dateInput, futureDate);
  expect(within(drawer).getByLabelText(/status/i)).toHaveValue("planned");

  await user.type(within(drawer).getByLabelText(/payee/i), "Future Electric");
  await user.type(within(drawer).getByLabelText(/amount/i), "142.00");
  await user.click(within(drawer).getByRole("button", { name: /save transaction/i }));

  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0]).toMatchObject({
    payee: "Future Electric",
    amount: "-142.00",
    occurred_on: futureDate,
    status: "planned",
  });
});

test("Add transaction supports Inflow (+), linked transfers, debt links, and guards against double-submit", async () => {
  const posts = [];
  let release;
  asRole("owner");
  server.use(
    http.get("/api/accounts", () => HttpResponse.json({ accounts: sampleAccounts })),
    http.get("/api/debts", () =>
      HttpResponse.json({ debts: [{ id: 7, name: "Harbor Card", status: "active" }] }),
    ),
    http.get("/api/ledger", () => HttpResponse.json({ entries: [], limit: 200, capped: false })),
    http.post("/api/ledger", async ({ request }) => {
      posts.push(await request.json());
      await new Promise((resolve) => {
        release = resolve;
      });
      return HttpResponse.json({ entry: { id: 12, splits: [] } });
    }),
  );

  const user = userEvent.setup();
  renderLedger();

  await user.click(await screen.findByRole("button", { name: /add transaction/i }));
  const drawer = await screen.findByTestId("tx-edit-drawer");
  await user.click(within(drawer).getByRole("button", { name: /inflow/i }));
  await user.type(within(drawer).getByLabelText(/payee/i), "Savings Pull");
  await user.type(within(drawer).getByLabelText(/amount/i), "250.00");
  await user.selectOptions(within(drawer).getByLabelText(/applies to debt/i), "7");
  await user.selectOptions(within(drawer).getByLabelText(/transfer account/i), "2");

  const saveBtn = within(drawer).getByRole("button", { name: /save transaction/i });
  await user.click(saveBtn);
  expect(within(drawer).getByRole("button", { name: /saving/i })).toBeDisabled();
  await user.click(within(drawer).getByRole("button", { name: /saving/i }));
  release();

  await waitFor(() => expect(screen.queryByTestId("tx-edit-drawer")).not.toBeInTheDocument());
  expect(posts).toHaveLength(1);
  expect(posts[0]).toMatchObject({
    payee: "Savings Pull",
    amount: "250.00",
    debt_id: 7,
    transfer_account_id: 2,
  });
});

test("Register rejects zero or non-numeric amounts and surfaces server 400 errors on save", async () => {
  let posts = 0;
  asRole("owner");
  server.use(
    http.get("/api/accounts", () => HttpResponse.json({ accounts: sampleAccounts })),
    http.get("/api/ledger", () => HttpResponse.json({ entries: [], limit: 200, capped: false })),
    http.post("/api/ledger", () => {
      posts += 1;
      return HttpResponse.json({ detail: "Date outside allowed range" }, { status: 400 });
    }),
  );

  const user = userEvent.setup();
  renderLedger();

  await user.click(await screen.findByRole("button", { name: /add transaction/i }));
  const drawer = await screen.findByTestId("tx-edit-drawer");
  await user.type(within(drawer).getByLabelText(/payee/i), "Test Store");
  await user.type(within(drawer).getByLabelText(/amount/i), "nope");
  await user.click(within(drawer).getByRole("button", { name: /save transaction/i }));
  expect(await within(drawer).findByRole("alert")).toBeInTheDocument();

  await user.clear(within(drawer).getByLabelText(/amount/i));
  await user.type(within(drawer).getByLabelText(/amount/i), "0");
  await user.click(within(drawer).getByRole("button", { name: /save transaction/i }));
  expect(await within(drawer).findByRole("alert")).toBeInTheDocument();
  expect(posts).toBe(0);

  await user.clear(within(drawer).getByLabelText(/amount/i));
  await user.type(within(drawer).getByLabelText(/amount/i), "25.00");
  await user.click(within(drawer).getByRole("button", { name: /save transaction/i }));
  expect(await within(drawer).findByRole("alert")).toHaveTextContent(/date outside allowed range/i);
  expect(posts).toBe(1);
});

test("Transaction inspector shows multi-split breakdowns and Edit pre-populates debt and transfer links", async () => {
  const patches = [];
  const splitEntry = {
    id: 5,
    account_id: 1,
    payee: "Warehouse Club",
    amount: "-150.00",
    occurred_on: "2026-12-18",
    posted_on: "2026-12-18",
    status: "cleared",
    debt_id: 7,
    linked: { account_id: 2 },
    splits: [
      { category: "Groceries", amount: "100.00" },
      { category: "Household", amount: "50.00" },
    ],
  };
  asRole("owner");
  server.use(
    http.get("/api/accounts", () => HttpResponse.json({ accounts: sampleAccounts })),
    http.get("/api/debts", () =>
      HttpResponse.json({ debts: [{ id: 7, name: "Harbor Card", status: "active" }] }),
    ),
    http.get("/api/ledger", () => HttpResponse.json({ entries: [splitEntry], limit: 200, capped: false })),
    http.patch("/api/ledger/5", async ({ request }) => {
      patches.push(await request.json());
      return HttpResponse.json({ entry: splitEntry });
    }),
  );

  const user = userEvent.setup();
  renderLedger();

  await user.click(await screen.findByText("Warehouse Club"));
  const inspect = await screen.findByTestId("tx-inspect-drawer");
  expect(within(inspect).getByTestId("tx-splits")).toHaveTextContent("Groceries");
  expect(within(inspect).getByTestId("tx-splits")).toHaveTextContent("Household");

  await user.click(within(inspect).getByRole("button", { name: /edit details/i }));
  const edit = await screen.findByTestId("tx-edit-drawer");
  expect(within(edit).getByLabelText(/applies to debt/i)).toHaveValue("7");
  expect(within(edit).getByLabelText(/transfer account/i)).toHaveValue("2");

  // Clear transfer link and save
  await user.selectOptions(within(edit).getByLabelText(/transfer account/i), "");
  await user.click(within(edit).getByRole("button", { name: /save transaction/i }));
  await waitFor(() => expect(patches).toHaveLength(1));
  expect(patches[0].transfer_account_id).toBeNull();
});

test("Delete shows undo bar, Undo restores the row without calling DELETE, and pagehide commits pending delete", async () => {
  const deletedIds = [];
  asRole("owner");
  server.use(
    http.get("/api/accounts", () => HttpResponse.json({ accounts: sampleAccounts })),
    http.get("/api/ledger", () => HttpResponse.json({ entries: sampleEntries, limit: 200, capped: false })),
    http.delete("/api/ledger/:id", ({ params }) => {
      deletedIds.push(params.id);
      return HttpResponse.json({ deleted: true });
    }),
  );

  const user = userEvent.setup();
  renderLedger();

  await user.click(await screen.findByText("Corner Market"));
  await user.click(within(await screen.findByTestId("tx-inspect-drawer")).getByRole("button", { name: /^delete$/i }));

  const undoBar = await screen.findByTestId("undo-bar");
  expect(screen.queryByText("Corner Market")).not.toBeInTheDocument();
  await user.click(within(undoBar).getByRole("button", { name: /undo/i }));
  expect(screen.getByText("Corner Market")).toBeInTheDocument();
  expect(deletedIds).toHaveLength(0);

  // Delete again and fire pagehide to flush immediately
  await user.click(screen.getByText("Corner Market"));
  await user.click(within(await screen.findByTestId("tx-inspect-drawer")).getByRole("button", { name: /^delete$/i }));
  expect(await screen.findByTestId("undo-bar")).toBeInTheDocument();
  fireEvent(window, new Event("pagehide"));
  await waitFor(() => expect(deletedIds).toEqual(["1"]));
});

test("Deleting a scheduled row is blocked with a link to Scheduled Bills instead of calling DELETE", async () => {
  let deleteCalls = 0;
  asRole("owner");
  server.use(
    http.get("/api/accounts", () => HttpResponse.json({ accounts: sampleAccounts })),
    http.get("/api/ledger", () =>
      HttpResponse.json({
        entries: [{ ...sampleEntries[0], scheduled_id: 44, status: "planned", posted_on: null }],
        limit: 200,
        capped: false,
      }),
    ),
    http.delete("/api/ledger/:id", () => {
      deleteCalls += 1;
      return HttpResponse.json({ deleted: true });
    }),
  );

  const user = userEvent.setup();
  renderLedger();

  await user.click(await screen.findByText("Corner Market"));
  await user.click(within(await screen.findByTestId("tx-inspect-drawer")).getByRole("button", { name: /^delete$/i }));

  const notice = await screen.findByTestId("scheduled-delete-block");
  expect(within(notice).getByRole("link")).toHaveAttribute("href", expect.stringContaining("scheduled"));
  expect(deleteCalls).toBe(0);
});

test("Month stepper shifts ledger query range, stops at first_ledger_month, and supports sorting", async () => {
  const ranges = [];
  asRole("owner");
  server.use(
    http.get("/api/accounts", () =>
      HttpResponse.json({
        accounts: [{ ...sampleAccounts[0], first_ledger_month: "2026-11" }],
      }),
    ),
    http.get("/api/ledger", ({ request }) => {
      const params = new URL(request.url).searchParams;
      ranges.push({ from: params.get("date_from"), to: params.get("date_to") });
      return HttpResponse.json({ entries: sampleEntries, limit: 200, capped: false });
    }),
  );

  const user = userEvent.setup();
  renderLedger("/ledger?month=2026-12");

  expect(await screen.findByTestId("ledger-month")).toHaveTextContent("December 2026");
  await user.click(screen.getByRole("button", { name: /previous month/i }));
  expect(await screen.findByTestId("ledger-month")).toHaveTextContent("November 2026");
  expect(screen.getByRole("button", { name: /previous month/i })).toBeDisabled();
  await waitFor(() =>
    expect(ranges.some((r) => r.from === "2026-11-01" && r.to === "2026-11-30")).toBe(true),
  );

  // Sort by payee ascending puts Corner Market before Payroll
  await user.selectOptions(screen.getByLabelText(/sort transactions/i), "payee:asc");
  const rows = screen.getAllByTestId(/^ledger-row-/);
  expect(rows[0]).toHaveTextContent("Corner Market");
  expect(rows[1]).toHaveTextContent("Payroll");
});

test("viewer does not see Add transaction or inspector write controls", async () => {
  asRole("viewer");
  server.use(
    http.get("/api/accounts", () => HttpResponse.json({ accounts: sampleAccounts })),
    http.get("/api/ledger", () => HttpResponse.json({ entries: sampleEntries, limit: 200, capped: false })),
  );

  const user = userEvent.setup();
  renderLedger();

  expect(await screen.findByText("Corner Market")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /add transaction/i })).not.toBeInTheDocument();

  await user.click(screen.getByText("Corner Market"));
  const inspect = await screen.findByTestId("tx-inspect-drawer");
  expect(within(inspect).queryByRole("button", { name: /save category/i })).not.toBeInTheDocument();
  expect(within(inspect).queryByRole("button", { name: /edit details/i })).not.toBeInTheDocument();
  expect(within(inspect).queryByRole("button", { name: /^delete$/i })).not.toBeInTheDocument();
});

test("Failed delete restores the row and surfaces the server error alert", async () => {
  asRole("owner");
  server.use(
    http.get("/api/accounts", () => HttpResponse.json({ accounts: sampleAccounts })),
    http.get("/api/ledger", () => HttpResponse.json({ entries: sampleEntries, limit: 200, capped: false })),
    http.delete("/api/ledger/1", () =>
      HttpResponse.json({ detail: "Linked transfer counterpart is restricted" }, { status: 403 }),
    ),
  );

  const user = userEvent.setup();
  renderLedger();

  await user.click(await screen.findByText("Corner Market"));
  await user.click(within(await screen.findByTestId("tx-inspect-drawer")).getByRole("button", { name: /^delete$/i }));
  expect(await screen.findByTestId("undo-bar")).toBeInTheDocument();
  fireEvent(window, new Event("pagehide"));

  expect(await screen.findByRole("alert")).toHaveTextContent(/linked transfer counterpart is restricted/i);
  expect(screen.getByText("Corner Market")).toBeInTheDocument();
});

test("Status filters (Planned, Cleared) and account filter chips query and filter rows accurately", async () => {
  const seenAccounts = [];
  asRole("owner");
  server.use(
    http.get("/api/accounts", () => HttpResponse.json({ accounts: sampleAccounts })),
    http.get("/api/ledger", ({ request }) => {
      seenAccounts.push(new URL(request.url).searchParams.get("account_id"));
      return HttpResponse.json({
        entries: [
          ...sampleEntries,
          {
            id: 3,
            account_id: 1,
            payee: "Planned Electric",
            amount: "-140.00",
            occurred_on: "2026-12-28",
            posted_on: null,
            status: "planned",
            processing: false,
            splits: [{ category: "Utilities", amount: "140.00" }],
          },
        ],
        limit: 200,
        capped: false,
      });
    }),
  );

  const user = userEvent.setup();
  renderLedger();

  expect(await screen.findByText("Planned Electric")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: /^planned$/i }));
  expect(screen.getByText("Planned Electric")).toBeInTheDocument();
  expect(screen.queryByText("Corner Market")).not.toBeInTheDocument();

  await user.click(within(screen.getByRole("group", { name: /status filter/i })).getByRole("button", { name: /^all$/i }));
  await user.click(screen.getByRole("button", { name: "Reserve Savings" }));
  await waitFor(() => expect(seenAccounts).toContain("2"));
});

test("Edit drawer dismiss via Escape discards edits without sending a PATCH", async () => {
  let patches = 0;
  asRole("owner");
  server.use(
    http.get("/api/accounts", () => HttpResponse.json({ accounts: sampleAccounts })),
    http.get("/api/ledger", () => HttpResponse.json({ entries: sampleEntries, limit: 200, capped: false })),
    http.patch("/api/ledger/:id", () => {
      patches += 1;
      return HttpResponse.json({ entry: sampleEntries[0] });
    }),
  );

  const user = userEvent.setup();
  renderLedger();

  await user.click(await screen.findByText("Corner Market"));
  await user.click(within(await screen.findByTestId("tx-inspect-drawer")).getByRole("button", { name: /edit details/i }));
  const edit = await screen.findByTestId("tx-edit-drawer");
  await user.type(within(edit).getByLabelText(/payee/i), " Changed");
  await user.keyboard("{Escape}");

  expect(screen.queryByTestId("tx-edit-drawer")).not.toBeInTheDocument();
  expect(patches).toBe(0);
});

test("Ledger displays loading indicator while a month fetch is in flight", async () => {
  let resolveFetch;
  asRole("owner");
  server.use(
    http.get("/api/accounts", () => HttpResponse.json({ accounts: sampleAccounts })),
    http.get(
      "/api/ledger",
      () =>
        new Promise((resolve) => {
          resolveFetch = () => resolve(HttpResponse.json({ entries: sampleEntries, limit: 200, capped: false }));
        }),
    ),
  );

  renderLedger();
  expect(await screen.findByText(/loading this month/i)).toBeInTheDocument();
  resolveFetch();
  expect(await screen.findByText("Corner Market")).toBeInTheDocument();
});
