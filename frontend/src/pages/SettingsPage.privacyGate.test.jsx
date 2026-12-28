import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { SWRConfig } from "swr";
import { http, HttpResponse } from "msw";
import { ConnectionProvider } from "../offline/ConnectionContext.jsx";
import { NO_GATE_BEST_FOR, writePrivacyGatePreference } from "../privacyGate.js";
import { server } from "../test/server.js";
import { ThemeModeProvider } from "../ThemeModeContext.jsx";
import SettingsPage from "./SettingsPage.jsx";

function renderSettings() {
  writePrivacyGatePreference({ tier: "full", accountIds: [] });
  server.use(
    http.get("/api/auth/me", () =>
      HttpResponse.json({
        id: 4,
        username: "owner",
        email: "owner@example.com",
        role: "owner",
        is_active: true,
      }),
    ),
    http.get("/api/accounts", () =>
      HttpResponse.json({
        accounts: [
          { id: 21, name: "Local Checking", type: "checking", active: true },
          { id: 23, name: "Everyday Card", type: "checking", active: true },
        ],
      }),
    ),
  );
  return render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <MemoryRouter>
        <ThemeModeProvider userId={4}>
          <ConnectionProvider online>
            <SettingsPage />
          </ConnectionProvider>
        </ThemeModeProvider>
      </MemoryRouter>
    </SWRConfig>,
  );
}

test("settings Privacy Gate can switch to No Gate and keeps the tightened best-for copy", async () => {
  const user = userEvent.setup();
  renderSettings();

  expect(await screen.findByRole("heading", { name: /privacy gate/i })).toBeInTheDocument();
  expect(screen.getByText(/free and local/i)).toBeInTheDocument();
  expect(screen.getAllByText(NO_GATE_BEST_FOR)).toHaveLength(2);
  expect(screen.getByTestId("privacy-gate-comparison")).toBeInTheDocument();
  expect(screen.getByText(/exact dates & categories/i)).toBeInTheDocument();
  expect(screen.queryByText(/paid hosted/i)).not.toBeInTheDocument();

  await user.click(screen.getByRole("radio", { name: /no gate/i }));
  await user.click(screen.getByRole("button", { name: /save privacy gate/i }));
  expect(screen.getByRole("radio", { name: /no gate/i })).toBeChecked();
});
