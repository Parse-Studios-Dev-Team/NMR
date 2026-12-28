import { render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { SWRConfig } from "swr";
import { AuthProvider } from "../auth/AuthContext.jsx";
import { ACCOUNTANT_REQUEST_TIMEOUT_MS } from "../accountantChat.js";
import AppShell from "./AppShell.jsx";

function renderShell() {
  localStorage.setItem("accessToken", "test-token");
  return render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <AuthProvider>
        <MemoryRouter initialEntries={["/"]}>
          <Routes>
            <Route element={<AppShell />}>
              <Route path="/" element={<div>Runway body</div>} />
            </Route>
          </Routes>
        </MemoryRouter>
      </AuthProvider>
    </SWRConfig>,
  );
}

test("accountant chat timeout helper remains exported", () => {
  expect(ACCOUNTANT_REQUEST_TIMEOUT_MS).toBeGreaterThan(60_000);
});

test("zero-chrome app shell has zero accountant launchers, drawers, nav items, or tone switchers", () => {
  renderShell();
  expect(screen.getByTestId("sidebar-nav")).toBeInTheDocument();
  expect(screen.queryByTestId("accountant-launcher")).not.toBeInTheDocument();
  expect(screen.queryByTestId("accountant-drawer")).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /accountant/i })).not.toBeInTheDocument();
  expect(screen.queryByRole("link", { name: /accountant/i })).not.toBeInTheDocument();
  expect(screen.queryByRole("dialog", { name: /accountant/i })).not.toBeInTheDocument();
  expect(screen.queryByText(/tough tone/i)).not.toBeInTheDocument();
});
