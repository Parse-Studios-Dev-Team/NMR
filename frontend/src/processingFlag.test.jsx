import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { SWRConfig } from "swr";
import { MemoryRouter } from "react-router-dom";
import { http, HttpResponse } from "msw";
import CashFlowCard from "./components/CashFlowCard.jsx";
import LedgerPage from "./pages/LedgerPage.jsx";
import { isProcessing, ledgerStatusLabel, matchesLedgerShow } from "./ledgerStatus.js";
import { server } from "./test/server.js";

function renderLedger() {
  return render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <MemoryRouter initialEntries={["/ledger"]}>
        <LedgerPage />
      </MemoryRouter>
    </SWRConfig>,
  );
}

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

const manualFlagged = {
  status: "planned",
  source: "manual",
  posted_on: null,
  import_key: null,
  processing: true,
  occurred_on: "2026-08-10",
};

test("a flagged manual row is Processing and an unflagged one stays Planned", () => {
  expect(ledgerStatusLabel(manualFlagged, "2026-09-02")).toBe("Processing");
  expect(isProcessing(manualFlagged, "2026-09-02")).toBe(true);
  expect(matchesLedgerShow(manualFlagged, "processing", "2026-09-02")).toBe(true);
  const unflagged = { ...manualFlagged, processing: false };
  expect(ledgerStatusLabel(unflagged, "2026-09-02")).toBe("Planned");
  expect(isProcessing(unflagged, "2026-09-02")).toBe(false);
  expect(matchesLedgerShow(unflagged, "processing", "2026-09-02")).toBe(false);
});

test("clearing or posting a row drops Processing even if the flag is still on the payload", () => {
  const cleared = { ...manualFlagged, status: "cleared", posted_on: "2026-09-03" };
  expect(ledgerStatusLabel(cleared, "2026-09-02")).toBe("Cleared");
  expect(isProcessing(cleared, "2026-09-02")).toBe(false);
  const posted = { ...manualFlagged, posted_on: "2026-09-03" };
  expect(isProcessing(posted, "2026-09-02")).toBe(false);
  expect(ledgerStatusLabel(posted, "2026-09-02")).not.toBe("Processing");
});

test("an import row stays Processing when the flag is off", () => {
  const imported = {
    status: "planned",
    source: "import",
    posted_on: null,
    import_key: "demo-checking-sync",
    processing: false,
    occurred_on: "2026-09-02",
  };
  expect(ledgerStatusLabel(imported, "2026-09-02")).toBe("Processing");
  expect(isProcessing(imported, "2026-09-02")).toBe(true);
  const v1 = { ...imported, import_key: "v1-migrate" };
  expect(isProcessing(v1, "2026-09-02")).toBe(false);
});

test("ledger create drawer sends the processing flag", async () => {
  const posts = [];
  server.use(
    ownerMe(),
    http.get("/api/accounts", () =>
      HttpResponse.json({
        accounts: [{ id: 1, name: "Demo Checking", type: "checking", active: true }],
      }),
    ),
    http.get("/api/ledger", () => HttpResponse.json({ entries: [], limit: 50, capped: false })),
    http.post("/api/ledger", async ({ request }) => {
      const body = await request.json();
      posts.push(body);
      return HttpResponse.json({ entry: { id: 1, ...body, splits: [] }, snapshot: { available: "1000.00" } });
    }),
  );

  const user = userEvent.setup();
  renderLedger();
  await user.click(await screen.findByRole("button", { name: /add transaction/i }));
  const dialog = await screen.findByTestId("tx-edit-drawer");
  await user.type(within(dialog).getByLabelText(/payee/i), "Demo Cafe");
  await user.type(within(dialog).getByLabelText(/amount/i), "18.00");
  await user.selectOptions(within(dialog).getByLabelText(/status/i), "planned");
  await user.click(within(dialog).getByRole("checkbox", { name: /processing/i }));
  await user.click(within(dialog).getByRole("button", { name: /save transaction/i }));

  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0]).toMatchObject({
    payee: "Demo Cafe",
    amount: "-18.00",
    status: "planned",
    processing: true,
  });
});

test("ledger update drawer sends processing flag and clearing drops it", async () => {
  const patches = [];
  const entry = {
    id: 21,
    account_id: 1,
    amount: "-18.00",
    occurred_on: "2026-09-04",
    posted_on: null,
    payee: "Demo Cafe",
    memo: "",
    status: "planned",
    source: "manual",
    import_key: null,
    processing: false,
    splits: [{ category: "Dining", amount: "18.00" }],
    debt_id: null,
    linked: null,
  };
  server.use(
    ownerMe(),
    http.get("/api/accounts", () =>
      HttpResponse.json({
        accounts: [{ id: 1, name: "Demo Checking", type: "checking", active: true }],
      }),
    ),
    http.get("/api/categories", () =>
      HttpResponse.json({ categories: [{ id: 1, name: "Dining" }] }),
    ),
    http.get("/api/ledger", () => HttpResponse.json({ entries: [entry], limit: 50, capped: false })),
    http.patch("/api/ledger/:id", async ({ request }) => {
      const body = await request.json();
      patches.push(body);
      return HttpResponse.json({ entry: { ...entry, ...body } });
    }),
  );

  const user = userEvent.setup();
  renderLedger();
  await user.click(await screen.findByText("Demo Cafe"));
  const inspect = await screen.findByTestId("tx-inspect-drawer");
  await user.click(within(inspect).getByRole("button", { name: /edit details/i }));

  const dialog = await screen.findByTestId("tx-edit-drawer");
  await user.click(within(dialog).getByRole("checkbox", { name: /processing/i }));
  await user.click(within(dialog).getByRole("button", { name: /save transaction/i }));
  await waitFor(() => expect(patches).toHaveLength(1));
  expect(patches[0].processing).toBe(true);

  await user.click(await screen.findByText("Demo Cafe"));
  await user.click(within(await screen.findByTestId("tx-inspect-drawer")).getByRole("button", { name: /edit details/i }));
  const again = await screen.findByTestId("tx-edit-drawer");
  await user.selectOptions(within(again).getByLabelText(/status/i), "cleared");
  await user.click(within(again).getByRole("button", { name: /save transaction/i }));
  await waitFor(() => expect(patches).toHaveLength(2));
  expect(patches[1]).toMatchObject({ status: "cleared", processing: false });
});

test("ledger status filter isolates Processing rows", async () => {
  server.use(
    http.get("/api/accounts", () =>
      HttpResponse.json({
        accounts: [{ id: 1, name: "Demo Checking", type: "checking", active: true }],
      }),
    ),
    http.get("/api/ledger", () =>
      HttpResponse.json({
        entries: [
          {
            id: 1,
            account_id: 1,
            amount: "-18.00",
            occurred_on: "2026-09-01",
            posted_on: null,
            payee: "Demo Cafe",
            status: "planned",
            source: "manual",
            processing: true,
            splits: [],
          },
          {
            id: 2,
            account_id: 1,
            amount: "-40.00",
            occurred_on: "2026-09-01",
            posted_on: null,
            payee: "Demo Electric",
            status: "planned",
            source: "manual",
            processing: false,
            splits: [],
          },
          {
            id: 3,
            account_id: 1,
            amount: "-7.00",
            occurred_on: "2026-09-02",
            posted_on: null,
            payee: "Demo Import Hold",
            status: "planned",
            source: "import",
            import_key: "demo-checking-sync",
            processing: false,
            splits: [],
          },
          {
            id: 4,
            account_id: 1,
            amount: "-18.00",
            occurred_on: "2026-09-03",
            posted_on: "2026-09-04",
            payee: "Demo Posted",
            status: "cleared",
            source: "manual",
            processing: false,
            splits: [],
          },
        ],
        limit: 50,
        capped: false,
      }),
    ),
  );

  const user = userEvent.setup();
  renderLedger();
  expect(await screen.findByText("Demo Cafe")).toBeInTheDocument();

  await user.click(screen.getByRole("button", { name: /^processing$/i }));
  expect(screen.getByText("Demo Cafe")).toBeInTheDocument();
  expect(screen.getByText("Demo Import Hold")).toBeInTheDocument();
  expect(screen.queryByText("Demo Electric")).not.toBeInTheDocument();
  expect(screen.queryByText("Demo Posted")).not.toBeInTheDocument();
});

function cashFlow(processing, overdue) {
  return render(
    <CashFlowCard
      today="2026-09-05"
      direction="forward"
      projection={{
        points: [{ date: "2026-09-05", projected: "1000.00" }],
        processing,
        overdue,
        upcoming: [],
        summary: {
          low_point: { date: "2026-09-05", projected: "1000.00" },
          first_negative: null,
          inflow: "0.00",
          outflow: "0.00",
        },
      }}
    />,
  );
}

test("home lists a flagged manual row under Processing and not Past due", () => {
  cashFlow(
    [{ date: "2026-09-01", payee: "Demo Cafe", amount: "-18.00", projected: "982.00" }],
    [{ date: "2026-09-01", payee: "Demo Electric", amount: "-40.00", projected: "960.00" }],
  );
  const processing = screen.getByTestId("processing");
  const overdue = screen.getByTestId("overdue");
  expect(processing).toHaveTextContent("Processing");
  expect(processing).toHaveTextContent("Demo Cafe");
  expect(processing).not.toHaveTextContent("Demo Electric");
  expect(overdue).toHaveTextContent("Past due");
  expect(overdue).toHaveTextContent("Demo Electric");
  expect(overdue).not.toHaveTextContent("Demo Cafe");
});

test("home keeps an unflagged import row under Processing", () => {
  cashFlow(
    [{ date: "2026-09-02", payee: "Demo Import Hold", amount: "-7.00", projected: "993.00" }],
    [],
  );
  expect(screen.getByTestId("processing")).toHaveTextContent("Demo Import Hold");
  expect(screen.queryByTestId("overdue")).not.toBeInTheDocument();
  expect(screen.queryByText("Past due")).not.toBeInTheDocument();
});
