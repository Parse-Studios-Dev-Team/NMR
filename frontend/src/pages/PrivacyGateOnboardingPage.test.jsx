import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { SWRConfig } from "swr";
import { http, HttpResponse } from "msw";
import { AuthProvider } from "../auth/AuthContext.jsx";
import { NO_GATE_BEST_FOR, readPrivacyGatePreference } from "../privacyGate.js";
import { server } from "../test/server.js";
import PrivacyGateOnboardingPage from "./PrivacyGateOnboardingPage.jsx";

function renderOnboarding() {
  localStorage.setItem("accessToken", "test-token");
  server.use(
    http.get("/api/accounts", () =>
      HttpResponse.json({
        accounts: [
          { id: 21, name: "Local Checking", type: "checking", active: true },
          { id: 22, name: "Rainy-Day Savings", type: "savings", active: true },
          { id: 23, name: "Everyday Card", type: "checking", active: true },
        ],
      }),
    ),
  );
  return render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <AuthProvider>
        <MemoryRouter initialEntries={["/onboarding"]}>
          <Routes>
            <Route path="/onboarding" element={<PrivacyGateOnboardingPage />} />
            <Route path="/" element={<div>Runway home</div>} />
          </Routes>
        </MemoryRouter>
      </AuthProvider>
    </SWRConfig>,
  );
}

test("onboarding offers three free local Privacy Gate tiers and saves Full Gate by default", async () => {
  const user = userEvent.setup();
  renderOnboarding();

  expect(await screen.findByRole("heading", { name: /choose what your ai agent can see/i })).toBeInTheDocument();
  expect(screen.getByText(/free and local/i)).toBeInTheDocument();
  expect(screen.getByText(/AGPL-3.0/)).toBeInTheDocument();
  expect(screen.queryByText(/hosted/i)).not.toBeInTheDocument();
  expect(screen.queryByText(/paid/i)).not.toBeInTheDocument();
  expect(screen.getByRole("radio", { name: /full gate/i })).toBeChecked();
  expect(screen.getAllByText(NO_GATE_BEST_FOR)).toHaveLength(2);

  await user.click(screen.getByRole("radio", { name: /partial gate/i }));
  expect(await screen.findByLabelText(/local checking/i)).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: /save privacy gate/i }));
  expect(readPrivacyGatePreference()?.tier).toBe("partial");
  expect(await screen.findByText("Runway home")).toBeInTheDocument();
});

test("privacy gate comparison table lists three tiers and key capability rows", async () => {
  const user = userEvent.setup();
  renderOnboarding();

  expect(await screen.findByTestId("privacy-gate-comparison")).toBeInTheDocument();
  expect(screen.getByRole("columnheader", { name: /full gate/i })).toBeInTheDocument();
  expect(screen.getByRole("columnheader", { name: /partial gate/i })).toBeInTheDocument();
  expect(screen.getByRole("columnheader", { name: /no gate/i })).toBeInTheDocument();
  expect(screen.getByText(/accounts ai can see/i)).toBeInTheDocument();
  expect(screen.getByText(/merchant names & memos/i)).toBeInTheDocument();
  expect(screen.getByText(/writes \(add \/ edit \/ delete\)/i)).toBeInTheDocument();
  expect(screen.getByText(/transfers to blocked accounts/i)).toBeInTheDocument();
  expect(screen.getByText(/privacy-first read-only starting point/i)).toBeInTheDocument();
  expect(screen.getByText(/daily budgeting while keeping other accounts walled off/i)).toBeInTheDocument();

  expect(screen.getByTestId("privacy-gate-compare-col-full")).toHaveClass("on");
  await user.click(screen.getByRole("radio", { name: /no gate/i }));
  expect(screen.getByTestId("privacy-gate-compare-col-none")).toHaveClass("on");
});
