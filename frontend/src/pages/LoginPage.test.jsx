import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { http, HttpResponse } from "msw";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import LoginPage from "./LoginPage.jsx";
import { AuthProvider } from "../auth/AuthContext.jsx";
import { ThemeModeProvider } from "../ThemeModeContext.jsx";
import { SIGNIN_QUOTES } from "../signinQuotes.js";
import { themeStorageKey } from "../themeModes.js";
import { server } from "../test/server.js";

function renderLogin(props) {
  return render(
    <AuthProvider>
      <MemoryRouter>
        <LoginPage {...props} />
      </MemoryRouter>
    </AuthProvider>,
  );
}

test("sign-in is a sunlit card with quote pane left and form right", () => {
  const quote = SIGNIN_QUOTES[0];
  renderLogin({ quote });

  const card = screen.getByTestId("signin-card");
  const pane = within(card).getByTestId("signin-quote-pane");
  expect(pane).toHaveTextContent(quote.text);
  expect(pane).toHaveTextContent(quote.attribution);
  expect(pane).toHaveTextContent(quote.source);
  expect(pane).toHaveTextContent("Attributed · not an endorsement");

  const wordmark = screen.getByAltText("No More Regret");
  expect(wordmark).toHaveAttribute("src", "/nmr-logo-light.svg");
  const logoLink = screen.getByRole("link", { name: /no more regret/i });
  expect(logoLink).toHaveAttribute("href", "/");
  expect(logoLink).toHaveClass("nmr-wordmark");
  expect(screen.getByRole("heading", { name: /sign in/i })).toBeInTheDocument();
  expect(screen.getByLabelText(/username/i)).toBeInTheDocument();
  expect(screen.getByLabelText(/password/i)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /sign in/i })).toBeInTheDocument();
});

test("sign-in shows one of the four locked quotes by default", () => {
  renderLogin();
  const pane = screen.getByTestId("signin-quote-pane");
  const shown = SIGNIN_QUOTES.filter((quote) => pane.textContent.includes(quote.text));
  expect(shown).toHaveLength(1);
  expect(pane).toHaveTextContent(shown[0].attribution);
});

test("sign-in posts credentials and keeps the locked quote copy", async () => {
  const quote = SIGNIN_QUOTES[2];
  const bodies = [];
  server.use(
    http.post("/api/auth/login", async ({ request }) => {
      bodies.push(await request.json());
      return HttpResponse.json({ access_token: "tok" });
    }),
  );

  renderLogin({ quote });
  await userEvent.type(screen.getByLabelText(/username/i), "bookkeeper");
  await userEvent.type(screen.getByLabelText(/password/i), "secret");
  await userEvent.click(screen.getByRole("button", { name: /sign in/i }));

  expect(bodies).toEqual([{ username: "bookkeeper", password: "secret" }]);
  expect(screen.getByTestId("signin-quote-pane")).toHaveTextContent(quote.text);
});

test("sign-in removes surrounding space and newline and keeps an internal password space", async () => {
  const bodies = [];
  server.use(
    http.post("/api/auth/login", async ({ request }) => {
      bodies.push(await request.json());
      return HttpResponse.json({ access_token: "tok" });
    }),
  );

  const user = userEvent.setup();
  renderLogin({ quote: SIGNIN_QUOTES[0] });
  await user.click(screen.getByLabelText(/username/i));
  await user.paste(" \nadmin \n");
  await user.click(screen.getByLabelText(/password/i));
  await user.paste(" \nmy password\n ");
  await user.click(screen.getByRole("button", { name: /sign in/i }));

  expect(bodies).toEqual([{ username: "admin", password: "my password" }]);
});

test("sign-in stays light-only Forever Summer even when legacy dark was stored", () => {
  localStorage.setItem(themeStorageKey(4), "dark");
  render(
    <AuthProvider>
      <ThemeModeProvider>
        <MemoryRouter>
          <LoginPage quote={SIGNIN_QUOTES[0]} />
        </MemoryRouter>
      </ThemeModeProvider>
    </AuthProvider>,
  );
  expect(document.documentElement).toHaveAttribute("data-theme", "light");
  expect(document.documentElement).toHaveAttribute("data-mood", "day");
  expect(screen.getByAltText("No More Regret")).toHaveAttribute("src", "/nmr-logo-light.svg");
});

test("index.html applies light-only Forever Summer mood before first paint", () => {
  const html = readFileSync(join(dirname(fileURLToPath(import.meta.url)), "../../index.html"), "utf8");
  const head = html.slice(0, html.indexOf("</head>"));
  const scriptAt = head.indexOf("nmr-theme:");
  const fontAt = head.indexOf("fonts.googleapis.com/css2");
  expect(scriptAt).toBeGreaterThan(0);
  expect(scriptAt).toBeLessThan(fontAt);
  expect(head).toContain("color-scheme: light only");
  expect(head).toContain("data-mood");
  expect(head.toLowerCase()).not.toContain("ne" + "on");
});
