import { render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { SWRConfig } from "swr";
import { AuthProvider } from "../auth/AuthContext.jsx";
import AppShell from "./AppShell.jsx";

function renderShell() {
  localStorage.setItem("accessToken", "test-token");
  return render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <AuthProvider>
        <MemoryRouter initialEntries={["/"]}>
          <Routes>
            <Route element={<AppShell />}>
              <Route path="/" element={<div>Home body</div>} />
            </Route>
          </Routes>
        </MemoryRouter>
      </AuthProvider>
    </SWRConfig>,
  );
}

test("accountant drawer chrome is not rendered in the app shell", () => {
  renderShell();
  expect(screen.queryByTestId("accountant-launcher")).not.toBeInTheDocument();
  expect(screen.queryByTestId("accountant-drawer")).not.toBeInTheDocument();
  expect(screen.queryByRole("dialog", { name: "Accountant" })).not.toBeInTheDocument();
  expect(screen.queryByText("Tough tone")).not.toBeInTheDocument();
});
