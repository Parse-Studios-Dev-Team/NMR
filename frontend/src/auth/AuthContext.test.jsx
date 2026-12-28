import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { AuthProvider, useAuth } from "./AuthContext.jsx";
import { server } from "../test/server.js";

function LoginProbe() {
  const { login } = useAuth();
  return (
    <button type="button" onClick={() => login(" \nadmin \n", " \nmy password\n ")}>
      Sign in
    </button>
  );
}

function LogoutProbe() {
  const { logout } = useAuth();
  return (
    <button type="button" onClick={() => logout()}>
      Sign out
    </button>
  );
}

test("login posts username and password with surrounding whitespace removed", async () => {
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

  expect(bodies).toEqual([{ username: "admin", password: "my password" }]);
});

test("logout posts to the revoke endpoint and clears the stored token", async () => {
  const calls = [];
  localStorage.setItem("accessToken", "tok");
  server.use(
    http.post("/api/auth/logout", () => {
      calls.push("logout");
      return HttpResponse.json({ status: "ok" });
    }),
  );

  render(
    <AuthProvider>
      <LogoutProbe />
    </AuthProvider>,
  );
  await userEvent.click(screen.getByRole("button", { name: /sign out/i }));

  expect(calls).toEqual(["logout"]);
  expect(localStorage.getItem("accessToken")).toBeNull();
});
