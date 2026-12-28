import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { SWRConfig } from "swr";
import App from "./App.jsx";
import { AuthProvider } from "./auth/AuthContext.jsx";

test("unauthenticated routes send the user to sign in", () => {
  render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <AuthProvider>
        <MemoryRouter initialEntries={["/"]}>
          <App />
        </MemoryRouter>
      </AuthProvider>
    </SWRConfig>,
  );
  expect(screen.getByRole("heading", { name: /sign in/i })).toBeInTheDocument();
});
