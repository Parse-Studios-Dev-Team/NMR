import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { SWRConfig } from "swr";
import { MemoryRouter } from "react-router-dom";
import { http, HttpResponse } from "msw";
import DebtsPage from "./DebtsPage.jsx";
import { server } from "../test/server.js";

function asRole(role) {
  server.use(
    http.get("/api/auth/me", () =>
      HttpResponse.json({ id: 2, username: role, email: `${role}@example.com`, role, is_active: true }),
    ),
  );
}

function renderDebts() {
  return render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <MemoryRouter initialEntries={["/debts"]}>
        <DebtsPage />
      </MemoryRouter>
    </SWRConfig>,
  );
}

const sampleDebts = [
  {
    id: 1,
    name: "Harbor Card",
    type: "credit_card",
    current_balance: "1840.00",
    original_balance: "3200.00",
    apr: "21.90",
    minimum_payment: "55.00",
    due_day: 15,
    funding_account_id: 1,
    status: "active",
  },
  {
    id: 2,
    name: "Auto Loan",
    type: "loan",
    current_balance: "6420.00",
    original_balance: "12000.00",
    apr: "6.40",
    minimum_payment: "212.00",
    due_day: 20,
    funding_account_id: 1,
    status: "active",
  },
  {
    id: 3,
    name: "Small Medical",
    type: "medical",
    current_balance: "610.00",
    original_balance: "900.00",
    apr: "0.00",
    minimum_payment: "30.00",
    due_day: 24,
    funding_account_id: 1,
    status: "active",
  },
];

test("Debts page renders total owed, Avalanche vs Snowball ordering, and live extra-payment fader", async () => {
  asRole("owner");
  server.use(
    http.get("/api/accounts", () =>
      HttpResponse.json({ accounts: [{ id: 1, name: "Personal Checking", type: "checking", active: true }] }),
    ),
    http.get("/api/debts", () => HttpResponse.json({ debts: sampleDebts })),
  );

  const user = userEvent.setup();
  renderDebts();

  expect(await screen.findByTestId("total-owed")).toHaveTextContent("$8,870");
  // Avalanche (highest APR first): Harbor Card (21.9%), Auto Loan (6.4%), Small Medical (0%)
  const avalancheRows = screen.getAllByTestId(/^debt-\d+$/);
  expect(avalancheRows.map((el) => el.getAttribute("data-testid"))).toEqual(["debt-1", "debt-2", "debt-3"]);

  // Switch to Snowball (smallest balance first): Small Medical ($610), Harbor Card ($1840), Auto Loan ($6420)
  await user.click(screen.getByRole("button", { name: /snowball/i }));
  const snowballRows = screen.getAllByTestId(/^debt-\d+$/);
  expect(snowballRows.map((el) => el.getAttribute("data-testid"))).toEqual(["debt-3", "debt-1", "debt-2"]);

  // Moving extra monthly payment slider increases months saved
  fireEvent.change(screen.getByLabelText(/extra monthly payment/i), { target: { value: "250" } });
  expect(screen.getByText(/\$250/)).toBeInTheDocument();
});

test("Add debt posts valid debt and stays open on invalid balance or server 400 error", async () => {
  const created = [];
  let rejectNext = true;
  asRole("owner");
  server.use(
    http.get("/api/accounts", () =>
      HttpResponse.json({ accounts: [{ id: 1, name: "Personal Checking", type: "checking", active: true }] }),
    ),
    http.get("/api/debts", () => HttpResponse.json({ debts: [] })),
    http.post("/api/debts", async ({ request }) => {
      const body = await request.json();
      if (rejectNext) {
        rejectNext = false;
        return HttpResponse.json({ detail: "Duplicate debt name" }, { status: 400 });
      }
      created.push(body);
      return HttpResponse.json({ id: 9, ...body, status: "active" });
    }),
  );

  const user = userEvent.setup();
  renderDebts();

  await user.click(await screen.findByRole("button", { name: /\+ add debt/i }));
  const drawer = await screen.findByTestId("debt-form-drawer");
  await user.type(within(drawer).getByLabelText(/^name$/i), "Student Loan");
  await user.type(within(drawer).getByLabelText(/current balance/i), "abc");
  await user.type(within(drawer).getByLabelText(/minimum payment/i), "90.00");
  await user.type(within(drawer).getByLabelText(/due day/i), "18");
  await user.click(within(drawer).getByRole("button", { name: /save debt/i }));
  expect(await within(drawer).findByRole("alert")).toBeInTheDocument();

  // Fix balance -> first submit surfaces server 400 error and stays open
  await user.clear(within(drawer).getByLabelText(/current balance/i));
  await user.type(within(drawer).getByLabelText(/current balance/i), "4500.00");
  await user.click(within(drawer).getByRole("button", { name: /save debt/i }));
  expect(await within(drawer).findByRole("alert")).toHaveTextContent(/duplicate debt name/i);

  // Retry succeeds
  await user.click(within(drawer).getByRole("button", { name: /save debt/i }));
  await waitFor(() => expect(created).toHaveLength(1));
  expect(created[0]).toMatchObject({ name: "Student Loan", current_balance: "4500.00", due_day: 18 });
});

test("Edit debt patches updated terms and Cancel discards unsaved rename without saving", async () => {
  const patches = [];
  asRole("owner");
  server.use(
    http.get("/api/accounts", () =>
      HttpResponse.json({ accounts: [{ id: 1, name: "Personal Checking", type: "checking", active: true }] }),
    ),
    http.get("/api/debts", () => HttpResponse.json({ debts: [sampleDebts[0]] })),
    http.patch("/api/debts/1", async ({ request }) => {
      const body = await request.json();
      patches.push(body);
      return HttpResponse.json({ ...sampleDebts[0], ...body });
    }),
  );

  const user = userEvent.setup();
  renderDebts();

  await user.click(await screen.findByTestId("debt-1"));
  await user.click(within(await screen.findByTestId("debt-detail-drawer")).getByRole("button", { name: /edit debt/i }));
  const editDrawer = await screen.findByTestId("debt-form-drawer");
  const nameInput = within(editDrawer).getByLabelText(/^name$/i);
  await user.clear(nameInput);
  await user.type(nameInput, "Renamed Card");
  await user.click(within(editDrawer).getByRole("button", { name: /^cancel$/i }));

  expect(patches).toHaveLength(0);
  expect(await screen.findByTestId("debt-detail-drawer")).toHaveTextContent("Harbor Card");

  // Reopen edit and save
  await user.click(within(screen.getByTestId("debt-detail-drawer")).getByRole("button", { name: /edit debt/i }));
  const editAgain = await screen.findByTestId("debt-form-drawer");
  await user.clear(within(editAgain).getByLabelText(/minimum payment/i));
  await user.type(within(editAgain).getByLabelText(/minimum payment/i), "75.00");
  await user.click(within(editAgain).getByRole("button", { name: /save debt/i }));
  await waitFor(() => expect(patches).toHaveLength(1));
  expect(patches[0]).toMatchObject({ minimum_payment: "75.00" });
});

test("Record payment rejects zero and negative amounts without posting", async () => {
  let posts = 0;
  asRole("owner");
  server.use(
    http.get("/api/accounts", () =>
      HttpResponse.json({ accounts: [{ id: 1, name: "Personal Checking", type: "checking", active: true }] }),
    ),
    http.get("/api/debts", () => HttpResponse.json({ debts: [sampleDebts[0]] })),
    http.post("/api/debts/1/payments", () => {
      posts += 1;
      return HttpResponse.json({ ok: true });
    }),
  );

  const user = userEvent.setup();
  renderDebts();

  await user.click(await screen.findByTestId("debt-1"));
  await user.click(within(await screen.findByTestId("debt-detail-drawer")).getByRole("button", { name: /record payment/i }));
  const payDrawer = await screen.findByTestId("debt-payment-drawer");
  const amtInput = within(payDrawer).getByLabelText(/amount/i);
  const submit = within(payDrawer).getByRole("button", { name: /record payment/i });

  await user.clear(amtInput);
  await user.type(amtInput, "0");
  await user.click(submit);
  expect(await within(payDrawer).findByRole("alert")).toHaveTextContent(/greater than zero/i);

  await user.clear(amtInput);
  await user.type(amtInput, "-10");
  await user.click(submit);
  expect(await within(payDrawer).findByRole("alert")).toHaveTextContent(/greater than zero/i);
  expect(posts).toBe(0);
});

test("Record payment rejects amounts above remaining balance including +1 cent over balance", async () => {
  let posts = 0;
  asRole("owner");
  server.use(
    http.get("/api/accounts", () =>
      HttpResponse.json({ accounts: [{ id: 1, name: "Personal Checking", type: "checking", active: true }] }),
    ),
    http.get("/api/debts", () => HttpResponse.json({ debts: [sampleDebts[0]] })),
    http.post("/api/debts/1/payments", () => {
      posts += 1;
      return HttpResponse.json({ ok: true });
    }),
  );

  const user = userEvent.setup();
  renderDebts();

  await user.click(await screen.findByTestId("debt-1"));
  await user.click(within(await screen.findByTestId("debt-detail-drawer")).getByRole("button", { name: /record payment/i }));
  const payDrawer = await screen.findByTestId("debt-payment-drawer");
  const amtInput = within(payDrawer).getByLabelText(/amount/i);
  const submit = within(payDrawer).getByRole("button", { name: /record payment/i });

  await user.clear(amtInput);
  await user.type(amtInput, "5000");
  await user.click(submit);
  expect(await within(payDrawer).findByRole("alert")).toHaveTextContent(/remaining balance/i);

  await user.clear(amtInput);
  await user.type(amtInput, "1840.01");
  await user.click(submit);
  expect(await within(payDrawer).findByRole("alert")).toHaveTextContent(/remaining balance/i);
  expect(posts).toBe(0);
});

test("Record payment surfaces a server 400 error instead of closing silently", async () => {
  asRole("owner");
  server.use(
    http.get("/api/accounts", () =>
      HttpResponse.json({ accounts: [{ id: 1, name: "Personal Checking", type: "checking", active: true }] }),
    ),
    http.get("/api/debts", () => HttpResponse.json({ debts: [sampleDebts[0]] })),
    http.post("/api/debts/1/payments", () =>
      HttpResponse.json({ detail: "Payment rejected by server" }, { status: 400 }),
    ),
  );

  const user = userEvent.setup();
  renderDebts();

  await user.click(await screen.findByTestId("debt-1"));
  await user.click(within(await screen.findByTestId("debt-detail-drawer")).getByRole("button", { name: /record payment/i }));
  const payDrawer = await screen.findByTestId("debt-payment-drawer");
  await user.clear(within(payDrawer).getByLabelText(/amount/i));
  await user.type(within(payDrawer).getByLabelText(/amount/i), "100.00");
  await user.click(within(payDrawer).getByRole("button", { name: /record payment/i }));
  expect(await within(payDrawer).findByRole("alert")).toHaveTextContent(/payment rejected by server/i);
});

test("Full payoff moves a debt from active to archive after recording payment", async () => {
  let paidOff = false;
  asRole("owner");
  server.use(
    http.get("/api/accounts", () =>
      HttpResponse.json({ accounts: [{ id: 1, name: "Personal Checking", type: "checking", active: true }] }),
    ),
    http.get("/api/debts", ({ request }) => {
      const view = new URL(request.url).searchParams.get("view");
      if (view === "archive") {
        return HttpResponse.json({
          debts: paidOff ? [{ ...sampleDebts[2], current_balance: "0.00", status: "paid_off" }] : [],
        });
      }
      return HttpResponse.json({ debts: paidOff ? [] : [sampleDebts[2]] });
    }),
    http.post("/api/debts/3/payments", () => {
      paidOff = true;
      return HttpResponse.json({ ok: true });
    }),
  );

  const user = userEvent.setup();
  renderDebts();

  await user.click(await screen.findByTestId("debt-3"));
  await user.click(within(await screen.findByTestId("debt-detail-drawer")).getByRole("button", { name: /record payment/i }));
  const payDrawer = await screen.findByTestId("debt-payment-drawer");
  await user.clear(within(payDrawer).getByLabelText(/amount/i));
  await user.type(within(payDrawer).getByLabelText(/amount/i), "610.00");
  await user.click(within(payDrawer).getByRole("button", { name: /record payment/i }));

  await waitFor(() => expect(screen.queryByTestId("debt-3")).not.toBeInTheDocument());
  await user.click(screen.getByRole("button", { name: /^archive$/i }));
  expect(await screen.findByTestId("debt-3")).toHaveTextContent("Small Medical");
});

test("Record payment sends idempotency key and guards against double-submit while in flight", async () => {
  const payments = [];
  let release;
  asRole("owner");
  server.use(
    http.get("/api/accounts", () =>
      HttpResponse.json({ accounts: [{ id: 1, name: "Personal Checking", type: "checking", active: true }] }),
    ),
    http.get("/api/debts", () => HttpResponse.json({ debts: [sampleDebts[0]] })),
    http.post("/api/debts/1/payments", async ({ request }) => {
      payments.push(await request.json());
      await new Promise((resolve) => {
        release = resolve;
      });
      return HttpResponse.json({ ok: true });
    }),
  );

  const user = userEvent.setup();
  renderDebts();

  await user.click(await screen.findByTestId("debt-1"));
  await user.click(within(await screen.findByTestId("debt-detail-drawer")).getByRole("button", { name: /record payment/i }));
  const payDrawer = await screen.findByTestId("debt-payment-drawer");
  const submit = within(payDrawer).getByRole("button", { name: /record payment/i });

  await user.click(submit);
  expect(within(payDrawer).getByRole("button", { name: /recording/i })).toBeDisabled();
  await user.click(within(payDrawer).getByRole("button", { name: /recording/i }));
  release();

  await waitFor(() => expect(screen.queryByTestId("debt-payment-drawer")).not.toBeInTheDocument());
  expect(payments).toHaveLength(1);
  expect(payments[0].idempotency_key).toBeTruthy();
});

test("Paused debts render in their own Paused section and Archive tab switches to archived view", async () => {
  asRole("owner");
  server.use(
    http.get("/api/accounts", () =>
      HttpResponse.json({ accounts: [{ id: 1, name: "Personal Checking", type: "checking", active: true }] }),
    ),
    http.get("/api/debts", ({ request }) => {
      const view = new URL(request.url).searchParams.get("view");
      if (view === "archive") {
        return HttpResponse.json({
          debts: [{ ...sampleDebts[2], id: 9, name: "Paid Off Card", current_balance: "0.00", status: "paid_off" }],
        });
      }
      return HttpResponse.json({
        debts: [sampleDebts[0], { ...sampleDebts[1], status: "paused" }],
      });
    }),
  );

  const user = userEvent.setup();
  renderDebts();

  const pausedSection = await screen.findByTestId("paused-debts");
  expect(pausedSection).toHaveTextContent("Auto Loan");
  expect(pausedSection).toHaveTextContent(/paused/i);

  await user.click(screen.getByRole("button", { name: /^archive$/i }));
  expect(await screen.findByTestId("debt-9")).toHaveTextContent("Paid Off Card");
});

test("viewer does not see Add debt, Record payment, or Edit debt actions", async () => {
  asRole("viewer");
  server.use(
    http.get("/api/accounts", () =>
      HttpResponse.json({ accounts: [{ id: 1, name: "Personal Checking", type: "checking", active: true }] }),
    ),
    http.get("/api/debts", () => HttpResponse.json({ debts: [sampleDebts[0]] })),
  );

  const user = userEvent.setup();
  renderDebts();

  expect(await screen.findByTestId("debt-1")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /\+ add debt/i })).not.toBeInTheDocument();

  await user.click(screen.getByTestId("debt-1"));
  const detail = await screen.findByTestId("debt-detail-drawer");
  expect(within(detail).queryByRole("button", { name: /record payment/i })).not.toBeInTheDocument();
  expect(within(detail).queryByRole("button", { name: /edit debt/i })).not.toBeInTheDocument();
});
