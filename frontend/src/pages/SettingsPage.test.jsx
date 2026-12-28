import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { SWRConfig } from "swr";
import { http, HttpResponse } from "msw";
import { ConnectionProvider } from "../offline/ConnectionContext.jsx";
import { LAN_POSTURE, PILL_ON_LAN } from "../offline/copy.js";
import { server } from "../test/server.js";
import { ThemeModeProvider } from "../ThemeModeContext.jsx";
import { themeStorageKey } from "../themeModes.js";
import SettingsPage from "./SettingsPage.jsx";

function asRole(role) {
  server.use(
    http.get("/api/auth/me", () =>
      HttpResponse.json({
        id: 4,
        username: role,
        email: `${role}@example.com`,
        role,
        is_active: true,
      }),
    ),
  );
}

function renderSettings({ online = true } = {}) {
  return render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <MemoryRouter>
        <ThemeModeProvider userId={4}>
          <ConnectionProvider online={online}>
            <SettingsPage />
          </ConnectionProvider>
        </ThemeModeProvider>
      </MemoryRouter>
    </SWRConfig>,
  );
}

test("Settings shows $100 Cash Floor slider, inline explanation, warmth toggle, and local import panel", async () => {
  const puts = [];
  asRole("owner");
  server.use(
    http.get("/api/accounts", () =>
      HttpResponse.json({ accounts: [{ id: 1, name: "Personal Checking", type: "checking", active: true }] }),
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
    http.put("/api/floor/policy", async ({ request }) => {
      const body = await request.json();
      puts.push(body);
      return HttpResponse.json(body);
    }),
    http.get("/api/connection", () =>
      HttpResponse.json({
        lan_url: "http://10.0.0.42:3010",
        lan_urls: ["http://10.0.0.42:3010"],
        bind: "0.0.0.0",
        frontend_port: 3010,
        auth_required: true,
        public_internet: false,
        posture: LAN_POSTURE,
      }),
    ),
  );

  const user = userEvent.setup();
  localStorage.removeItem(themeStorageKey(4));
  renderSettings();

  expect(await screen.findByTestId("cash-floor-explainer")).toHaveTextContent(/starts at \$100/i);
  await waitFor(() => expect(screen.getByTestId("settings-floor-value")).toHaveTextContent("$100"));
  expect(screen.getByTestId("on-lan-pill")).toHaveTextContent(PILL_ON_LAN);

  // Move Cash Floor slider to $450 and save
  const slider = screen.getByLabelText(/cash floor/i);
  fireEvent.change(slider, { target: { value: "450" } });
  await user.click(screen.getByRole("button", { name: /save \$450 floor/i }));

  await waitFor(() => expect(puts).toHaveLength(1));
  expect(puts[0].cash_floor).toBe("450.00");

  // Warmth toggle switches Sunlit Day -> Warm Sunset (never dark!)
  const sunset = screen.getByRole("radio", { name: /warm sunset/i });
  await user.click(sunset);
  expect(sunset).toHaveAttribute("aria-checked", "true");
  expect(document.documentElement).toHaveAttribute("data-mood", "sunset");
  expect(document.documentElement).toHaveAttribute("data-theme", "light");
  expect(localStorage.getItem(themeStorageKey(4))).toBe("sunset");
  expect(screen.queryByRole("radio", { name: /dark/i })).not.toBeInTheDocument();
});

test("Local file import parses CSV, flags duplicates, and submits new rows to /api/ledger/batch", async () => {
  const batches = [];
  asRole("owner");
  server.use(
    http.get("/api/accounts", () =>
      HttpResponse.json({ accounts: [{ id: 1, name: "Personal Checking", type: "checking", active: true }] }),
    ),
    http.get("/api/ledger", () =>
      HttpResponse.json({
        entries: [
          { id: 1, occurred_on: "2026-12-20", posted_on: "2026-12-20", payee: "Corner Market", amount: "-86.24", status: "cleared", source: "import" },
        ],
      }),
    ),
    http.post("/api/ledger/batch", async ({ request }) => {
      const body = await request.json();
      batches.push(body);
      return HttpResponse.json({ created: body.entries, existing: [], matched_existing: 0 });
    }),
  );

  const user = userEvent.setup();
  renderSettings();

  const csvContent = "Date,Description,Amount\n2026-12-20,CORNER MARKET,-86.24\n2026-12-21,HARDWARE STORE,-24.50\n";
  const file = new File([csvContent], "checking.csv", { type: "text/csv" });
  const input = await screen.findByLabelText(/choose a local statement file/i);
  await user.upload(input, file);

  expect(await screen.findByText(/^1 new$/i)).toBeInTheDocument();
  expect(screen.getByText(/1 already imported/i)).toBeInTheDocument();

  await user.click(screen.getByRole("button", { name: /add 1 new transaction/i }));
  await waitFor(() => expect(batches).toHaveLength(1));
  expect(batches[0].account_id).toBe(1);
  expect(batches[0].entries).toHaveLength(1);
  expect(batches[0].entries[0]).toMatchObject({
    payee: "HARDWARE STORE",
    amount: "-24.50",
    occurred_on: "2026-12-21",
  });
});

test("viewer settings hides owner System section", async () => {
  asRole("viewer");
  renderSettings();
  expect(await screen.findByTestId("settings-page")).toBeInTheDocument();
  expect(screen.queryByTestId("system-section")).not.toBeInTheDocument();
});
