import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { expect, test, vi } from "vitest";

vi.mock("./cleartextTransport.js", () => ({
  refusesCleartextCredentials: () => true,
  CLEARTEXT_LAN_MESSAGE: "Sign-in over plain HTTP is refused on the home network.",
}));

import { AuthProvider, useAuth } from "./AuthContext.jsx";
import { server } from "../test/server.js";

function LoginProbe() {
  const { login } = useAuth();
  return (
    <button
      type="button"
      onClick={() => {
        login("admin", "secret").catch((error) => {
          document.body.dataset.loginError = error.message;
        });
      }}
    >
      Sign in
    </button>
  );
}

test("login does not post from a home-network http page", async () => {
  const bodies = [];
  server.use(
    http.post("/api/auth/login", async ({ request }) => {
      bodies.push(await request.json());
      return HttpResponse.json({ access_token: "tok" });
    }),
  );
  render(
    <AuthProvider>
      <LoginProbe />
    </AuthProvider>,
  );
  await userEvent.click(screen.getByRole("button", { name: /sign in/i }));
  expect(bodies).toEqual([]);
  expect(document.body.dataset.loginError).toBe(
    "Sign-in over plain HTTP is refused on the home network.",
  );
});
