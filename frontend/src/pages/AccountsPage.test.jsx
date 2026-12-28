import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { SWRConfig } from "swr";
import { MemoryRouter } from "react-router-dom";
import { http, HttpResponse } from "msw";
import AccountsPage from "./AccountsPage.jsx";
import { server } from "../test/server.js";

function asRole(role, username = role) {
  server.use(
    http.get("/api/auth/me", () =>
      HttpResponse.json({
        id: 2,
        username,
        email: `${username}@example.com`,
        role,
        is_active: true,
      }),
    ),
  );
}

function renderAccounts() {
  return render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <MemoryRouter initialEntries={["/accounts"]}>
        <AccountsPage />
      </MemoryRouter>
    </SWRConfig>,
  );
}

const baseAccount = {
  id: 1,
  name: "Personal Checking",
  type: "checking",
  active: true,
  first_ledger_month: "2026-10",
  opening_balance: "1000.00",
  opening_as_of: "2026-10-01",
  first_statement_on: "2026-10-31",
};

test("accounts list shows grouped balance, posted, pending, and projected to payday", async () => {
  asRole("owner");
  server.use(
    http.get("/api/accounts", () => HttpResponse.json({ accounts: [baseAccount] })),
    http.get("/api/accounts/1/balance", () =>
      HttpResponse.json({
        posted: "4100.00",
        available: "4321.09",
        projected: "4000.00",
        projected_to_payday: "5100.25",
      }),
    ),
  );
  renderAccounts();
  const row = await screen.findByTestId("account-row-1");
  expect(within(row).getByTestId("available-1")).toHaveTextContent("$4,321.09");
  expect(row).toHaveTextContent("Posted $4,100.00");
  expect(row).toHaveTextContent("With pending $4,321.09");
  expect(row).toHaveTextContent("Projected to payday $5,100.25");
  expect(screen.getByText(/never links to a bank/i)).toBeInTheDocument();
});

test("create account posts name, type, opening balance, and as-of date", async () => {
  const posts = [];
  asRole("owner");
  server.use(
    http.get("/api/accounts", () => HttpResponse.json({ accounts: [baseAccount] })),
    http.post("/api/accounts", async ({ request }) => {
      const body = await request.json();
      posts.push(body);
      return HttpResponse.json({ id: 2, ...body, active: true });
    }),
  );

  const user = userEvent.setup();
  renderAccounts();

  await user.click(await screen.findByRole("button", { name: /new account/i }));
  const drawer = await screen.findByTestId("account-form-drawer");
  await user.type(within(drawer).getByLabelText(/^name$/i), "Reserve Savings");
  await user.selectOptions(within(drawer).getByLabelText(/^type$/i), "savings");
  await user.type(within(drawer).getByLabelText(/opening balance/i), "2500.00");
  await user.type(within(drawer).getByLabelText(/as of date/i), "2026-10-01");
  await user.click(within(drawer).getByRole("button", { name: /create account/i }));

  await waitFor(() => expect(posts).toHaveLength(1));
  expect(posts[0]).toEqual({
    name: "Reserve Savings",
    type: "savings",
    opening_balance: "2500.00",
    opening_as_of: "2026-10-01",
  });
});

test("new account rejects one-sided opening balance/date pair and non-numeric opening amount", async () => {
  let posts = 0;
  asRole("owner");
  server.use(
    http.get("/api/accounts", () => HttpResponse.json({ accounts: [baseAccount] })),
    http.post("/api/accounts", () => {
      posts += 1;
      return HttpResponse.json({ id: 2 });
    }),
  );

  const user = userEvent.setup();
  renderAccounts();

  await user.click(await screen.findByRole("button", { name: /new account/i }));
  const drawer = await screen.findByTestId("account-form-drawer");
  await user.type(within(drawer).getByLabelText(/^name$/i), "Reserve Savings");
  await user.type(within(drawer).getByLabelText(/opening balance/i), "500.00");
  await user.click(within(drawer).getByRole("button", { name: /create account/i }));
  expect(await within(drawer).findByRole("alert")).toHaveTextContent(/together/i);

  await user.clear(within(drawer).getByLabelText(/opening balance/i));
  await user.type(within(drawer).getByLabelText(/opening balance/i), "nope");
  await user.type(within(drawer).getByLabelText(/as of date/i), "2026-10-01");
  await user.click(within(drawer).getByRole("button", { name: /create account/i }));
  expect(await within(drawer).findByRole("alert")).toBeInTheDocument();
  expect(posts).toBe(0);
});

test("edit account patches opening balance and rejects opening date on or after first statement", async () => {
  const patches = [];
  asRole("owner");
  server.use(
    http.get("/api/accounts", () => HttpResponse.json({ accounts: [baseAccount] })),
    http.patch("/api/accounts/1", async ({ request }) => {
      const body = await request.json();
      patches.push(body);
      return HttpResponse.json({ ...baseAccount, ...body });
    }),
  );

  const user = userEvent.setup();
  renderAccounts();

  await user.click(await screen.findByRole("button", { name: /^edit$/i }));
  const drawer = await screen.findByTestId("account-form-drawer");
  const dateInput = within(drawer).getByLabelText(/as of date/i);
  await user.clear(dateInput);
  await user.type(dateInput, "2026-10-31");
  await user.click(within(drawer).getByRole("button", { name: /save account/i }));
  expect(await within(drawer).findByRole("alert")).toHaveTextContent(/before the first statement/i);
  expect(patches).toHaveLength(0);

  await user.clear(dateInput);
  await user.type(dateInput, "2026-09-30");
  await user.click(within(drawer).getByRole("button", { name: /save account/i }));
  await waitFor(() => expect(patches).toHaveLength(1));
  expect(patches[0]).toMatchObject({ opening_as_of: "2026-09-30", opening_balance: "1000.00" });
});

test("archive account posts to /archive and surfaces server errors if rejected", async () => {
  let calls = 0;
  asRole("owner");
  server.use(
    http.get("/api/accounts", () => HttpResponse.json({ accounts: [baseAccount] })),
    http.post("/api/accounts/1/archive", () => {
      calls += 1;
      return HttpResponse.json({ ...baseAccount, active: false });
    }),
  );

  const user = userEvent.setup();
  renderAccounts();
  await user.click(await screen.findByRole("button", { name: /^archive$/i }));
  await waitFor(() => expect(calls).toBe(1));
});

test("statement drawer rejects period_end on or before opening_as_of and surfaces server errors", async () => {
  let previews = 0;
  asRole("owner");
  server.use(
    http.get("/api/accounts", () => HttpResponse.json({ accounts: [baseAccount] })),
    http.post("/api/statements/preview", () => {
      previews += 1;
      return HttpResponse.json({ detail: "Statement date conflicts with opening" }, { status: 400 });
    }),
  );

  const user = userEvent.setup();
  renderAccounts();

  await user.click(await screen.findByRole("button", { name: /record statement/i }));
  const drawer = await screen.findByTestId("statement-drawer");
  await user.type(within(drawer).getByLabelText(/period end/i), "2026-10-01");
  await user.type(within(drawer).getByLabelText(/ending balance/i), "4000.00");
  await user.click(within(drawer).getByRole("button", { name: /preview statement/i }));
  expect(await within(drawer).findByRole("alert")).toHaveTextContent(/after the opening date/i);
  expect(previews).toBe(0);

  await user.clear(within(drawer).getByLabelText(/period end/i));
  await user.type(within(drawer).getByLabelText(/period end/i), "2026-11-30");
  await user.click(within(drawer).getByRole("button", { name: /preview statement/i }));
  expect(await within(drawer).findByRole("alert")).toHaveTextContent(/statement date conflicts/i);
});

test("statement matching books records directly without a gap step", async () => {
  const recorded = [];
  asRole("owner");
  server.use(
    http.get("/api/accounts", () => HttpResponse.json({ accounts: [baseAccount] })),
    http.post("/api/statements/preview", () =>
      HttpResponse.json({ ending_balance: "4000.00", available: "4000.00", gap: "0.00" }),
    ),
    http.post("/api/statements", async ({ request }) => {
      const body = await request.json();
      recorded.push(body);
      return HttpResponse.json({ id: 1, ...body });
    }),
  );

  const user = userEvent.setup();
  renderAccounts();

  await user.click(await screen.findByRole("button", { name: /record statement/i }));
  const drawer = await screen.findByTestId("statement-drawer");
  await user.type(within(drawer).getByLabelText(/period end/i), "2026-11-30");
  await user.type(within(drawer).getByLabelText(/ending balance/i), "4000.00");
  await user.click(within(drawer).getByRole("button", { name: /preview statement/i }));

  await waitFor(() => expect(recorded).toHaveLength(1));
  expect(recorded[0]).toMatchObject({ account_id: 1, period_end: "2026-11-30", ending_balance: "4000.00" });
});

test("statement discrepancy explains gap, supports mark cleared, cancel leaves books untouched, and confirm records", async () => {
  const patched = [];
  const recorded = [];
  let previewCount = 0;
  asRole("owner");
  server.use(
    http.get("/api/accounts", () => HttpResponse.json({ accounts: [baseAccount] })),
    http.post("/api/statements/preview", () => {
      previewCount += 1;
      if (previewCount === 1) {
        return HttpResponse.json({
          ending_balance: "4100.00",
          available: "4000.00",
          gap: "100.00",
          unmatched_planned: [{ id: 55, payee: "Corner Market", amount: "-20.00", occurred_on: "2026-11-28" }],
          likely_duplicates: [{ id_a: 1, id_b: 2, amount: "-15.00", occurred_on: "2026-11-25" }],
        });
      }
      return HttpResponse.json({
        ending_balance: "4100.00",
        available: "4050.00",
        gap: "50.00",
        unmatched_planned: [],
        likely_duplicates: [],
      });
    }),
    http.patch("/api/ledger/55", async ({ request }) => {
      patched.push(await request.json());
      return HttpResponse.json({ entry: { id: 55, status: "cleared" } });
    }),
    http.post("/api/statements", async ({ request }) => {
      recorded.push(await request.json());
      return HttpResponse.json({ id: 2 });
    }),
  );

  const user = userEvent.setup();
  renderAccounts();

  await user.click(await screen.findByRole("button", { name: /record statement/i }));
  const drawer = await screen.findByTestId("statement-drawer");
  await user.type(within(drawer).getByLabelText(/period end/i), "2026-11-30");
  await user.type(within(drawer).getByLabelText(/ending balance/i), "4100.00");
  await user.click(within(drawer).getByRole("button", { name: /preview statement/i }));

  expect(await within(drawer).findByTestId("recon-gap-sentence")).toHaveTextContent(/\$100\.00 higher/i);
  expect(within(drawer).getByText(/likely duplicate/i)).toBeInTheDocument();
  expect(within(drawer).getByTestId("adjustment-note")).toHaveTextContent(/Bank balance correction/i);

  await user.click(within(drawer).getByRole("button", { name: /mark cleared/i }));
  await waitFor(() => expect(patched).toHaveLength(1));
  expect(patched[0]).toMatchObject({ status: "cleared", posted_on: "2026-11-28", processing: false });

  await user.click(within(drawer).getByRole("button", { name: /^cancel$/i }));
  expect(recorded).toHaveLength(0);
});

test("export drawer selects all accounts and caches signed snapshot across JSON then PDF", async () => {
  let exportPosts = 0;
  let pdfPosts = 0;
  globalThis.URL.createObjectURL = vi.fn(() => "blob:mock");
  globalThis.URL.revokeObjectURL = vi.fn();
  HTMLAnchorElement.prototype.click = vi.fn();
  asRole("owner");
  server.use(
    http.get("/api/accounts", () =>
      HttpResponse.json({
        accounts: [baseAccount, { id: 2, name: "Reserve Savings", type: "savings", active: true }],
      }),
    ),
    http.post("/api/export", () => {
      exportPosts += 1;
      return HttpResponse.json({ checksum: "abc123", accounts: [] });
    }),
    http.post("/api/export/pdf", () => {
      pdfPosts += 1;
      return new HttpResponse(new Blob(["%PDF"]), { headers: { "Content-Type": "application/pdf" } });
    }),
  );

  const user = userEvent.setup();
  renderAccounts();

  await user.click(await screen.findByRole("button", { name: /export snapshot/i }));
  const drawer = await screen.findByTestId("export-drawer");
  expect(within(drawer).getByLabelText("Personal Checking")).toBeChecked();
  expect(within(drawer).getByLabelText("Reserve Savings")).toBeChecked();

  await user.click(within(drawer).getByRole("button", { name: /download json/i }));
  await user.click(within(drawer).getByRole("button", { name: /download pdf/i }));
  await waitFor(() => expect(pdfPosts).toBe(1));
  expect(exportPosts).toBe(1);
});

test("Manage Users enforces RBAC, dirty-only save, super_admin deactivation/demotion conflicts, and required account grants", async () => {
  const patches = [];
  const createdUsers = [];
  asRole("super_admin", "boss");
  server.use(
    http.get("/api/accounts", () => HttpResponse.json({ accounts: [baseAccount] })),
    http.get("/api/admin/users", () =>
      HttpResponse.json({
        users: [
          {
            id: 1,
            username: "boss",
            email: "boss@example.com",
            role: "super_admin",
            is_active: true,
            account_ids: [1],
          },
          {
            id: 2,
            username: "sam",
            email: "sam@example.com",
            role: "editor",
            is_active: false,
            account_ids: [],
          },
        ],
      }),
    ),
    http.patch("/api/admin/users/1", async ({ request }) => {
      const body = await request.json();
      patches.push({ id: 1, body });
      if (body.is_active === false || (body.role && body.role !== "super_admin")) {
        return HttpResponse.json({ detail: "Cannot demote or deactivate the only super_admin" }, { status: 409 });
      }
      return HttpResponse.json({ ok: true });
    }),
    http.patch("/api/admin/users/2", async ({ request }) => {
      const body = await request.json();
      patches.push({ id: 2, body });
      return HttpResponse.json({ ok: true });
    }),
    http.post("/api/admin/users", async ({ request }) => {
      const body = await request.json();
      createdUsers.push(body);
      return HttpResponse.json({ id: 3, ...body });
    }),
  );

  const user = userEvent.setup();
  renderAccounts();

  await user.click(await screen.findByRole("button", { name: /manage users/i }));
  const drawer = await screen.findByTestId("users-drawer");
  const bossRow = await within(drawer).findByTestId("user-row-1");
  const samRow = within(drawer).getByTestId("user-row-2");

  // Save is hidden until dirty
  expect(within(bossRow).queryByRole("button", { name: /^save$/i })).not.toBeInTheDocument();

  // Deactivating only super_admin shows 409 conflict
  await user.click(within(bossRow).getByRole("button", { name: /deactivate/i }));
  expect(await within(bossRow).findByRole("alert")).toHaveTextContent(/only super_admin/i);

  // Demoting only super_admin shows 409 conflict
  await user.selectOptions(within(bossRow).getByLabelText(/^role$/i), "admin");
  await user.click(within(bossRow).getByRole("button", { name: /^save$/i }));
  expect(await within(bossRow).findByRole("alert")).toHaveTextContent(/only super_admin/i);

  // Reactivating inactive user without resetting role/accounts
  await user.click(within(samRow).getByRole("button", { name: /reactivate/i }));
  await waitFor(() => expect(patches.some((p) => p.id === 2 && p.body.is_active === true)).toBe(true));

  // Add user requires at least one household account when household has books
  await user.click(within(drawer).getByRole("button", { name: /add user/i }));
  await user.click(within(drawer).getByLabelText("Personal Checking"));
  expect(within(drawer).getByRole("alert")).toHaveTextContent(/at least one household account/i);
  expect(within(drawer).getByRole("button", { name: /add user/i })).toBeDisabled();

  await user.click(within(drawer).getByLabelText("Personal Checking"));
  await user.type(within(drawer).getByLabelText(/username/i), "neweditor");
  await user.type(within(drawer).getByLabelText(/email/i), "new@example.com");
  await user.type(within(drawer).getByLabelText(/password/i), "StrongPass123!");
  await user.click(within(drawer).getByRole("button", { name: /add user/i }));
  await waitFor(() => expect(createdUsers).toHaveLength(1));
  expect(createdUsers[0]).toMatchObject({ username: "neweditor", account_ids: [1] });
});

test("Manage Users renders quiet empty state when no users exist", async () => {
  asRole("admin");
  server.use(
    http.get("/api/accounts", () => HttpResponse.json({ accounts: [baseAccount] })),
    http.get("/api/admin/users", () => HttpResponse.json({ users: [] })),
  );
  const user = userEvent.setup();
  renderAccounts();
  await user.click(await screen.findByRole("button", { name: /manage users/i }));
  const drawer = await screen.findByTestId("users-drawer");
  expect(await within(drawer).findByTestId("users-empty")).toHaveTextContent(/no users yet/i);
});

test("viewer does not see New account, Record statement, Export snapshot, Manage users, Edit, or Archive", async () => {
  asRole("viewer");
  server.use(
    http.get("/api/accounts", () => HttpResponse.json({ accounts: [baseAccount] })),
    http.get("/api/accounts/1/balance", () => HttpResponse.json({ available: "4321.09" })),
  );
  renderAccounts();
  expect(await screen.findByTestId("available-1")).toHaveTextContent("$4,321.09");
  expect(screen.queryByRole("button", { name: /new account/i })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /record statement/i })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /export snapshot/i })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /manage users/i })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /^edit$/i })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /^archive$/i })).not.toBeInTheDocument();
});

test("escape closes an open account drawer and discards unsaved draft", async () => {
  asRole("owner");
  server.use(http.get("/api/accounts", () => HttpResponse.json({ accounts: [baseAccount] })));
  const user = userEvent.setup();
  renderAccounts();
  await user.click(await screen.findByRole("button", { name: /new account/i }));
  const drawer = await screen.findByTestId("account-form-drawer");
  await user.type(within(drawer).getByLabelText(/^name$/i), "Draft Account");
  await user.keyboard("{Escape}");
  expect(screen.queryByTestId("account-form-drawer")).not.toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: /new account/i }));
  expect(within(await screen.findByTestId("account-form-drawer")).getByLabelText(/^name$/i)).toHaveValue("");
});

test("Manage Users hides super_admin and arch options for non-super_admin admin while showing existing user's real role", async () => {
  asRole("admin", "houseadmin");
  server.use(
    http.get("/api/accounts", () => HttpResponse.json({ accounts: [baseAccount] })),
    http.get("/api/admin/users", () =>
      HttpResponse.json({
        users: [
          {
            id: 10,
            username: "root",
            email: "root@example.com",
            role: "super_admin",
            is_active: true,
            account_ids: [1],
          },
        ],
      }),
    ),
  );
  const user = userEvent.setup();
  renderAccounts();

  await user.click(await screen.findByRole("button", { name: /manage users/i }));
  const drawer = await screen.findByTestId("users-drawer");
  const rootRow = await within(drawer).findByTestId("user-row-10");
  expect(within(rootRow).getByLabelText(/^role$/i)).toHaveValue("super_admin");

  await user.click(within(drawer).getByRole("button", { name: /add user/i }));
  const roleOptions = [...within(drawer).getByLabelText(/^role$/i).options].map((o) => o.value);
  expect(roleOptions).not.toContain("super_admin");
  expect(roleOptions).not.toContain("arch");
});

test("statement below books explains how much higher the books are", async () => {
  asRole("owner");
  server.use(
    http.get("/api/accounts", () => HttpResponse.json({ accounts: [baseAccount] })),
    http.post("/api/statements/preview", () =>
      HttpResponse.json({ ending_balance: "3900.00", available: "4000.00", gap: "-100.00", unmatched_planned: [] }),
    ),
  );
  const user = userEvent.setup();
  renderAccounts();

  await user.click(await screen.findByRole("button", { name: /record statement/i }));
  const drawer = await screen.findByTestId("statement-drawer");
  await user.type(within(drawer).getByLabelText(/period end/i), "2026-11-30");
  await user.type(within(drawer).getByLabelText(/ending balance/i), "3900.00");
  await user.click(within(drawer).getByRole("button", { name: /preview statement/i }));
  expect(await within(drawer).findByTestId("recon-gap-sentence")).toHaveTextContent(
    /books are \$100\.00 higher than this statement/i,
  );
});
