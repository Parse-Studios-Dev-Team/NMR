import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { SWRConfig } from "swr";
import { server } from "../test/server.js";
import FloorPolicyCard from "./FloorPolicyCard.jsx";

const policy = {
  emergency_floor: "1000.00",
  cash_floor: "1000.00",
  checking_threshold: "1500.00",
  sweep_step: "500.00",
  opening_amount: "50.00",
  opening_on: "2026-10-01",
};

function renderCard() {
  return render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <FloorPolicyCard />
    </SWRConfig>,
  );
}

test("a failed floor save keeps the typed value and names the old floor", async () => {
  server.use(
    http.get("/api/auth/me", () =>
      HttpResponse.json({ id: 1, username: "admin", role: "super_admin" }),
    ),
    http.get("/api/floor/policy", () => HttpResponse.json(policy)),
    http.put("/api/floor/policy", () =>
      HttpResponse.json(
        { detail: [{ loc: ["body", "cash_floor"], msg: "value is not a valid decimal", type: "decimal_parsing" }] },
        { status: 422 },
      ),
    ),
  );
  const user = userEvent.setup();
  renderCard();
  const input = await screen.findByLabelText(/cash floor/i);
  await user.clear(input);
  await user.type(input, "800.00");
  await user.click(screen.getByRole("button", { name: /save floor rules/i }));
  expect(await screen.findByText(/not saved/i)).toHaveTextContent("Enter an amount like 12.34.");
  expect(screen.getByText(/not saved/i)).toHaveTextContent("$1,000.00");
  expect(input).toHaveValue("800.00");
});

test("saved appears only after the server confirms the floor", async () => {
  server.use(
    http.get("/api/auth/me", () =>
      HttpResponse.json({ id: 1, username: "admin", role: "super_admin" }),
    ),
    http.get("/api/floor/policy", () => HttpResponse.json(policy)),
    http.put("/api/floor/policy", async ({ request }) => {
      const body = await request.json();
      return HttpResponse.json({ ...policy, cash_floor: body.cash_floor });
    }),
  );
  const user = userEvent.setup();
  renderCard();
  const input = await screen.findByLabelText(/cash floor/i);
  await user.clear(input);
  await user.type(input, "800.00");
  await user.click(screen.getByRole("button", { name: /save floor rules/i }));
  expect(await screen.findByText(/^saved /i)).toHaveTextContent("$800.00");
});

test("floor rules copy references current screen names and uses sentence-case labels", async () => {
  server.use(
    http.get("/api/auth/me", () =>
      HttpResponse.json({ id: 1, username: "admin", role: "super_admin" }),
    ),
    http.get("/api/floor/policy", () => HttpResponse.json(policy)),
  );
  renderCard();
  const card = await screen.findByTestId("floor-policy");
  expect(card).toHaveTextContent("Floor rules");
  expect(card).toHaveTextContent(/Cash flow/);
  expect(card).toHaveTextContent(/Envelopes/);
  expect(card).not.toHaveTextContent(/Runway|Budget|Spending/);
  expect(screen.getByLabelText("Checking threshold")).toBeInTheDocument();
  expect(screen.getByLabelText("Sweep step")).toBeInTheDocument();
  expect(screen.getByLabelText("Cash floor")).toBeInTheDocument();
  expect(screen.getByLabelText("Opening date")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Save floor rules" })).toBeInTheDocument();
});
