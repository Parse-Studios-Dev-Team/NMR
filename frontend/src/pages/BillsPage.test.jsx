import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { SWRConfig } from "swr";
import { MemoryRouter } from "react-router-dom";
import { http, HttpResponse } from "msw";
import { afterEach, describe, expect, test } from "vitest";
import BillsPage, {
  TIMELINE_MIN_STOP_PX,
  buildBillTimelineStops,
  formatTimelineDaySummary,
} from "./BillsPage.jsx";
import { freezeAppToday, releaseAppToday } from "../test/freezeAppToday.js";
import { server } from "../test/server.js";

afterEach(() => {
  releaseAppToday();
});

function renderBills() {
  return render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <MemoryRouter initialEntries={["/scheduled"]}>
        <BillsPage />
      </MemoryRouter>
    </SWRConfig>,
  );
}

function seedDenseBills({
  today = "2026-12-21",
  payday = "2026-12-24",
  upcoming = [],
  scheduled = [],
}) {
  const points = Array.from({ length: 31 }, (_, offset) => {
    const dt = new Date(Date.parse(`${today}T00:00:00Z`) + offset * 86400000)
      .toISOString()
      .slice(0, 10);
    return { date: dt, projected: "3200.00" };
  });

  server.use(
    http.get("/api/auth/me", () =>
      HttpResponse.json({
        id: 1,
        username: "owner",
        email: "owner@example.com",
        role: "owner",
        is_active: true,
      }),
    ),
    http.get("/api/accounts", () =>
      HttpResponse.json({
        accounts: [{ id: 1, name: "Checking", type: "checking", active: true }],
      }),
    ),
    http.get("/api/accounts/1/balance", () =>
      HttpResponse.json({ available: "3200.00", posted: "3200.00", projected: "3200.00" }),
    ),
    http.get("/api/floor/policy", () =>
      HttpResponse.json({
        emergency_floor: "1000.00",
        cash_floor: "100.00",
        checking_threshold: "1500.00",
        sweep_step: "500.00",
        opening_amount: "50.00",
        opening_on: "2026-10-01",
      }),
    ),
    http.get("/api/runway", () =>
      HttpResponse.json({
        cash_floor: "100.00",
        payday: payday ? { next_payday: payday } : null,
        payday_dates: payday ? [payday] : [],
      }),
    ),
    http.get("/api/scheduled", () => HttpResponse.json({ scheduled })),
    http.get("/api/projection", () =>
      HttpResponse.json({
        today,
        from: today,
        to: points[points.length - 1].date,
        points,
        upcoming,
        projected_occurrences: [],
        overdue: [],
        processing: [],
      }),
    ),
  );
}

describe("BillsPage timeline layout", () => {
  test("spaces dense adjacent-day stops with minimum width, lifted Payday marker, and single horizontal baseline", async () => {
    freezeAppToday(2026, 12, 21);
    seedDenseBills({
      today: "2026-12-21",
      payday: "2026-12-24",
      upcoming: [
        { id: 1, date: "2026-12-23", payee: "Cloud Plan", amount: "-49.00", status: "planned", scheduled_id: 101, category: "Software" },
        { id: 2, date: "2026-12-24", payee: "Payroll", amount: "2850.00", status: "planned", scheduled_id: 102, income_type: "payroll", category: "Income" },
        { id: 3, date: "2026-12-26", payee: "Electric Co", amount: "-140.00", status: "planned", scheduled_id: 103, category: "Utilities" },
        { id: 4, date: "2026-12-27", payee: "Landlord", amount: "-1650.00", status: "planned", scheduled_id: 104, category: "Housing" },
        { id: 5, date: "2027-01-02", payee: "Auto Ins", amount: "-128.00", status: "planned", scheduled_id: 105, category: "Insurance" },
        { id: 6, date: "2027-01-03", payee: "Card Beta", amount: "-85.00", status: "planned", scheduled_id: 106, category: "Debt" },
      ],
    });

    renderBills();

    const timeline = await screen.findByTestId("bills-timeline");
    expect(timeline).toHaveClass("has-payday");

    const track = within(timeline).getByTestId("bills-timeline-track");
    const stops = Array.from(track.querySelectorAll("[data-stop-date]"));
    expect(stops.map((el) => el.getAttribute("data-stop-date"))).toEqual([
      "2026-12-23",
      "2026-12-24",
      "2026-12-26",
      "2026-12-27",
      "2027-01-02",
      "2027-01-03",
    ]);

    // Minimum horizontal spacing of at least 110px per stop (no raw calendar % piling)
    const minWidthPx = Number.parseFloat(track.style.minWidth || "0");
    expect(minWidthPx).toBeGreaterThanOrEqual(stops.length * 110);

    // Every bill node aligns on a single baseline: no `.low` stagger and no percentage `left`
    const billNodes = Array.from(track.querySelectorAll(".zc-billnode"));
    expect(billNodes).toHaveLength(5);
    for (const node of billNodes) {
      expect(node).not.toHaveClass("low");
      expect(node.style.left).toBe("");
    }

    // Payday badge sits in its dedicated top lane above the date header row
    const paydayStop = within(timeline).getByTestId("bills-timeline-payday");
    expect(paydayStop).toHaveTextContent(/Payday Dec 24/i);
    expect(paydayStop.querySelector(".zc-pay-lane")).not.toBeNull();
  });

  test("caps multi-bill day labels to '<Largest Bill> + N more' with combined total and keeps full itemization in list & drawer", async () => {
    freezeAppToday(2026, 12, 21);
    seedDenseBills({
      today: "2026-12-21",
      payday: "2026-12-24",
      upcoming: [
        { id: 1, date: "2026-12-23", payee: "Cloud Plan", amount: "-49.00", status: "planned", scheduled_id: 201, category: "Software" },
        { id: 2, date: "2026-12-24", payee: "Payroll", amount: "2850.00", status: "planned", scheduled_id: 202, income_type: "payroll", category: "Income" },
        // 3 bills on Dec 26 — intentionally unsorted so largest (Phone Co $95) is NOT first
        { id: 3, date: "2026-12-26", payee: "VPN Service", amount: "-15.00", status: "planned", scheduled_id: 203, category: "Software" },
        { id: 4, date: "2026-12-26", payee: "Phone Co", amount: "-95.00", status: "planned", scheduled_id: 204, category: "Utilities" },
        { id: 5, date: "2026-12-26", payee: "Card Alpha", amount: "-40.00", status: "planned", scheduled_id: 205, category: "Debt" },
        // 2 bills on Dec 27 — Auto Ins ($128) is larger than Card Beta ($85)
        { id: 6, date: "2026-12-27", payee: "Card Beta", amount: "-85.00", status: "planned", scheduled_id: 206, category: "Debt" },
        { id: 7, date: "2026-12-27", payee: "Auto Ins", amount: "-128.00", status: "planned", scheduled_id: 207, category: "Insurance" },
        // Single bill on Jan 1
        { id: 8, date: "2027-01-01", payee: "Landlord", amount: "-1650.00", status: "planned", scheduled_id: 208, category: "Housing" },
      ],
    });

    const user = userEvent.setup();
    renderBills();

    // 3-bill day: Phone Co ($95) + 2 more, total $150
    const dec26Node = await screen.findByTestId("timeline-node-2026-12-26");
    expect(within(dec26Node).getByTestId("timeline-node-label")).toHaveTextContent("Phone Co + 2 more");
    expect(within(dec26Node).getByTestId("timeline-node-amount")).toHaveTextContent("$150");
    expect(within(dec26Node).getByTestId("timeline-node-label").textContent).not.toContain("VPN Service");

    // 2-bill day: Auto Ins ($128) + 1 more, total $213
    const dec27Node = screen.getByTestId("timeline-node-2026-12-27");
    expect(within(dec27Node).getByTestId("timeline-node-label")).toHaveTextContent("Auto Ins + 1 more");
    expect(within(dec27Node).getByTestId("timeline-node-amount")).toHaveTextContent("$213");

    // Single-bill day: Landlord (no "+ N more"), total $1,650
    const jan1Node = screen.getByTestId("timeline-node-2027-01-01");
    expect(within(jan1Node).getByTestId("timeline-node-label")).toHaveTextContent("Landlord");
    expect(within(jan1Node).getByTestId("timeline-node-label").textContent).not.toContain("more");
    expect(within(jan1Node).getByTestId("timeline-node-amount")).toHaveTextContent("$1,650");

    // Full itemization remains in the Scheduled list below
    const billList = document.getElementById("billList");
    expect(within(billList).getByText("VPN Service")).toBeInTheDocument();
    expect(within(billList).getByText("Phone Co")).toBeInTheDocument();
    expect(within(billList).getByText("Card Alpha")).toBeInTheDocument();
    expect(within(billList).getByText("Auto Ins")).toBeInTheDocument();
    expect(within(billList).getByText("Card Beta")).toBeInTheDocument();

    // Clicking the multi-bill timeline node opens the Bill Inspector showing the largest bill + full day itemization
    await user.click(dec26Node);
    const drawer = await screen.findByTestId("bills-inspector-drawer");
    expect(drawer).toHaveTextContent("Phone Co");
    expect(drawer).toHaveTextContent("$95.00");
    const sameDayList = within(drawer).getByTestId("inspector-same-day-bills");
    expect(sameDayList).toHaveTextContent("Card Alpha");
    expect(sameDayList).toHaveTextContent("VPN Service");

    // Clicking another bill in the same-day list inspects that bill
    await user.click(within(sameDayList).getByRole("button", { name: /Card Alpha/i }));
    expect(drawer).toHaveTextContent("Card Alpha");
    expect(drawer).toHaveTextContent("$40.00");
  });

  test("anchors Payday badge cleanly above date header when a bill falls on Payday", async () => {
    freezeAppToday(2026, 12, 21);
    seedDenseBills({
      today: "2026-12-21",
      payday: "2026-12-24",
      upcoming: [
        { id: 1, date: "2026-12-23", payee: "Cloud Plan", amount: "-49.00", status: "planned", scheduled_id: 301, category: "Software" },
        { id: 2, date: "2026-12-24", payee: "Payroll", amount: "2850.00", status: "planned", scheduled_id: 302, income_type: "payroll", category: "Income" },
        { id: 3, date: "2026-12-24", payee: "Card Alpha", amount: "-120.00", status: "planned", scheduled_id: 303, category: "Debt" },
        { id: 4, date: "2026-12-25", payee: "Electric Co", amount: "-140.00", status: "planned", scheduled_id: 304, category: "Utilities" },
      ],
    });

    renderBills();

    const track = await screen.findByTestId("bills-timeline-track");
    const stops = Array.from(track.querySelectorAll("[data-stop-date]"));
    expect(stops.map((el) => el.getAttribute("data-stop-date"))).toEqual([
      "2026-12-23",
      "2026-12-24",
      "2026-12-25",
    ]);

    const dec24Node = screen.getByTestId("timeline-node-2026-12-24");
    expect(dec24Node).toHaveClass("is-payday");
    expect(within(dec24Node).getByTestId("bills-timeline-payday")).toHaveTextContent(/Payday Dec 24/i);
    expect(within(dec24Node).getByTestId("timeline-node-date")).toHaveTextContent("Dec 24");
    expect(within(dec24Node).getByTestId("timeline-node-label")).toHaveTextContent("Card Alpha");
    expect(within(dec24Node).getByTestId("timeline-node-amount")).toHaveTextContent("$120");
  });

  test("pure helpers handle label tie-breaking, payday placement outside window, and minimum stop width", () => {
    expect(TIMELINE_MIN_STOP_PX).toBeGreaterThanOrEqual(110);

    // Equal amounts tie-break deterministically by name
    const tied = formatTimelineDaySummary([
      { id: "b", name: "VPN Service", amt: 50 },
      { id: "a", name: "Cloud Plan", amt: 50 },
    ]);
    expect(tied.primaryName).toBe("Cloud Plan");
    expect(tied.label).toBe("Cloud Plan + 1 more");
    expect(tied.total).toBe(100);

    // Single bill has no "+ N more"
    const single = formatTimelineDaySummary([{ id: "c", name: "Landlord", amt: 1650 }]);
    expect(single.label).toBe("Landlord");
    expect(single.moreCount).toBe(0);

    // Payday outside 30-day window omits payday lane & marker
    const noPayday = buildBillTimelineStops({
      bills: [
        { id: "1", day: 2, date: "2026-12-23", name: "Cloud Plan", amt: 49 },
        { id: "2", day: 3, date: "2026-12-24", name: "Phone Co", amt: 95 },
      ],
      nextPayday: "2027-02-01",
      paydayDayIndex: 42,
    });
    expect(noPayday.hasPayday).toBe(false);
    expect(noPayday.stops.map((s) => `${s.kind}:${s.date}`)).toEqual([
      "bill:2026-12-23",
      "bill:2026-12-24",
    ]);
  });

  test("does not place a Payday badge on a recurring Housemate Rent Split inflow (NMR-UI-029)", async () => {
    freezeAppToday(2026, 12, 21);
    seedDenseBills({
      today: "2026-12-21",
      payday: "2027-01-05",
      upcoming: [
        { id: 1, date: "2026-12-28", payee: "Electric Co", amount: "-180.00", status: "planned", scheduled_id: 401, category: "Utilities" },
        { id: 2, date: "2027-01-01", payee: "Housemate Rent Split", amount: "850.00", status: "planned", scheduled_id: 402, category: "Income" },
        { id: 3, date: "2027-01-01", payee: "Landlord", amount: "-2400.00", status: "planned", scheduled_id: 403, category: "Housing" },
        { id: 4, date: "2027-01-05", payee: "Acme Payroll", amount: "2650.00", status: "planned", scheduled_id: 404, category: "Income", income_type: "payroll" },
      ],
    });

    renderBills();

    const timeline = await screen.findByTestId("bills-timeline");
    const jan1Node = within(timeline).getByTestId("timeline-node-2027-01-01");
    expect(jan1Node).not.toHaveClass("is-payday");
    expect(within(jan1Node).queryByTestId("bills-timeline-payday")).toBeNull();

    const paydayStop = within(timeline).getByTestId("bills-timeline-payday");
    expect(paydayStop).toHaveTextContent(/Payday Jan 5/i);
  });
});
