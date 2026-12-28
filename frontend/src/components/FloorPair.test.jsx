import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { SWRConfig } from "swr";
import { server } from "../test/server.js";
import FloorPair from "./FloorPair.jsx";

const envelopes = [
  { category: "Groceries", assigned: "200.00", spent: "50.00", remaining: "150.00" },
  { category: "Dining", assigned: "40.00", spent: "80.00", remaining: "-40.00" },
  { category: "Transfer", assigned: "0.00", spent: "300.00", remaining: "-300.00" },
];

function projection(stepDate, balance = "0.00") {
  return Array.from({ length: 31 }, (_, index) => {
    const iso = `2026-10-${String(index + 1).padStart(2, "0")}`;
    return { date: iso, floor: iso >= stepDate ? "640.00" : balance };
  });
}

function floorBody(date) {
  return {
    account_name: "Personal Checking",
    balance: "0.00",
    checking_available: "2200.00",
    sweep_reminder: "$500 could go to X Money",
    policy: {
      emergency_floor: "1000.00",
      cash_floor: "1000.00",
      checking_threshold: "1500.00",
      sweep_step: "500.00",
    },
    transfers: [
      {
        id: 7,
        amount: "640.00",
        scheduled_on: date,
        label: "after paycheck",
        payee: "Paycheck",
        status: "scheduled",
        timing: "scheduled",
        matched_entry_id: null,
        moves: [],
      },
    ],
    projection: projection(date),
  };
}

function renderPair() {
  return render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <FloorPair accountId={2} month="2026-10" envelopes={envelopes} canWrite />
    </SWRConfig>,
  );
}

test("saving a later floor date leaves spending figures and shows the unaffected chip", async () => {
  const user = userEvent.setup();
  let patched = null;
  server.use(
    http.get("/api/floor", () => HttpResponse.json(floorBody("2026-10-16"))),
    http.patch("/api/floor/transfers/:id", async ({ request }) => {
      patched = await request.json();
      return HttpResponse.json({
        ...floorBody("2026-10-19"),
        move: {
          old_date: "2026-10-16",
          new_date: patched.scheduled_on,
          note: patched.note,
        },
      });
    }),
  );

  renderPair();
  expect(await screen.findByTestId("spending-left-Groceries")).toHaveTextContent("$150.00");
  expect(screen.getByTestId("spending-left-Dining")).toHaveTextContent("$0.00");
  expect(screen.getByTestId("spending-over-Dining")).toHaveTextContent("Over $40.00");
  expect(screen.getByTestId("spending-left-Dining")).toHaveClass("nmr-floor-left");
  expect(screen.getByTestId("floor-balance")).toHaveTextContent("$0.00");
  expect(screen.getByTestId("floor-balance")).not.toHaveTextContent("1,500");
  expect(screen.getByTestId("sweep-threshold")).toHaveTextContent(
    "X Money sweep suggested at $1,500 checking",
  );
  expect(screen.getByTestId("floor-scale-end")).toHaveTextContent("Sweep $1,500");
  expect(screen.getByText("$640.00 step, floor rises to $640.00 · Fri Oct 16")).toBeInTheDocument();
  expect(screen.getByText("(after paycheck)")).toHaveClass("nmr-floor-reason");
  expect(screen.getByTestId("sweep-reminder")).toHaveTextContent(
    "Checking is over $1,500 · $500 could go to X Money",
  );
  expect(screen.getByTestId("floor-box").textContent).not.toMatch(/high-yield|savings/i);
  expect(screen.getByTestId("emergency-floor-marker")).toHaveTextContent("Cash Floor $1,000");
  expect(screen.getByTestId("emergency-floor-marker")).not.toHaveTextContent("Emergency target");
  expect(screen.getByTestId("projected-floor-title")).toHaveTextContent("Projected Floor · ends at $640.00");
  expect(screen.getByTestId("day-caption-2026-10-14")).toHaveTextContent("14");
  expect(screen.getByTestId("day-caption-2026-10-14")).toHaveTextContent("Wed");
  expect(screen.getByTestId("day-caption-2026-10-21")).toHaveTextContent("21");
  expect(screen.queryByTestId("day-caption-2026-10-13")).not.toBeInTheDocument();
  expect(screen.queryByTestId("day-caption-2026-10-22")).not.toBeInTheDocument();
  expect(screen.getByTestId("day-caption-2026-10-16")).toHaveClass("is-bold");
  expect(screen.queryByTestId("transfer-date")).not.toBeInTheDocument();
  expect(screen.queryByLabelText("Note")).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Save Date" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /sweep|withdraw|move money/i })).not.toBeInTheDocument();
  expect(screen.queryByText(/overspent/i)).not.toBeInTheDocument();
  expect(document.querySelector(".nmr-spend-fill")).toBeTruthy();

  await user.click(screen.getByRole("button", { name: "Adjust Date" }));
  fireEvent.change(screen.getByTestId("transfer-date"), { target: { value: "2026-10-19" } });
  await user.type(screen.getByLabelText("Note"), "Paycheck late, transfer moved");
  await user.click(screen.getByRole("button", { name: "Save Date" }));

  expect(await screen.findByTestId("spending-budget-unaffected")).toHaveTextContent(
    "Spending Budget Unaffected",
  );
  expect(screen.getByTestId("spending-left-Groceries")).toHaveTextContent("$150.00");
  expect(screen.getByTestId("spending-left-Dining")).toHaveTextContent("$0.00");
  expect(screen.getByTestId("spending-over-Dining")).toHaveTextContent("Over $40.00");
  expect(screen.getByTestId("floor-ghost")).toBeInTheDocument();
  expect(screen.getByTestId("floor-date-band")).toBeInTheDocument();
  const ghost = screen.getByTestId("floor-ghost-step");
  expect(ghost.querySelectorAll("line")).toHaveLength(2);
  expect(screen.getByTestId("axis-old")).toHaveTextContent("Oct 16");
  expect(screen.getByTestId("axis-new")).toHaveTextContent("Oct 19");
  expect(screen.getByTestId("axis-start")).toHaveTextContent("Oct 1");
  expect(screen.getByTestId("axis-end")).toHaveTextContent("Oct 31");
  expect(screen.getByTestId("floor-y-start")).toHaveTextContent("$0");
  expect(screen.getByTestId("floor-y-step")).toHaveTextContent("$640");
  expect(screen.getByTestId("floor-transfer")).toHaveClass("is-changed");
  expect(screen.getByTestId("projected-floor")).toHaveClass("is-changed");
  expect(patched).toEqual({
    scheduled_on: "2026-10-19",
    note: "Paycheck late, transfer moved",
  });
});

test("arrow keys move the floor date and reveal note and save", async () => {
  const user = userEvent.setup();
  server.use(http.get("/api/floor", () => HttpResponse.json(floorBody("2026-10-16"))));
  renderPair();
  const slider = await screen.findByRole("slider", { name: "Transfer Date" });
  slider.focus();
  await user.keyboard("{ArrowRight}");
  expect(screen.getByTestId("transfer-date")).toHaveValue("2026-10-17");
  expect(screen.getByLabelText("Note")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Save Date" })).toBeInTheDocument();
  expect(screen.getByTestId("day-caption-2026-10-17")).toHaveClass("is-bold");
  expect(screen.getByTestId("floor-date-band")).toBeInTheDocument();
  await user.keyboard("{ArrowLeft}");
  expect(screen.getByTestId("transfer-date")).toHaveValue("2026-10-16");
});

test("opening row is carried in without a transfer pill", async () => {
  server.use(
    http.get("/api/floor", () =>
      HttpResponse.json({
        ...floorBody("2026-10-16"),
        balance: "50.00",
        opening: { amount: "50.00", effective_on: "2026-10-01", applies: true },
        projection: projection("2026-10-16", "50.00"),
      }),
    ),
  );
  renderPair();
  const row = await screen.findByTestId("floor-opening");
  expect(row).toHaveTextContent("Opened Oct 1 at $50.00, from September");
  expect(row).not.toHaveTextContent("November opens");
  expect(row).toHaveTextContent("Opening");
  expect(row).not.toHaveTextContent("+$");
  expect(row).not.toHaveTextContent("to Floor");
  expect(row).not.toHaveTextContent("Scheduled");
  expect(row).not.toHaveClass("nmr-floor-panel");
  expect(screen.getByTestId("carry-in-icon")).toBeInTheDocument();
  expect(screen.getByTestId("floor-y-start")).toHaveTextContent("$50");
});

test("a late floor transfer waits for a bank row without a warning", async () => {
  server.use(
    http.get("/api/floor", () =>
      HttpResponse.json({
        ...floorBody("2026-10-02"),
        transfers: [
          {
            ...floorBody("2026-10-02").transfers[0],
            timing: "late",
          },
        ],
      }),
    ),
  );
  renderPair();
  expect(await screen.findByText("Late")).toBeInTheDocument();
  expect(screen.getByText("Waiting For Bank Row")).toBeInTheDocument();
  expect(screen.queryByText(/overspent/i)).not.toBeInTheDocument();
});

function flatMonth(month, amount) {
  const [year, mon] = month.split("-").map(Number);
  const count = new Date(Date.UTC(year, mon, 0)).getUTCDate();
  return Array.from({ length: count }, (_, index) => ({
    date: `${month}-${String(index + 1).padStart(2, "0")}`,
    floor: amount,
  }));
}

test("a zero step leads with the floor that stays and hides a stale plan amount", async () => {
  server.use(
    http.get("/api/floor", () =>
      HttpResponse.json({
        ...floorBody("2026-10-30"),
        balance: "50.00",
        opening: { amount: "50.00", effective_on: "2026-10-01", applies: true },
        transfers: [
          {
            id: 1,
            amount: "0.00",
            scheduled_on: "2026-10-30",
            label: "Floor step $50 to $1,050 (plan)",
            payee: "Floor transfer",
            status: "scheduled",
            timing: "scheduled",
            matched_entry_id: null,
            moves: [],
          },
        ],
        projection: flatMonth("2026-10", "50.00"),
      }),
    ),
  );
  renderPair();
  expect(await screen.findByTestId("floor-balance")).toHaveTextContent("$50.00");
  expect(screen.getByTestId("floor-balance")).not.toHaveTextContent("1,500");
  expect(screen.getByTestId("floor-balance")).not.toHaveTextContent("1,000");
  expect(screen.getByTestId("floor-step-effect")).toHaveTextContent(
    "$0.00 step, floor stays $50.00 · Fri Oct 30",
  );
  expect(screen.queryByText(/1,050/)).not.toBeInTheDocument();
  expect(screen.queryByText(/\$50 to \$1,050/)).not.toBeInTheDocument();
  expect(screen.getByTestId("axis-new")).toHaveTextContent("Oct 30");
  expect(screen.queryByTestId("axis-end")).not.toBeInTheDocument();
  expect(screen.getByTestId("axis-start")).toHaveTextContent("Oct 1");
  expect(screen.getByTestId("projected-floor-title")).toHaveTextContent("Projected Floor · ends at $50.00");
});

test("november and december name their own opening and an empty month says the floor stays", async () => {
  function quietMonth(month) {
    return {
      account_name: "Personal Checking",
      balance: "50.00",
      checking_available: "199.70",
      sweep_reminder: null,
      opening: { amount: "50.00", effective_on: "2026-10-01", applies: true, month_amount: "50.00" },
      policy: {
        emergency_floor: "1000.00",
        checking_threshold: "1500.00",
        sweep_step: "500.00",
      },
      transfers: [],
      projection: flatMonth(month, "50.00"),
    };
  }
  server.use(http.get("/api/floor", () => HttpResponse.json(quietMonth("2026-11"))));
  const { unmount } = render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <FloorPair accountId={12} month="2026-11" envelopes={envelopes} canWrite={false} />
    </SWRConfig>,
  );
  expect(await screen.findByTestId("floor-opening")).toHaveTextContent("November opens at $50.00");
  expect(screen.getByTestId("floor-opening")).not.toHaveTextContent("Oct 1");
  expect(screen.getByTestId("floor-opening")).not.toHaveTextContent("September");
  expect(screen.getByTestId("floor-empty")).toHaveTextContent("No transfer this month");
  expect(screen.getByTestId("floor-empty")).toHaveTextContent("Floor stays at $50.00");
  expect(screen.getByTestId("projected-floor-title")).toHaveTextContent("Projected Floor · ends at $50.00");
  expect(screen.getByTestId("floor-balance")).toHaveTextContent("$50.00");
  unmount();

  server.use(http.get("/api/floor", () => HttpResponse.json(quietMonth("2026-12"))));
  render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <FloorPair accountId={12} month="2026-12" envelopes={envelopes} canWrite={false} />
    </SWRConfig>,
  );
  expect(await screen.findByTestId("floor-opening")).toHaveTextContent("December opens at $50.00");
  expect(screen.getByTestId("floor-empty")).toHaveTextContent("Floor stays at $50.00");
  expect(screen.getByTestId("projected-floor-title")).toHaveTextContent("ends at $50.00");
});
