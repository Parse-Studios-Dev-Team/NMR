import { Box, ThemeProvider } from "@mui/material";
import { render, screen, within } from "@testing-library/react";
import CashFlowCard from "./CashFlowCard.jsx";
import theme, { NMR } from "../theme.js";

const baseProjection = {
  points: [
    { date: "2026-09-03", projected: "3200.00" },
    { date: "2026-10-01", projected: "2500.00" },
    { date: "2026-10-15", projected: "4000.00" },
  ],
  upcoming: [],
  summary: {
    low_point: { date: "2026-10-01", projected: "2500.00" },
    first_negative: null,
    leftover_discretionary: "1871.00",
    envelope_remaining: "2000.00",
  },
};

test("next dip matches the plotted end of day when today nets an inflow", () => {
  render(
    <CashFlowCard
      today="2026-10-15"
      direction="forward"
      projection={{
        points: [
          { date: "2026-10-15", projected: "10251.02" },
          { date: "2026-10-20", projected: "9500.00" },
        ],
        upcoming: [],
        summary: {
          low_point: { date: "2026-10-15", projected: "7146.02" },
          first_negative: null,
        },
      }}
    />,
  );
  expect(screen.getByTestId("low-point")).toHaveTextContent("$9,500.00 · Tue Oct 20");
  expect(screen.getByTestId("low-point")).not.toHaveTextContent("$7,146.02");
  expect(screen.getByTestId("room-to-spend")).toHaveTextContent("Room to spend · $9,450.00");
  expect(screen.getByTestId("story-chip-room")).toHaveTextContent("Above floor");
});

test("the hero next dip uses the shared payday dip when the budget has one", () => {
  render(
    <CashFlowCard
      today="2026-12-05"
      budget={{
        payday: {
          left_to_assign: "1600.00",
          cash_floor: "80.00",
          next_dip: { date: "2027-01-08", projected: "-1142.58" },
          ok_until_payday: true,
        },
      }}
      projection={{
        points: [
          { date: "2026-12-05", projected: "4000.00" },
          { date: "2026-12-20", projected: "-900.00" },
        ],
        upcoming: [],
        summary: { low_point: { date: "2026-12-20", projected: "-900.00" } },
      }}
    />,
  );
  expect(screen.getByTestId("next-dip-amount")).toHaveTextContent("-$1,142.58");
  expect(screen.getByTestId("next-dip-when")).toHaveTextContent("Fri Jan 8");
  expect(screen.getByTestId("story-chip-next-dip")).toHaveTextContent("-$1,142.58");
  expect(screen.getByTestId("story-chip-next-dip")).toHaveTextContent("Fri Jan 8");
  expect(screen.getByTestId("story-chip-floor")).toHaveTextContent("$80");
  expect(screen.getByTestId("ok-until-payday")).toHaveTextContent("Above the cash floor until payday");
});

test("looking back lists history when upcoming is empty", () => {
  render(
    <CashFlowCard
      today="2030-01-15"
      direction="backward"
      projection={{
        points: [
          { date: "2030-01-02", projected: "460.00" },
          { date: "2030-01-15", projected: "500.00" },
        ],
        history: [
          {
            account_id: 1,
            date: "2030-01-02",
            payee: "Fictional Flats",
            amount: "-40.00",
            projected: "460.00",
          },
        ],
        upcoming: [],
        summary: {},
      }}
    />,
  );
  expect(screen.getByText("Activity")).toBeInTheDocument();
  expect(screen.getByText("Fictional Flats")).toBeInTheDocument();
  expect(screen.queryByText(/no activity in this window/i)).not.toBeInTheDocument();
});

test("looking back keeps today's row with the earlier history", () => {
  render(
    <CashFlowCard
      today="2030-01-15"
      direction="backward"
      projection={{
        points: [
          { date: "2030-01-02", projected: "460.00" },
          { date: "2030-01-15", projected: "488.00" },
        ],
        history: [
          {
            id: 1,
            date: "2030-01-02",
            payee: "Fictional Flats",
            amount: "-40.00",
            projected: "460.00",
          },
        ],
        upcoming: [
          {
            id: 2,
            date: "2030-01-15",
            payee: "Pinetop Grocery",
            amount: "-12.00",
            projected: "488.00",
          },
        ],
        summary: {},
      }}
    />,
  );
  expect(screen.getByText("Fictional Flats")).toBeInTheDocument();
  expect(screen.getByText("Pinetop Grocery")).toBeInTheDocument();
});

test("backward room ignores days before today", () => {
  render(
    <CashFlowCard
      today="2026-10-31"
      direction="backward"
      projection={{
        points: [
          { date: "2026-09-15", projected: "-1.00" },
          { date: "2026-10-01", projected: "-757.98" },
          { date: "2026-10-31", projected: "4584.02" },
        ],
        upcoming: [],
        summary: {
          low_point: { date: "2026-10-01", projected: "-757.98" },
          first_negative: { date: "2026-10-01", projected: "-757.98" },
        },
      }}
    />,
  );
  expect(screen.queryByTestId("room-to-spend")).not.toBeInTheDocument();
  expect(screen.getByTestId("story-chip-room")).toHaveTextContent("Above floor");
  expect(screen.getByTestId("story-chip-room")).toHaveTextContent("$4,534.02");
  expect(screen.getByTestId("room-to-spend-gap")).toHaveTextContent("Room to spend $4,534.02");
  expect(screen.getByTestId("story-chip-room")).not.toHaveTextContent("Below floor");
  expect(screen.getByTestId("story-chip-next-dip")).toHaveTextContent("-$757.98");
  const dip = screen.getByTestId("story-chip-next-dip");
  expect(dip.querySelector(".nmr-chip-figure")).toHaveTextContent("-$757.98");
  expect(dip.querySelector(".nmr-chip-meta").textContent).not.toContain("$");
  expect(screen.getByTestId("story-chip-floor").querySelector(".nmr-chip-figure")).toHaveTextContent("$50");
  expect(screen.getByTestId("story-chip-floor").querySelector(".nmr-chip-meta").textContent).not.toContain("$");
});

test("projection error replaces the empty plan list", () => {
  render(
    <CashFlowCard
      projection={undefined}
      errorMessage="to cannot be more than 365 days ahead"
    />,
  );
  expect(screen.getByTestId("projection-error")).toHaveTextContent("365 days");
  expect(screen.queryByText(/no planned activity/i)).not.toBeInTheDocument();
  expect(screen.getByTestId("low-point")).toHaveTextContent("—");
});

test("card_title_is_projected_cash_flow", () => {
  render(<CashFlowCard projection={baseProjection} />);
  expect(screen.getByRole("heading", { name: "Projected cash flow" })).toBeInTheDocument();
});

test("next_dip_hero_and_room_hide_leftover_jargon", () => {
  render(<CashFlowCard projection={baseProjection} />);
  expect(screen.getAllByText(/next dip/i).length).toBeGreaterThan(0);
  const hero = screen.getByTestId("low-point");
  expect(hero).toHaveTextContent("$2,500.00 · Thu Oct 1");
  expect(hero).toHaveClass("nmr-hero-money");
  expect(hero).toHaveStyle({ color: "var(--nmr-expense-text)" });
  const heroBlock = screen.getByTestId("next-dip-hero");
  const room = within(heroBlock).getByText("Room to spend · $2,450.00");
  expect(room).toHaveAttribute("data-testid", "room-to-spend");
  expect(room).toHaveStyle({ color: "var(--nmr-ink)" });
  expect(hero.compareDocumentPosition(room) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  const solvency = within(heroBlock).getByTestId("first-negative");
  expect(solvency).toHaveTextContent("Floor on Oct 1 · $50");
  expect(solvency).toHaveStyle({ color: "var(--nmr-muted)" });
  expect(room.compareDocumentPosition(solvency) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(heroBlock.compareDocumentPosition(screen.getByRole("img", { name: /projected from/i })) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(screen.getByTestId("story-chip-room")).toHaveTextContent("$2,450");
  expect(screen.queryByTestId("leftover-caption")).not.toBeInTheDocument();
  expect(screen.queryByTestId("leftover-band")).not.toBeInTheDocument();
  expect(screen.queryByText(/leftover would breach/i)).not.toBeInTheDocument();
  expect(screen.queryByText(/leftover envelopes/i)).not.toBeInTheDocument();
});

test("forward next dip and room ignore a past dip inside a closed month", () => {
  render(
    <CashFlowCard
      today="2026-10-01"
      direction="forward"
      projection={{
        points: [
          { date: "2026-09-01", projected: "1483.97" },
          { date: "2026-09-02", projected: "1783.97" },
          { date: "2026-09-29", projected: "-874.17" },
          { date: "2026-10-01", projected: "1435.00" },
          { date: "2026-10-15", projected: "900.00" },
        ],
        upcoming: [],
        summary: {
          low_point: { date: "2026-09-29", projected: "-874.17" },
          first_negative: { date: "2026-09-03", projected: "-805.40" },
        },
      }}
    />,
  );
  expect(screen.getByTestId("low-point")).toHaveTextContent("$900.00 · Thu Oct 15");
  expect(screen.getByTestId("low-point")).not.toHaveTextContent("Sep 29");
  expect(screen.getByTestId("room-to-spend")).toHaveTextContent("Room to spend · $850.00");
  expect(screen.getByTestId("first-negative")).toHaveTextContent("Floor on Oct 15 · $50");
  expect(screen.getByTestId("first-negative")).not.toHaveTextContent("2026-09-03");
  expect(screen.getByTestId("first-negative")).not.toHaveTextContent("Already below $0");
  expect(screen.getByTestId("story-chip-floor")).toHaveTextContent("$50");
  expect(screen.getByTestId("story-chip-floor")).toHaveTextContent("On Oct 15");
  expect(screen.getByTestId("story-chip-floor")).not.toHaveTextContent("Below $0");
  expect(screen.getByTestId("story-chip-room")).toHaveTextContent("Above floor");
  expect(screen.getByTestId("dip-beacon")).toBeInTheDocument();
  expect(screen.getByTestId("chart-x-dip")).toHaveTextContent("Oct 15");
});

test("forward solvency copy follows a future dip under the floor", () => {
  render(
    <CashFlowCard
      today="2026-10-01"
      direction="forward"
      projection={{
        points: [
          { date: "2026-10-01", projected: "1435.00" },
          { date: "2026-10-20", projected: "18.47" },
        ],
        upcoming: [],
        summary: {
          low_point: { date: "2026-10-20", projected: "18.47" },
          first_negative: null,
        },
      }}
    />,
  );
  expect(screen.getByTestId("room-to-spend")).toHaveTextContent("Room to spend · $0.00");
  expect(screen.getByTestId("first-negative")).toHaveTextContent("Floor on Oct 20 · $50");
  expect(screen.getByTestId("story-chip-room")).toHaveTextContent("Below floor");
  expect(screen.getByTestId("story-chip-floor")).toHaveTextContent("On Oct 20");
  expect(screen.getByTestId("story-chip-floor")).not.toHaveTextContent("Stays solvent");
  expect(screen.getByTestId("story-chip-floor")).not.toHaveTextContent("Below $0");
});

test("forward_next_dip_ignores_a_low_point_before_the_window", () => {
  render(
    <CashFlowCard
      today="2026-09-18"
      projection={{
        points: [
          { date: "2026-09-18", projected: "1843.83" },
          { date: "2026-09-20", projected: "1200.00" },
          { date: "2026-10-18", projected: "4000.00" },
        ],
        upcoming: [],
        summary: {
          low_point: { date: "2026-09-15", projected: "77.49" },
          first_negative: null,
        },
      }}
    />,
  );
  expect(screen.getByTestId("low-point")).toHaveTextContent("$1,200.00 · Sun Sep 20");
  expect(screen.getByTestId("low-point")).not.toHaveTextContent("Sep 15");
  expect(screen.getByTestId("room-to-spend")).toHaveTextContent("Room to spend · $1,150.00");
  expect(screen.getByTestId("story-chip-next-dip")).toHaveTextContent("Sun Sep 20");
  expect(screen.getByTestId("story-chip-next-dip")).toHaveTextContent("$1,200");
  expect(screen.queryByTestId("day-scrubber")).not.toBeInTheDocument();
  expect(screen.getByTestId("chart-hover")).toHaveTextContent("Fri Sep 18 · $1,843.83");
});

test("leftover_breach_jargon_stays_off_the_card", () => {
  render(
    <CashFlowCard
      projection={{
        ...baseProjection,
        points: [{ date: "2026-10-01", projected: "820.00" }],
        summary: {
          low_point: { date: "2026-10-01", projected: "820.00" },
          first_negative: null,
          leftover_discretionary: "1871.00",
        },
      }}
    />,
  );
  expect(screen.getByTestId("low-point")).toHaveTextContent("$820.00 · Thu Oct 1");
  expect(screen.getByTestId("room-to-spend")).toHaveTextContent("Room to spend · $770.00");
  expect(screen.getByTestId("story-chip-room")).toHaveTextContent("$770");
  expect(screen.queryByTestId("leftover-caption")).not.toBeInTheDocument();
  expect(screen.queryByText(/leftover would breach/i)).not.toBeInTheDocument();
  expect(screen.queryByText(/leftover envelopes/i)).not.toBeInTheDocument();
});

test("solvency_breach_copy_is_muted_when_true", () => {
  render(
    <CashFlowCard
      projection={{
        ...baseProjection,
        summary: {
          low_point: { date: "2026-10-01", projected: "-12.00" },
          first_negative: { date: "2026-10-01", projected: "-12.00" },
          leftover_discretionary: "1871.00",
        },
      }}
    />,
  );
  expect(screen.getByTestId("first-negative")).toHaveTextContent("-12.00 on 2026-10-01");
  expect(screen.getByTestId("first-negative")).toHaveStyle({ color: "var(--nmr-muted)" });
  expect(screen.queryByText(/leftover would breach/i)).not.toBeInTheDocument();
});

test("style_e_editorial_chips_sit_under_the_chart", () => {
  render(
    <CashFlowCard
      projection={{
        points: [
          { date: "2026-09-05", projected: "4343.00" },
          { date: "2026-09-12", projected: "115.51" },
          { date: "2026-10-05", projected: "200.00" },
        ],
        upcoming: [],
        summary: {
          low_point: { date: "2026-09-12", projected: "115.51" },
          first_negative: null,
          leftover_discretionary: "1286.66",
        },
      }}
      today="2026-09-05"
    />,
  );
  const heroBlock = screen.getByTestId("next-dip-hero");
  expect(within(heroBlock).getByTestId("low-point")).toHaveTextContent("$115.51 · Sat Sep 12");
  expect(within(heroBlock).getByText("Room to spend · $65.51")).toBeInTheDocument();
  expect(within(heroBlock).getByTestId("room-to-spend")).toHaveStyle({ color: "var(--nmr-ink)" });
  expect(within(heroBlock).getByTestId("first-negative")).toHaveTextContent("Floor on Sep 12 · $50");
  expect(heroBlock).not.toHaveTextContent("Above floor");
  const chips = screen.getByTestId("story-chips");
  const chart = screen.getByRole("img", { name: /projected from/i });
  expect(chart.compareDocumentPosition(chips) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(screen.getByTestId("story-chip-start")).toHaveTextContent("START");
  expect(screen.getByTestId("story-chip-start")).toHaveTextContent("$4.3k");
  expect(screen.getByTestId("story-chip-start")).toHaveTextContent("Sat Sep 5");
  expect(screen.getByTestId("story-chip-next-dip")).toHaveTextContent("NEXT DIP");
  expect(screen.getByTestId("story-chip-next-dip")).toHaveTextContent("Sat Sep 12");
  expect(screen.getByTestId("story-chip-next-dip")).toHaveTextContent("$115.51");
  expect(screen.getByTestId("story-chip-room")).toHaveTextContent("ROOM");
  expect(screen.getByTestId("story-chip-room")).toHaveTextContent("$65.51");
  expect(screen.getByTestId("story-chip-room")).toHaveTextContent("Above floor");
  expect(screen.getByTestId("story-chip-floor")).toHaveTextContent("FLOOR");
  expect(screen.getByTestId("story-chip-floor")).toHaveTextContent("$50");
  expect(screen.getByTestId("story-chip-floor")).toHaveTextContent("On Sep 12");
  expect(screen.getByRole("button", { name: /^forward$/i })).toHaveAttribute("aria-pressed", "true");
  expect(screen.getByRole("button", { name: /^month$/i })).toHaveAttribute("aria-pressed", "true");
  expect(screen.queryByTestId("leftover-band")).not.toBeInTheDocument();
  expect(screen.queryByText(/leftover would breach/i)).not.toBeInTheDocument();
});

test("month_end_budget_callout_stays_off_when_window_has_no_open_month_end", () => {
  render(
    <CashFlowCard
      projection={{
        points: [
          { date: "2026-10-01", projected: "800.00" },
          { date: "2026-10-31", projected: "2636.35" },
        ],
        upcoming: [],
        summary: {
          low_point: { date: "2026-10-11", projected: "59.99" },
          first_negative: null,
          leftover_discretionary: "1203.00",
          envelope_remaining: "1328.51",
        },
      }}
      today="2026-09-13"
    />,
  );
  expect(screen.queryByTestId("cash-flow-month-notice")).not.toBeInTheDocument();
  expect(screen.queryByText(/cash flow is from today/i)).not.toBeInTheDocument();
  expect(screen.queryByTestId("month-end-budget-callout")).not.toBeInTheDocument();
});

test("month_end_budget_callout_is_replaced_by_selected_month_honesty", () => {
  render(
    <CashFlowCard
      projection={{
        points: [
          { date: "2026-09-05", projected: "517.32" },
          { date: "2026-09-30", projected: "2636.35" },
          { date: "2026-10-05", projected: "3039.36" },
        ],
        upcoming: [],
        summary: {
          low_point: { date: "2026-09-12", projected: "59.99" },
          first_negative: null,
          leftover_discretionary: "1203.00",
          envelope_remaining: "1328.51",
        },
      }}
      month="2026-09"
      budget={{
        envelopes: [
          {
            category: "Groceries",
            assigned: "350.00",
            originally_budgeted: "350.00",
            remaining: "350.00",
            spent_planned: "0.00",
          },
        ],
      }}
      today="2026-09-05"
    />,
  );
  expect(screen.queryByTestId("month-end-budget-callout")).not.toBeInTheDocument();
  expect(screen.queryByText(/with full budget/i)).not.toBeInTheDocument();
  expect(screen.queryByTestId("honesty-chip")).not.toBeInTheDocument();
});

test("processing_section_is_first_above_past_due_and_upcoming", () => {
  render(
    <CashFlowCard
      projection={{
        ...baseProjection,
        processing: [
          {
            date: "2026-09-03",
            payee: "FUEL STOP #123",
            amount: "-8.00",
            projected: "1400.00",
          },
        ],
        overdue: [
          {
            date: "2026-09-01",
            payee: "Verizon Wireless",
            amount: "-422.25",
            projected: "1004.70",
          },
        ],
        upcoming: [
          {
            date: "2026-09-05",
            payee: "Spectrum",
            amount: "-80.00",
            projected: "924.70",
          },
        ],
      }}
    />,
  );
  const processing = screen.getByTestId("processing");
  const overdue = screen.getByTestId("overdue");
  const upcoming = screen.getByTestId("upcoming");
  expect(processing).toHaveTextContent("Processing");
  expect(processing).toHaveTextContent("FUEL STOP #123");
  expect(processing).toHaveTextContent("-$8.00");
  expect(processing).toHaveTextContent("after $1,400.00");
  expect(overdue).toHaveTextContent("Past due");
  expect(overdue).not.toHaveTextContent("MOBILE PURCHASE");
  expect(upcoming).toHaveTextContent("Spectrum");
  expect(upcoming).not.toHaveTextContent("MOBILE PURCHASE");
  expect(processing.compareDocumentPosition(overdue) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(overdue.compareDocumentPosition(upcoming) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(screen.getByText("Processing")).toHaveStyle({ color: "var(--nmr-ink)" });
  expect(screen.getByText("Past due")).toHaveStyle({ color: "var(--nmr-expense-text)" });
});

test("activity_rows_use_friendly_dates_and_grouped_money", () => {
  render(
    <CashFlowCard
      projection={{
        ...baseProjection,
        processing: [
          {
            date: "2026-09-09",
            payee: "Wawa",
            amount: "-23.11",
            projected: "4749.24",
          },
        ],
        overdue: [
          {
            date: "2026-09-01",
            payee: "Verizon Wireless",
            amount: "-422.25",
            projected: "1004.70",
          },
        ],
        upcoming: [
          {
            date: "2026-09-05",
            payee: "Spectrum",
            amount: "-80.00",
            projected: "924.70",
          },
        ],
      }}
    />,
  );

  const processing = screen.getByTestId("processing");
  expect(processing).toHaveTextContent("Wed Sep 9");
  expect(processing).toHaveTextContent("-$23.11");
  expect(processing).toHaveTextContent("after $4,749.24");
  expect(processing).not.toHaveTextContent("2026-09-09");
  expect(processing).not.toHaveTextContent("after 4749.24");

  const overdue = screen.getByTestId("overdue");
  expect(overdue).toHaveTextContent("Tue Sep 1");
  expect(overdue).toHaveTextContent("-$422.25");
  expect(overdue).toHaveTextContent("after $1,004.70");
  expect(overdue).not.toHaveTextContent("2026-09-01");

  const upcoming = screen.getByTestId("upcoming");
  expect(upcoming).toHaveTextContent("Sat Sep 5");
  expect(upcoming).toHaveTextContent("-$80.00");
  expect(upcoming).toHaveTextContent("after $924.70");
  expect(upcoming).not.toHaveTextContent("2026-09-05");
});

test("next_dip_hero_and_range_chips_stay_readable_at_320", () => {
  render(
    <ThemeProvider theme={theme}>
      <Box sx={{ width: 320 }} data-testid="cash-flow-320">
        <CashFlowCard
          projection={{
            points: [
              { date: "2026-09-14", projected: "4688.52" },
              { date: "2026-10-01", projected: "4000.00" },
            ],
            upcoming: [],
            summary: {
              low_point: { date: "2026-09-14", projected: "4688.52" },
              first_negative: null,
              leftover_discretionary: "100.00",
            },
          }}
          today="2026-09-14"
        />
      </Box>
    </ThemeProvider>,
  );

  const hero = screen.getByTestId("low-point");
  const amount = screen.getByTestId("next-dip-amount");
  const when = screen.getByTestId("next-dip-when");
  expect(amount).toHaveTextContent("$4,688.52");
  expect(when).toHaveTextContent("Mon Sep 14");
  expect(hero).toHaveTextContent("$4,688.52 · Mon Sep 14");
  expect(amount).toHaveStyle({ whiteSpace: "nowrap", overflow: "visible" });
  expect(when).toHaveStyle({ whiteSpace: "nowrap", overflow: "visible" });
  expect(hero).toHaveStyle({ overflow: "visible", flexWrap: "wrap" });

  const range = screen.getByTestId("projection-range");
  expect(range).toHaveStyle({ flexWrap: "wrap" });
  expect(screen.getByTestId("projection-controls")).toHaveStyle({
    flexWrap: "wrap",
    flexShrink: 0,
  });
  for (const label of ["3 days", "Week", "2 weeks", "Month", "Quarter", "Year"]) {
    const button = screen.getByRole("button", { name: new RegExp(`^${label}$`, "i") });
    expect(button).toHaveTextContent(label);
    expect(button).toHaveStyle({
      overflow: "visible",
      whiteSpace: "nowrap",
      backgroundColor: "rgb(247, 243, 234)",
    });
    expect(button.textContent).toBe(label);
  }
});

test("honesty_chip_does_not_sit_under_the_chart", () => {
  render(
    <CashFlowCard
      projection={{
        points: [
          { date: "2026-12-01", projected: "4784.00" },
          { date: "2026-12-04", projected: "17011.00" },
          { date: "2026-12-31", projected: "22900.00" },
        ],
        upcoming: [],
        summary: {
          low_point: { date: "2026-12-04", projected: "17011.00" },
          first_negative: null,
          leftover_discretionary: "760.00",
          envelope_remaining: "3460.00",
          unscheduled_remaining: "760.00",
          unscheduled_highlight: { category: "Groceries", remaining: "350.00" },
        },
      }}
      month="2026-12"
      budget={{
        envelopes: [
          { category: "Groceries", assigned: "350.00", originally_budgeted: "350.00", remaining: "350.00", spent_planned: "0.00" },
          { category: "Dining", assigned: "410.00", originally_budgeted: "410.00", remaining: "410.00", spent_planned: "0.00" },
        ],
      }}
      today="2026-09-13"
    />,
  );
  expect(screen.queryByTestId("honesty-chip")).not.toBeInTheDocument();
  expect(screen.queryByTestId("month-end-budget-callout")).not.toBeInTheDocument();
  expect(screen.getByTestId("curve-underlay")).toBeInTheDocument();
});

test("unstarted_month_chip_drops_underlay_and_avoids_zero_grocery", () => {
  render(
    <CashFlowCard
      projection={{
        points: [
          { date: "2027-01-01", projected: "22900.00" },
          { date: "2027-01-31", projected: "22900.00" },
        ],
        upcoming: [],
        summary: {
          low_point: { date: "2027-01-01", projected: "22900.00" },
          first_negative: null,
          leftover_discretionary: "0.00",
          envelope_remaining: "0.00",
          unscheduled_remaining: "0.00",
          unscheduled_highlight: null,
        },
      }}
      month="2027-01"
      budget={{ envelopes: [] }}
      today="2026-09-13"
    />,
  );
  expect(screen.queryByTestId("honesty-chip")).not.toBeInTheDocument();
  expect(screen.queryByText("Month not started")).not.toBeInTheDocument();
  expect(screen.queryByTestId("curve-underlay")).not.toBeInTheDocument();
});

test("future_month_hides_open_month_processing_and_past_due", () => {
  render(
    <CashFlowCard
      projection={{
        ...baseProjection,
        points: [
          { date: "2026-12-01", projected: "800.00" },
          { date: "2026-12-31", projected: "1200.00" },
        ],
        processing: [
          {
            date: "2026-09-03",
            payee: "FUEL STOP #123",
            amount: "-8.00",
            projected: "1400.00",
          },
        ],
        overdue: [
          {
            date: "2026-09-01",
            payee: "Verizon Wireless",
            amount: "-422.25",
            projected: "1004.70",
          },
        ],
        upcoming: [
          {
            date: "2026-12-11",
            payee: "Acme Property",
            amount: "-2100.00",
            projected: "59.99",
          },
        ],
      }}
      month="2026-12"
      budget={{ envelopes: [] }}
      today="2026-09-13"
    />,
  );
  expect(screen.queryByTestId("processing")).not.toBeInTheDocument();
  expect(screen.queryByTestId("overdue")).not.toBeInTheDocument();
  expect(screen.queryByText("FUEL STOP #123")).not.toBeInTheDocument();
  expect(screen.queryByText("Verizon Wireless")).not.toBeInTheDocument();
  expect(screen.getByTestId("upcoming")).toHaveTextContent("Acme Property");
});

test("processing_section_hides_when_empty", () => {
  render(
    <CashFlowCard
      projection={{
        ...baseProjection,
        processing: [],
        overdue: [
          {
            date: "2026-09-01",
            payee: "Verizon Wireless",
            amount: "-422.25",
            projected: "1010.59",
          },
        ],
        upcoming: [
          {
            date: "2026-09-05",
            payee: "Spectrum",
            amount: "-80.00",
            projected: "930.59",
          },
        ],
      }}
    />,
  );
  expect(screen.queryByTestId("processing")).not.toBeInTheDocument();
  expect(screen.queryByText("Processing")).not.toBeInTheDocument();
  expect(screen.getByTestId("overdue")).toHaveTextContent("Verizon Wireless");
  expect(screen.getByTestId("upcoming")).toHaveTextContent("Spectrum");
});

test("room and the floor chip use the floor on the dip date, not a later step", () => {
  render(
    <CashFlowCard
      today="2026-10-01"
      direction="forward"
      projection={{
        points: [
          { date: "2026-10-12", projected: "737.05" },
          { date: "2026-10-16", projected: "900.00" },
        ],
        upcoming: [],
        summary: {
          low_point: { date: "2026-10-12", projected: "737.05" },
          first_negative: null,
        },
      }}
      floorLine={{
        steps: [{ date: "2026-10-16", applied: "500.00", floor: "550.00", solid: false }],
        points: [
          { date: "2026-10-12", floor: "50.00", solid: false },
          { date: "2026-10-16", floor: "550.00", solid: false },
        ],
      }}
    />,
  );
  expect(screen.getByTestId("room-to-spend")).toHaveTextContent("Room to spend · $687.05");
  expect(screen.getByTestId("story-chip-floor")).toHaveTextContent("$50");
  expect(screen.getByTestId("first-negative")).toHaveTextContent("Floor on Oct 12 · $50");
  expect(screen.getByTestId("story-chip-floor")).toHaveTextContent("On Oct 12");
  expect(screen.queryByTestId("floor-step-tooltip")).not.toBeInTheDocument();
});
