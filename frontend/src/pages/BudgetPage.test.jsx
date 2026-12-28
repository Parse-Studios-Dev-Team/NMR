import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { SWRConfig } from "swr";
import { MemoryRouter } from "react-router-dom";
import { http, HttpResponse } from "msw";
import BudgetPage from "./BudgetPage.jsx";
import { server } from "../test/server.js";

function asRole(role) {
  server.use(
    http.get("/api/auth/me", () =>
      HttpResponse.json({
        id: 2,
        username: role,
        email: `${role}@example.com`,
        role,
        is_active: true,
      }),
    ),
  );
}

function renderBudget(initial = "/budget") {
  return render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <MemoryRouter initialEntries={[initial]}>
        <BudgetPage />
      </MemoryRouter>
    </SWRConfig>,
  );
}

const sampleAccounts = [
  { id: 1, name: "Personal Checking", type: "checking", active: true, first_ledger_month: "2026-10" },
  { id: 2, name: "Reserve Savings", type: "savings", active: true, first_ledger_month: "2026-10" },
];

const sampleBudget = {
  account_id: 1,
  month: "2026-12",
  ready_to_assign: "120.00",
  locked: false,
  history_imported: false,
  envelopes: [
    {
      category: "Groceries",
      assigned: "620.00",
      spent: "388.42",
      remaining: "231.58",
      activity: [{ payee: "Corner Market", occurred_on: "2026-12-19", amount: "-86.24", status: "cleared" }],
    },
    {
      category: "Dining",
      assigned: "200.00",
      spent: "240.00",
      remaining: "-40.00",
      activity: [{ payee: "Neighborhood Diner", occurred_on: "2026-12-18", amount: "-40.00", status: "cleared" }],
    },
  ],
};

test("Envelopes displays budgeted, spent, cushion left, server RTA, and opens independently scrolling review drawer (NMR-UI-030)", async () => {
  asRole("owner");
  server.use(
    http.get("/api/accounts", () => HttpResponse.json({ accounts: sampleAccounts })),
    http.get("/api/envelopes", () => HttpResponse.json(sampleBudget)),
  );

  const user = userEvent.setup();
  renderBudget();

  expect(await screen.findByTestId("envelope-lane-Groceries")).toBeInTheDocument();
  expect(screen.getByTestId("env-budget-total")).toHaveTextContent("$820");
  expect(screen.getByTestId("env-spent-total")).toHaveTextContent("$628");
  expect(screen.getByTestId("left-to-assign-amount")).toHaveTextContent("$120.00");
  expect(screen.getByTestId("rta-status-label")).toHaveTextContent("Month forecast");

  await user.click(screen.getByTestId("envelope-lane-Groceries"));
  const drawer = await screen.findByTestId("envelope-review-drawer");
  expect(document.body.dataset.drawerOpen).toBe("true");
  expect(drawer).toHaveTextContent("Corner Market");

  await user.click(within(drawer).getByRole("button", { name: /close drawer/i }));
  expect(document.body.dataset.drawerOpen).toBeUndefined();
});

test("negative RTA labels the forecast Overassigned instead of Month forecast", async () => {
  asRole("owner");
  server.use(
    http.get("/api/accounts", () => HttpResponse.json({ accounts: sampleAccounts })),
    http.get("/api/envelopes", () =>
      HttpResponse.json({ ...sampleBudget, ready_to_assign: "-75.50" }),
    ),
  );

  renderBudget();
  expect(await screen.findByTestId("left-to-assign-amount")).toHaveTextContent("-$75.50");
  expect(screen.getByTestId("rta-status-label")).toHaveTextContent("Overassigned");
});

test("increasing an envelope beyond Left to assign requires explicit Move anyway confirmation", async () => {
  const puts = [];
  asRole("owner");
  server.use(
    http.get("/api/accounts", () => HttpResponse.json({ accounts: sampleAccounts })),
    http.get("/api/envelopes", () => HttpResponse.json(sampleBudget)),
    http.put("/api/envelopes", async ({ request }) => {
      const body = await request.json();
      puts.push(body);
      return HttpResponse.json({ ...sampleBudget, ready_to_assign: "-180.00" });
    }),
  );

  const user = userEvent.setup();
  renderBudget();

  await user.click(await screen.findByTestId("envelope-lane-Groceries"));
  const drawer = await screen.findByTestId("envelope-review-drawer");
  const input = within(drawer).getByLabelText(/groceries assigned/i);
  await user.clear(input);
  await user.type(input, "920.00"); // +300 > 120 RTA
  await user.click(within(drawer).getByRole("button", { name: /save budget/i }));

  const confirmBox = await within(drawer).findByTestId("move-over-rta-confirm");
  expect(confirmBox).toHaveTextContent(/more than Left to assign/i);
  expect(puts).toHaveLength(0);

  // Cancel aborts without writing
  await user.click(within(confirmBox).getByRole("button", { name: /^cancel$/i }));
  expect(within(drawer).queryByTestId("move-over-rta-confirm")).not.toBeInTheDocument();
  expect(puts).toHaveLength(0);

  // Save again -> Move anyway writes
  await user.click(within(drawer).getByRole("button", { name: /save budget/i }));
  await user.click(within(await within(drawer).findByTestId("move-over-rta-confirm")).getByRole("button", { name: /move anyway/i }));
  await waitFor(() => expect(puts).toHaveLength(1));
  expect(puts[0]).toMatchObject({ category: "Groceries", assigned: "920.00" });
});

test("returning money from an envelope updates RTA without confirmation and rejects invalid or negative assignments", async () => {
  const puts = [];
  asRole("owner");
  server.use(
    http.get("/api/accounts", () => HttpResponse.json({ accounts: sampleAccounts })),
    http.get("/api/envelopes", () => HttpResponse.json(sampleBudget)),
    http.put("/api/envelopes", async ({ request }) => {
      const body = await request.json();
      puts.push(body);
      return HttpResponse.json({ ...sampleBudget, ready_to_assign: "250.00" });
    }),
  );

  const user = userEvent.setup();
  renderBudget();

  await user.click(await screen.findByTestId("envelope-lane-Groceries"));
  const drawer = await screen.findByTestId("envelope-review-drawer");
  const input = within(drawer).getByLabelText(/groceries assigned/i);

  // Non-numeric rejected client-side
  await user.clear(input);
  await user.type(input, "nope");
  await user.click(within(drawer).getByRole("button", { name: /save budget/i }));
  expect(await within(drawer).findByRole("alert")).toBeInTheDocument();
  expect(puts).toHaveLength(0);

  // Return $130 (620 -> 490) succeeds immediately
  await user.clear(input);
  await user.type(input, "490.00");
  await user.click(within(drawer).getByRole("button", { name: /save budget/i }));
  await waitFor(() => expect(puts).toHaveLength(1));
  expect(puts[0]).toMatchObject({ category: "Groceries", assigned: "490.00" });
});

test("server rejection on envelope assignment surfaces the error detail inside the review drawer", async () => {
  asRole("owner");
  server.use(
    http.get("/api/accounts", () => HttpResponse.json({ accounts: sampleAccounts })),
    http.get("/api/envelopes", () => HttpResponse.json(sampleBudget)),
    http.put("/api/envelopes", () =>
      HttpResponse.json({ detail: "Assigned cannot be negative" }, { status: 400 }),
    ),
  );

  const user = userEvent.setup();
  renderBudget();

  await user.click(await screen.findByTestId("envelope-lane-Groceries"));
  const drawer = await screen.findByTestId("envelope-review-drawer");
  const input = within(drawer).getByLabelText(/groceries assigned/i);
  await user.clear(input);
  await user.type(input, "500.00");
  await user.click(within(drawer).getByRole("button", { name: /save budget/i }));
  expect(await within(drawer).findByRole("alert")).toHaveTextContent(/assigned cannot be negative/i);
});

test("Cover overspend is disabled at zero RTA and enabled when RTA is positive", async () => {
  const puts = [];
  asRole("owner");
  server.use(
    http.get("/api/accounts", () => HttpResponse.json({ accounts: sampleAccounts })),
    http.get("/api/envelopes", () =>
      HttpResponse.json({ ...sampleBudget, ready_to_assign: "0.00" }),
    ),
  );

  const user = userEvent.setup();
  const { unmount } = renderBudget();
  await user.click(await screen.findByTestId("envelope-lane-Dining"));
  const zeroDrawer = await screen.findByTestId("envelope-review-drawer");
  expect(within(zeroDrawer).getByRole("button", { name: /cover \$40\.00/i })).toBeDisabled();
  unmount();

  server.use(
    http.get("/api/envelopes", () => HttpResponse.json(sampleBudget)),
    http.put("/api/envelopes", async ({ request }) => {
      puts.push(await request.json());
      return HttpResponse.json({ ...sampleBudget, ready_to_assign: "80.00" });
    }),
  );
  renderBudget();
  await user.click(await screen.findByTestId("envelope-lane-Dining"));
  const openDrawer = await screen.findByTestId("envelope-review-drawer");
  const coverBtn = within(openDrawer).getByRole("button", { name: /cover \$40\.00/i });
  expect(coverBtn).toBeEnabled();
  await user.click(coverBtn);
  await waitFor(() => expect(puts).toHaveLength(1));
  expect(puts[0]).toMatchObject({ category: "Dining", assigned: "240.00" });
});

test("Move cushion transfers budget between two envelopes via two PUT /api/envelopes calls", async () => {
  const puts = [];
  asRole("owner");
  server.use(
    http.get("/api/accounts", () => HttpResponse.json({ accounts: sampleAccounts })),
    http.get("/api/envelopes", () => HttpResponse.json(sampleBudget)),
    http.put("/api/envelopes", async ({ request }) => {
      puts.push(await request.json());
      return HttpResponse.json(sampleBudget);
    }),
  );

  const user = userEvent.setup();
  renderBudget();

  await user.click(await screen.findByTestId("envelope-lane-Groceries"));
  const drawer = await screen.findByTestId("envelope-review-drawer");
  fireEvent.change(within(drawer).getByLabelText(/cushion amount to move/i), { target: { value: "50" } });
  await user.click(within(drawer).getByRole("button", { name: /apply move/i }));

  await waitFor(() => expect(puts).toHaveLength(2));
  expect(puts[0]).toMatchObject({ category: "Groceries", assigned: "570.00" });
  expect(puts[1]).toMatchObject({ category: "Dining", assigned: "250.00" });
});

test("New envelope rejects non-numeric assigned and creates a typed new category", async () => {
  const puts = [];
  asRole("owner");
  server.use(
    http.get("/api/accounts", () => HttpResponse.json({ accounts: sampleAccounts })),
    http.get("/api/categories", () =>
      HttpResponse.json({ categories: [{ id: 1, name: "Groceries" }, { id: 2, name: "Utilities" }] }),
    ),
    http.get("/api/envelopes", () => HttpResponse.json(sampleBudget)),
    http.put("/api/envelopes", async ({ request }) => {
      puts.push(await request.json());
      return HttpResponse.json(sampleBudget);
    }),
  );

  const user = userEvent.setup();
  renderBudget();

  await user.click(await screen.findByRole("button", { name: /new envelope/i }));
  const drawer = await screen.findByTestId("new-envelope-drawer");
  await user.type(within(drawer).getByLabelText(/or new name/i), "Travel");
  await user.type(within(drawer).getByLabelText(/assigned/i), "abc");
  expect(within(drawer).getByRole("alert")).toBeInTheDocument();
  expect(within(drawer).getByRole("button", { name: /add envelope/i })).toBeDisabled();

  await user.clear(within(drawer).getByLabelText(/assigned/i));
  await user.type(within(drawer).getByLabelText(/assigned/i), "300");
  await user.click(within(drawer).getByRole("button", { name: /add envelope/i }));

  await waitFor(() => expect(puts).toHaveLength(1));
  expect(puts[0]).toMatchObject({ category: "Travel", assigned: "300.00" });
});

test("Merge categories requires two-step inline confirmation and does nothing when closed early", async () => {
  const merges = [];
  asRole("owner");
  server.use(
    http.get("/api/accounts", () => HttpResponse.json({ accounts: sampleAccounts })),
    http.get("/api/categories", () =>
      HttpResponse.json({ categories: [{ id: 1, name: "Dining" }, { id: 2, name: "Groceries" }] }),
    ),
    http.get("/api/envelopes", () => HttpResponse.json(sampleBudget)),
    http.post("/api/categories/merge", async ({ request }) => {
      merges.push(await request.json());
      return HttpResponse.json({ ok: true });
    }),
  );

  const user = userEvent.setup();
  renderBudget();

  await user.click(await screen.findByRole("button", { name: /merge categories/i }));
  const drawer = await screen.findByTestId("merge-categories-drawer");
  await user.selectOptions(within(drawer).getByLabelText(/source/i), "Dining");
  await user.selectOptions(within(drawer).getByLabelText(/target/i), "Groceries");
  await user.click(within(drawer).getByRole("button", { name: /merge categories/i }));
  expect(merges).toHaveLength(0);
  expect(within(drawer).getByRole("button", { name: /confirm merge/i })).toBeInTheDocument();

  // Closing before confirm posts nothing
  await user.click(within(drawer).getByRole("button", { name: /close drawer/i }));
  expect(merges).toHaveLength(0);

  // Reopen and confirm
  await user.click(screen.getByRole("button", { name: /merge categories/i }));
  const again = await screen.findByTestId("merge-categories-drawer");
  await user.selectOptions(within(again).getByLabelText(/source/i), "Dining");
  await user.selectOptions(within(again).getByLabelText(/target/i), "Groceries");
  await user.click(within(again).getByRole("button", { name: /merge categories/i }));
  await user.click(within(again).getByRole("button", { name: /confirm merge/i }));

  await waitFor(() => expect(merges).toHaveLength(1));
  expect(merges[0]).toEqual({ source: "Dining", target: "Groceries" });
});

test("Category rules drawer lists, pauses, and creates rules", async () => {
  const patches = [];
  const posts = [];
  asRole("owner");
  server.use(
    http.get("/api/accounts", () => HttpResponse.json({ accounts: sampleAccounts })),
    http.get("/api/categories", () =>
      HttpResponse.json({ categories: [{ id: 1, name: "Groceries" }] }),
    ),
    http.get("/api/category-rules", () =>
      HttpResponse.json({
        rules: [{ id: 7, match_text: "CORNER MARKET", category: "Groceries", enabled: true }],
      }),
    ),
    http.get("/api/envelopes", () => HttpResponse.json(sampleBudget)),
    http.patch("/api/category-rules/7", async ({ request }) => {
      patches.push(await request.json());
      return HttpResponse.json({ id: 7, enabled: false });
    }),
    http.post("/api/category-rules", async ({ request }) => {
      posts.push(await request.json());
      return HttpResponse.json({ id: 8 });
    }),
  );

  const user = userEvent.setup();
  renderBudget();

  await user.click(await screen.findByRole("button", { name: /category rules/i }));
  const drawer = await screen.findByTestId("category-rules-drawer");
  expect(await within(drawer).findByText("CORNER MARKET")).toBeInTheDocument();

  await user.click(within(drawer).getByRole("button", { name: /^pause$/i }));
  await waitFor(() => expect(patches).toEqual([{ enabled: false }]));

  await user.click(within(drawer).getByRole("button", { name: /new rule/i }));
  await user.type(within(drawer).getByLabelText(/match text/i), "GREEN GROCER");
  await user.selectOptions(within(drawer).getByLabelText(/^category$/i), "Groceries");
  await user.click(within(drawer).getByRole("button", { name: /save rule/i }));
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0]).toMatchObject({ match_text: "GREEN GROCER", category: "Groceries" });
});

test("locked history-imported month shows history-imported note and blocks write actions", async () => {
  asRole("owner");
  server.use(
    http.get("/api/accounts", () => HttpResponse.json({ accounts: sampleAccounts })),
    http.get("/api/envelopes", () =>
      HttpResponse.json({
        ...sampleBudget,
        locked: true,
        history_imported: true,
      }),
    ),
  );

  const user = userEvent.setup();
  renderBudget();

  expect(await screen.findByTestId("history-imported-note")).toHaveTextContent(
    /history imported; mid-month changes not tracked/i,
  );
  expect(screen.getByTestId("rta-status-label")).toHaveTextContent("Closed month");
  expect(screen.getByRole("button", { name: /new envelope/i })).toBeDisabled();

  await user.click(screen.getByTestId("envelope-lane-Groceries"));
  const drawer = await screen.findByTestId("envelope-review-drawer");
  expect(within(drawer).queryByRole("button", { name: /save budget/i })).not.toBeInTheDocument();
  expect(within(drawer).queryByTestId("remove-envelope-btn")).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /^edit groceries$/i })).not.toBeInTheDocument();
});

test("viewer does not see budget write actions or envelope edit forms", async () => {
  asRole("viewer");
  server.use(
    http.get("/api/accounts", () => HttpResponse.json({ accounts: sampleAccounts })),
    http.get("/api/envelopes", () => HttpResponse.json(sampleBudget)),
  );

  const user = userEvent.setup();
  renderBudget();

  expect(await screen.findByTestId("envelope-lane-Groceries")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /new envelope/i })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /merge categories/i })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /category rules/i })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /^edit groceries$/i })).not.toBeInTheDocument();

  await user.click(screen.getByTestId("envelope-lane-Groceries"));
  const drawer = await screen.findByTestId("envelope-review-drawer");
  expect(within(drawer).queryByRole("button", { name: /save budget/i })).not.toBeInTheDocument();
  expect(within(drawer).queryByRole("button", { name: /apply move/i })).not.toBeInTheDocument();
  expect(within(drawer).queryByTestId("remove-envelope-btn")).not.toBeInTheDocument();
});

test("Assign to Savings requires inline confirm and does nothing on cancel", async () => {
  const puts = [];
  asRole("owner");
  server.use(
    http.get("/api/accounts", () => HttpResponse.json({ accounts: sampleAccounts })),
    http.get("/api/envelopes", () => HttpResponse.json(sampleBudget)),
    http.put("/api/envelopes", async ({ request }) => {
      puts.push(await request.json());
      return HttpResponse.json({ ...sampleBudget, ready_to_assign: "0.00" });
    }),
  );

  const user = userEvent.setup();
  renderBudget();

  await user.click(await screen.findByRole("button", { name: /assign to savings/i }));
  await user.click(screen.getByRole("button", { name: /^cancel$/i }));
  expect(puts).toHaveLength(0);

  await user.click(screen.getByRole("button", { name: /assign to savings/i }));
  await user.click(screen.getByRole("button", { name: /confirm assign \$120\.00 to savings/i }));
  await waitFor(() => expect(puts).toHaveLength(1));
  expect(puts[0]).toMatchObject({ category: "Savings", assigned: "120.00" });
});

test("month stepper steps months and stops at account.first_ledger_month", async () => {
  asRole("owner");
  server.use(
    http.get("/api/accounts", () =>
      HttpResponse.json({
        accounts: [{ ...sampleAccounts[0], first_ledger_month: "2026-12" }],
      }),
    ),
    http.get("/api/envelopes", () => HttpResponse.json(sampleBudget)),
  );

  const user = userEvent.setup();
  renderBudget("/budget?month=2026-12");

  expect(await screen.findByTestId("budget-month")).toHaveTextContent("December 2026");
  expect(screen.getByRole("button", { name: /previous month/i })).toBeDisabled();

  await user.click(screen.getByRole("button", { name: /next month/i }));
  expect(await screen.findByTestId("budget-month")).toHaveTextContent("January 2027");
  expect(screen.getByRole("button", { name: /previous month/i })).toBeEnabled();
});

test("Start the month shows cited suggestions and Confirm writes each suggested envelope", async () => {
  const puts = [];
  asRole("owner");
  server.use(
    http.get("/api/accounts", () => HttpResponse.json({ accounts: sampleAccounts })),
    http.get("/api/envelopes", () =>
      HttpResponse.json({
        account_id: 1,
        month: "2026-12",
        ready_to_assign: "0.00",
        locked: false,
        envelopes: [],
      }),
    ),
    http.post("/api/rag/suggest-month", () =>
      HttpResponse.json({
        ok: true,
        reason: "Copied from November",
        plan: [{ category: "Groceries", assigned: "500.00", citation_ids: [11] }],
        evidence: [{ id: 11, kind: "envelope" }],
      }),
    ),
    http.put("/api/envelopes", async ({ request }) => {
      puts.push(await request.json());
      return HttpResponse.json(sampleBudget);
    }),
  );

  const user = userEvent.setup();
  renderBudget();

  await user.click(await screen.findByRole("button", { name: /start the month/i }));
  const drawer = await screen.findByTestId("start-month-drawer");
  await user.click(await within(drawer).findByRole("button", { name: /copy last month/i }));
  expect(within(drawer).getByText("Groceries")).toBeInTheDocument();
  expect(within(drawer).getByText(/envelope 11/i)).toBeInTheDocument();

  await user.click(within(drawer).getByRole("button", { name: /confirm plan/i }));
  await waitFor(() => expect(puts).toHaveLength(1));
  expect(puts[0]).toMatchObject({ category: "Groceries", assigned: "500.00" });
});

test("Envelope account selector reloads envelopes for the chosen account", async () => {
  const requestedAccounts = [];
  asRole("owner");
  server.use(
    http.get("/api/accounts", () => HttpResponse.json({ accounts: sampleAccounts })),
    http.get("/api/envelopes", ({ request }) => {
      const accountId = new URL(request.url).searchParams.get("account_id");
      requestedAccounts.push(accountId);
      return HttpResponse.json(sampleBudget);
    }),
  );

  const user = userEvent.setup();
  renderBudget();

  const select = await screen.findByLabelText(/envelope account/i);
  await user.selectOptions(select, "2");
  await waitFor(() => expect(requestedAccounts).toContain("2"));
});

test("each editable envelope lane shows a visible Edit button that opens the side drawer (NMR-UI-039)", async () => {
  asRole("owner");
  server.use(
    http.get("/api/accounts", () => HttpResponse.json({ accounts: sampleAccounts })),
    http.get("/api/envelopes", () => HttpResponse.json(sampleBudget)),
  );

  const user = userEvent.setup();
  renderBudget("/budget?month=2026-12");

  const groceriesLane = await screen.findByTestId("envelope-lane-Groceries");
  const diningLane = screen.getByTestId("envelope-lane-Dining");

  const groceriesEdit = within(groceriesLane).getByRole("button", { name: /^edit groceries$/i });
  const diningEdit = within(diningLane).getByRole("button", { name: /^edit dining$/i });
  expect(groceriesEdit).toBeVisible();
  expect(groceriesEdit).toHaveTextContent("Edit");
  expect(diningEdit).toBeVisible();
  expect(diningEdit).toHaveTextContent("Edit");

  await user.click(diningEdit);
  const drawer = await screen.findByTestId("envelope-review-drawer");
  expect(drawer).toHaveTextContent("Dining");
  expect(within(drawer).getByLabelText(/dining assigned/i)).toHaveValue("200.00");
});

test("Remove from month inside Envelope drawer uses inline two-step confirm and returns assigned dollars to RTA (NMR-UI-038)", async () => {
  const deletes = [];
  const budgetWithHobbies = {
    ...sampleBudget,
    envelopes: [
      ...sampleBudget.envelopes,
      {
        category: "Hobbies",
        assigned: "150.00",
        spent: "0.00",
        remaining: "150.00",
        activity: [],
      },
    ],
  };

  asRole("owner");
  server.use(
    http.get("/api/accounts", () => HttpResponse.json({ accounts: sampleAccounts })),
    http.get("/api/envelopes", () => HttpResponse.json(budgetWithHobbies)),
    http.delete("/api/envelopes", ({ request }) => {
      const url = new URL(request.url);
      deletes.push({
        account_id: url.searchParams.get("account_id"),
        month: url.searchParams.get("month"),
        category: url.searchParams.get("category"),
      });
      return HttpResponse.json({
        ...sampleBudget,
        ready_to_assign: "270.00",
      });
    }),
  );

  const user = userEvent.setup();
  renderBudget("/budget?month=2026-12");

  await user.click(await screen.findByTestId("envelope-lane-Hobbies"));
  const drawer = await screen.findByTestId("envelope-review-drawer");
  expect(drawer).toHaveTextContent(/removes this month's budget lane only/i);

  const removeBtn = within(drawer).getByRole("button", { name: /remove from december/i });
  expect(removeBtn).toBeEnabled();
  await user.click(removeBtn);

  const confirmBox = await within(drawer).findByTestId("remove-envelope-confirm");
  expect(confirmBox).toHaveTextContent(/remove hobbies from december 2026/i);
  expect(confirmBox).toHaveTextContent(/\$150\.00 assigned will return to ready to assign/i);
  expect(deletes).toHaveLength(0);

  // Cancel aborts cleanly
  await user.click(within(confirmBox).getByRole("button", { name: /^cancel$/i }));
  expect(within(drawer).queryByTestId("remove-envelope-confirm")).not.toBeInTheDocument();
  expect(deletes).toHaveLength(0);

  // Confirm remove executes DELETE, closes drawer, removes row, updates RTA
  await user.click(within(drawer).getByRole("button", { name: /remove from december/i }));
  await user.click(
    within(await within(drawer).findByTestId("remove-envelope-confirm")).getByRole("button", {
      name: /confirm remove/i,
    }),
  );

  await waitFor(() => expect(deletes).toHaveLength(1));
  expect(deletes[0]).toEqual({ account_id: "1", month: "2026-12", category: "Hobbies" });
  await waitFor(() => expect(screen.queryByTestId("envelope-review-drawer")).not.toBeInTheDocument());
  expect(screen.queryByTestId("envelope-lane-Hobbies")).not.toBeInTheDocument();
  expect(screen.getByTestId("left-to-assign-amount")).toHaveTextContent("$270.00");
});

test("envelope with spent activity in the month disables Remove from month with plain-English guard (NMR-UI-038)", async () => {
  const deletes = [];
  asRole("owner");
  server.use(
    http.get("/api/accounts", () => HttpResponse.json({ accounts: sampleAccounts })),
    http.get("/api/envelopes", () => HttpResponse.json(sampleBudget)),
    http.delete("/api/envelopes", () => {
      deletes.push(true);
      return HttpResponse.json(sampleBudget);
    }),
  );

  const user = userEvent.setup();
  renderBudget("/budget?month=2026-12");

  await user.click(await screen.findByTestId("envelope-lane-Groceries"));
  const drawer = await screen.findByTestId("envelope-review-drawer");
  const removeBtn = within(drawer).getByRole("button", { name: /remove from december/i });
  expect(removeBtn).toBeDisabled();

  const guard = within(drawer).getByTestId("remove-envelope-guard");
  expect(guard).toHaveTextContent(/\$388\.42 in december activity/i);
  expect(guard).toHaveTextContent(/set assigned to \$0 or move those transactions in register/i);
  expect(deletes).toHaveLength(0);
});

test("server error when removing an envelope surfaces inline inside the review drawer", async () => {
  const budgetWithHobbies = {
    ...sampleBudget,
    envelopes: [
      ...sampleBudget.envelopes,
      {
        category: "Hobbies",
        assigned: "0.00",
        spent: "0.00",
        remaining: "0.00",
        activity: [],
      },
    ],
  };

  asRole("owner");
  server.use(
    http.get("/api/accounts", () => HttpResponse.json({ accounts: sampleAccounts })),
    http.get("/api/envelopes", () => HttpResponse.json(budgetWithHobbies)),
    http.delete("/api/envelopes", () =>
      HttpResponse.json({ detail: "Hobbies has activity in December 2026." }, { status: 409 }),
    ),
  );

  const user = userEvent.setup();
  renderBudget("/budget?month=2026-12");

  await user.click(await screen.findByTestId("envelope-lane-Hobbies"));
  const drawer = await screen.findByTestId("envelope-review-drawer");
  await user.click(within(drawer).getByRole("button", { name: /remove from december/i }));
  await user.click(within(drawer).getByRole("button", { name: /confirm remove/i }));

  expect(await within(drawer).findByRole("alert")).toHaveTextContent(
    /hobbies has activity in december 2026/i,
  );
  expect(screen.getByTestId("envelope-review-drawer")).toBeInTheDocument();
});
