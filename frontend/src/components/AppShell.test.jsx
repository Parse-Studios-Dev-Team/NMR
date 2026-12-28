import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { SWRConfig } from "swr";
import { AuthProvider } from "../auth/AuthContext.jsx";
import { ThemeModeProvider } from "../ThemeModeContext.jsx";
import AppShell from "./AppShell.jsx";

function renderAppShell({ path = "/" } = {}) {
  localStorage.setItem("accessToken", "test-token");
  return render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <ThemeModeProvider>
        <AuthProvider>
          <MemoryRouter initialEntries={[path]}>
            <Routes>
              <Route element={<AppShell />}>
                <Route path="/" element={<div>Runway body</div>} />
                <Route path="/budget" element={<div>Envelopes body</div>} />
                <Route path="/scheduled" element={<div>Scheduled Bills body</div>} />
                <Route path="/cash-flow" element={<div>Cash Flow body</div>} />
                <Route path="/ledger" element={<div>Register body</div>} />
                <Route path="/debts" element={<div>Debts body</div>} />
                <Route path="/accounts" element={<div>Accounts body</div>} />
                <Route path="/settings" element={<div>Settings body</div>} />
              </Route>
            </Routes>
          </MemoryRouter>
        </AuthProvider>
      </ThemeModeProvider>
    </SWRConfig>,
  );
}

test("zero-chrome shell renders brand lockup, 8-screen rail, warmth bar, and wave canvas with zero Accountant UI", () => {
  renderAppShell({ path: "/" });

  const wordmark = screen.getByRole("img", { name: /no more regret/i });
  expect(wordmark).toHaveAttribute("src", "/nmr-logo.svg");
  expect(screen.getByTestId("runway-wave-canvas")).toBeInTheDocument();

  const rail = screen.getByTestId("sidebar-nav");
  expect(within(rail).getByRole("link", { name: /^runway$/i })).toHaveAttribute("href", "/");
  expect(within(rail).getByRole("link", { name: /^envelopes$/i })).toHaveAttribute("href", "/budget");
  expect(within(rail).getByRole("link", { name: /^scheduled bills$/i })).toHaveAttribute("href", "/scheduled");
  expect(within(rail).getByRole("link", { name: /^cash flow$/i })).toHaveAttribute("href", "/cash-flow");
  expect(within(rail).getByRole("link", { name: /^register$/i })).toHaveAttribute("href", "/ledger");
  expect(within(rail).getByRole("link", { name: /^debts$/i })).toHaveAttribute("href", "/debts");
  expect(within(rail).getByRole("link", { name: /^accounts$/i })).toHaveAttribute("href", "/accounts");
  expect(within(rail).getByRole("link", { name: /settings and local import/i })).toHaveAttribute("href", "/settings");

  expect(screen.queryByTestId("accountant-launcher")).not.toBeInTheDocument();
  expect(screen.queryByTestId("accountant-drawer")).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /accountant/i })).not.toBeInTheDocument();
});

test("left-rail tooltip hides cleanly on click (.tiphide) and navigates to screen", async () => {
  const user = userEvent.setup();
  renderAppShell({ path: "/" });

  const rail = screen.getByTestId("sidebar-nav");
  const envelopesLink = within(rail).getByRole("link", { name: /^envelopes$/i });
  await user.click(envelopesLink);

  expect(envelopesLink).toHaveClass("tiphide");
  expect(await screen.findByText("Envelopes body")).toBeInTheDocument();
});

test("bottom warmth bar toggles Sunlit Day and Warm Sunset in light-only mode", async () => {
  const user = userEvent.setup();
  renderAppShell({ path: "/" });

  const bar = screen.getByTestId("warmth-bar");
  const dayBtn = within(bar).getByRole("button", { name: /sunlit day/i });
  const sunsetBtn = within(bar).getByRole("button", { name: /warm sunset/i });

  expect(dayBtn).toHaveAttribute("aria-pressed", "true");
  expect(document.documentElement).toHaveAttribute("data-mood", "day");
  expect(document.documentElement).toHaveAttribute("data-theme", "light");

  await user.click(sunsetBtn);
  expect(sunsetBtn).toHaveAttribute("aria-pressed", "true");
  expect(document.documentElement).toHaveAttribute("data-mood", "sunset");
  expect(document.documentElement).toHaveAttribute("data-theme", "light");
});

test("top status strip opens What-If 5-tab drawer and Quick Jump drawer with independent scroll lock (NMR-UI-030)", async () => {
  const user = userEvent.setup();
  renderAppShell({ path: "/" });

  await user.click(screen.getByRole("button", { name: /what-if/i }));
  const whatIf = await screen.findByTestId("whatif-drawer");
  expect(whatIf).toBeInTheDocument();
  expect(document.body.dataset.drawerOpen).toBe("true");
  expect(within(whatIf).getByRole("tab", { name: /make a purchase/i })).toBeInTheDocument();
  expect(within(whatIf).getByRole("tab", { name: /transfer money/i })).toBeInTheDocument();
  expect(within(whatIf).getByRole("tab", { name: /add extra income/i })).toBeInTheDocument();
  expect(within(whatIf).getByRole("tab", { name: /move a bill/i })).toBeInTheDocument();
  expect(within(whatIf).getByRole("tab", { name: /extra debt payment/i })).toBeInTheDocument();

  await user.click(within(whatIf).getByRole("button", { name: /close drawer/i }));
  expect(document.body.dataset.drawerOpen).toBeUndefined();

  await user.click(screen.getByRole("button", { name: /jump/i }));
  const cmd = await screen.findByTestId("cmd-drawer");
  expect(cmd).toBeInTheDocument();
  await user.type(within(cmd).getByLabelText(/quick jump search/i), "Register");
  await user.keyboard("{Enter}");
  expect(await screen.findByText("Register body")).toBeInTheDocument();
});
