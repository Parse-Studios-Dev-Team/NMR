import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import CashFlowChart from "./CashFlowChart.jsx";
import { NMR } from "../theme.js";

const points = [
  { date: "2026-08-01", projected: "987.50" },
  { date: "2026-08-02", projected: "950.00" },
  { date: "2026-08-03", projected: "800.00" },
];

test("hovering a day shows that day's projected balance", async () => {
  const user = userEvent.setup();
  render(
    <CashFlowChart
      points={points}
      lowPoint={{ date: "2026-08-03", projected: "800.00" }}
      today="2026-08-01"
    />,
  );
  const hover = screen.getByTestId("chart-hover");
  expect(hover).toHaveStyle({ visibility: "visible" });
  expect(hover).toHaveTextContent("Sat Aug 1 · $987.50");
  expect(hover).not.toHaveTextContent("2026-08-01 987.50");
  expect(screen.queryByTestId("day-scrubber")).not.toBeInTheDocument();
  await user.hover(screen.getByTestId("chart-day-2026-08-02"));
  expect(hover).toHaveTextContent("Sun Aug 2 · $950.00");
  expect(hover).not.toHaveTextContent("2026-08-02 950.00");
  expect(screen.getByTestId("day-scrubber")).toHaveAttribute("data-date", "2026-08-02");
});

test("leaving the chart and lifting a touch clear the scrub back to today", async () => {
  const user = userEvent.setup();
  render(
    <CashFlowChart
      points={points}
      lowPoint={{ date: "2026-08-03", projected: "800.00" }}
      today="2026-08-01"
    />,
  );
  const chart = screen.getByRole("img", { name: /projected from/i });
  expect(screen.queryByTestId("day-scrubber")).not.toBeInTheDocument();
  expect(screen.getByTestId("chart-hover")).toHaveTextContent("Sat Aug 1 · $987.50");
  await user.hover(screen.getByTestId("chart-day-2026-08-02"));
  expect(screen.getByTestId("day-scrubber")).toHaveAttribute("data-date", "2026-08-02");
  await user.unhover(screen.getByTestId("chart-day-2026-08-02"));
  await user.unhover(chart);
  expect(screen.queryByTestId("day-scrubber")).not.toBeInTheDocument();
  expect(screen.getByTestId("chart-hover")).toHaveTextContent("Sat Aug 1 · $987.50");
  fireEvent.pointerDown(screen.getByTestId("chart-day-2026-08-03"), { pointerType: "touch" });
  expect(screen.getByTestId("day-scrubber")).toHaveAttribute("data-date", "2026-08-03");
  expect(screen.getByTestId("chart-hover")).toHaveTextContent("Mon Aug 3 · $800.00");
  fireEvent.pointerUp(chart, { pointerType: "touch" });
  expect(screen.queryByTestId("day-scrubber")).not.toBeInTheDocument();
  expect(screen.getByTestId("chart-hover")).toHaveTextContent("Sat Aug 1 · $987.50");
});

test("chart hover label formats the selected day instead of a raw debug line", () => {
  render(
    <CashFlowChart
      points={[{ date: "2026-09-24", projected: "4695.02" }]}
      today="2026-09-24"
    />,
  );
  const hover = screen.getByTestId("chart-hover");
  expect(hover).toHaveTextContent("Thu Sep 24 · $4,695.02");
  expect(hover.textContent).not.toMatch(/\d{4}-\d{2}-\d{2}/);
  expect(hover).not.toHaveTextContent("2026-09-24 4695.02");
});

test("hover label reserves space so the chart does not shift", async () => {
  const user = userEvent.setup();
  render(<CashFlowChart points={points} lowPoint={{ date: "2026-08-03", projected: "800.00" }} />);
  const chart = screen.getByRole("img", { name: /projected from/i });
  const before = chart.getBoundingClientRect().top;
  await user.hover(screen.getByTestId("chart-day-2026-08-02"));
  expect(chart.getBoundingClientRect().top).toBe(before);
});

test("chart_draws_fifty_dollar_floor", () => {
  render(<CashFlowChart points={points} lowPoint={{ date: "2026-08-03", projected: "800.00" }} leftover="0.00" />);
  expect(screen.getByTestId("safety-floor")).toBeInTheDocument();
  expect(screen.getByTestId("floor-label")).toHaveTextContent("Floor $50");
});

test("chart labels the real low when cash falls below the floor", () => {
  render(
    <CashFlowChart
      points={[
        { date: "2026-10-01", projected: "1435.00" },
        { date: "2026-10-15", projected: "-20.00" },
      ]}
      lowPoint={{ date: "2026-10-15", projected: "-20.00" }}
      today="2026-10-01"
    />,
  );
  expect(screen.getByTestId("floor-label")).toHaveTextContent("Floor $50");
  expect(screen.getByTestId("chart-y-min")).toHaveTextContent("$50");
  expect(screen.getByTestId("chart-y-low")).toHaveTextContent("-$20");
  expect(screen.getByTestId("chart-y-max")).toHaveTextContent("$1.4k");
});

test("chart_y_domain_is_projected_curve_and_floor_not_leftover", () => {
  render(
    <CashFlowChart
      points={[
        { date: "2026-09-05", projected: "4343.00" },
        { date: "2026-09-12", projected: "115.51" },
        { date: "2026-10-05", projected: "200.00" },
      ]}
      lowPoint={{ date: "2026-09-12", projected: "115.51" }}
      leftover="1286.66"
      showUnderlay
    />,
  );
  expect(screen.queryByTestId("leftover-band")).not.toBeInTheDocument();
  expect(screen.queryByTestId("curve-wash")).not.toBeInTheDocument();
  expect(screen.getByTestId("chart-y-max")).toHaveTextContent("$4.3k");
  expect(screen.getByTestId("chart-y-min")).toHaveTextContent("$50");
  expect(screen.getByTestId("curve-underlay")).toBeInTheDocument();
  expect(screen.getByTestId("curve-underlay-clip")).toBeInTheDocument();
});

test("underlay_does_not_expand_y_when_leftover_is_larger_than_the_stroke", () => {
  render(
    <CashFlowChart
      points={[
        { date: "2026-12-01", projected: "4784.00" },
        { date: "2026-12-31", projected: "22900.00" },
      ]}
      lowPoint={{ date: "2026-12-01", projected: "4784.00" }}
      leftover="999999"
      showUnderlay
    />,
  );
  expect(screen.getByTestId("chart-y-max")).toHaveTextContent("$23k");
  expect(screen.getByTestId("chart-y-min")).toHaveTextContent("$50");
  expect(screen.getByTestId("curve-underlay")).toBeInTheDocument();
});

test("style_e_chart_is_taller_with_ink_teal_underlay_and_yellow_beacon", () => {
  render(
    <CashFlowChart
      points={[
        { date: "2026-09-05", projected: "4343.00" },
        { date: "2026-09-12", projected: "115.51" },
        { date: "2026-10-05", projected: "200.00" },
      ]}
      lowPoint={{ date: "2026-09-12", projected: "115.51" }}
      leftover="760.00"
      showUnderlay
    />,
  );
  const chart = screen.getByRole("img", { name: /projected from/i });
  expect(chart).toHaveAttribute("viewBox", "0 0 640 240");
  expect(chart).toHaveStyle({ height: "240px", width: "100%" });
  const stops = screen.getByTestId("curve-underlay-gradient").querySelectorAll("stop");
  expect(stops[0]).toHaveAttribute("stop-color", "var(--chart-fill)");
  expect(stops[1]).toHaveAttribute("stop-color", "var(--chart-fill)");
  expect(screen.queryByTestId("curve-wash")).not.toBeInTheDocument();
  expect(screen.queryByTestId("curve-wash-gradient")).not.toBeInTheDocument();
  expect(screen.getByTestId("curve-underlay")).toHaveAttribute("fill", "var(--chart-fill)");
  expect(screen.getByTestId("dip-beacon")).toBeInTheDocument();
  expect(screen.getByTestId("dip-beacon-core")).toHaveAttribute("fill", NMR.yellow);
  expect(screen.getByTestId("dip-beacon-core")).toHaveAttribute("stroke", NMR.coral);
  expect(screen.getByTestId("safety-floor")).toHaveAttribute("stroke", "var(--floor)");
  expect(screen.getByTestId("curve-line")).toHaveAttribute("stroke", "var(--chart-line)");
  expect(screen.getByTestId("floor-label")).toHaveAttribute("fill", "var(--nmr-chart-floor-label)");
  expect(screen.getByTestId("chart-x-start")).toHaveTextContent("Sep 5");
  expect(screen.getByTestId("chart-x-dip")).toHaveTextContent("Sep 12");
  expect(screen.getByTestId("chart-x-end")).toHaveTextContent("Oct 5");
});

test("the plot uses the card width after data arrives instead of a scaled 640 viewBox", () => {
  const original = HTMLElement.prototype.getBoundingClientRect;
  HTMLElement.prototype.getBoundingClientRect = function getBoundingClientRect() {
    return { width: 390, height: 240, top: 0, left: 0, bottom: 240, right: 390, x: 0, y: 0, toJSON() { return {}; } };
  };
  try {
    const { rerender } = render(<CashFlowChart points={[]} />);
    rerender(
      <CashFlowChart
        points={[
          { date: "2026-10-01", projected: "100.00" },
          { date: "2026-10-02", projected: "90.00" },
        ]}
      />,
    );
    const chart = screen.getByRole("img", { name: /projected from/i });
    expect(chart).toHaveAttribute("viewBox", "0 0 390 240");
    expect(chart).toHaveStyle({ height: "240px", width: "100%" });
  } finally {
    HTMLElement.prototype.getBoundingClientRect = original;
  }
});

test("axis labels include the year when the window crosses a year", () => {
  render(
    <CashFlowChart
      points={[
        { date: "2026-10-01", projected: "100.00" },
        { date: "2027-10-01", projected: "80.00" },
      ]}
      lowPoint={{ date: "2027-10-01", projected: "80.00" }}
    />,
  );
  expect(screen.getByTestId("chart-x-start")).toHaveTextContent("Oct 1, 2026");
  expect(screen.getByTestId("chart-x-dip")).toHaveTextContent("Oct 1, 2027");
  expect(screen.queryByTestId("chart-x-end")).not.toBeInTheDocument();
  expect(screen.getByTestId("chart-x-start")).not.toHaveTextContent(/^Oct 1$/);
});

const steppedFloor = {
  cap: "1500.00",
  opening: "50.00",
  steps: [
    { date: "2026-10-16", applied: "500.00", floor: "550.00", solid: true, status: "done" },
    { date: "2026-10-30", applied: "500.00", floor: "1050.00", solid: false, status: "scheduled" },
  ],
  points: [
    { date: "2026-10-01", floor: "50.00", solid: false },
    { date: "2026-10-16", floor: "550.00", solid: true },
    { date: "2026-10-30", floor: "1050.00", solid: false },
  ],
};

test("stepped floor is solid after import and dashed while planned, with a tooltip and room label", async () => {
  const user = userEvent.setup();
  render(
    <CashFlowChart
      points={steppedFloor.points.map((point, index) => ({
        date: point.date,
        projected: index === 2 ? "1900.00" : "2100.00",
      }))}
      lowPoint={{ date: "2026-10-30", projected: "1900.00" }}
      today="2026-10-01"
      floorLine={steppedFloor}
      leftover="500.00"
      showUnderlay
    />,
  );
  expect(screen.getByTestId("floor-run-2026-10-01")).toHaveAttribute("data-solid", "false");
  expect(screen.getByTestId("floor-run-2026-10-01")).toHaveAttribute("stroke-dasharray", "4 4");
  expect(screen.getByTestId("floor-run-2026-10-16")).toHaveAttribute("data-solid", "true");
  expect(screen.getByTestId("floor-run-2026-10-16")).not.toHaveAttribute("stroke-dasharray");
  expect(screen.getByTestId("floor-run-2026-10-30")).toHaveAttribute("data-solid", "false");
  expect(screen.getByTestId("floor-step-2026-10-16")).toHaveAttribute("data-dashed", "false");
  expect(screen.getByTestId("floor-step-2026-10-30")).toHaveAttribute("data-dashed", "true");
  const earlierAmount = screen.getByTestId("floor-step-amount-2026-10-16");
  const earlierRiser = screen.getByTestId("floor-step-2026-10-16").querySelector("circle[r='3.5']");
  expect(earlierAmount).toHaveAttribute("text-anchor", "start");
  expect(Number(earlierAmount.getAttribute("x"))).toBe(Number(earlierRiser.getAttribute("cx")) + 8);
  expect(Number(earlierAmount.getAttribute("y"))).toBeCloseTo(Number(earlierRiser.getAttribute("cy")) - 8, 5);
  expect(screen.getByTestId("room-to-spend-gap")).toHaveTextContent("Room to spend $850");
  expect(screen.getByTestId("floor-label")).toHaveTextContent("Floor $1,050");
  const floorLabel = screen.getByTestId("floor-label");
  const riser = screen.getByTestId("floor-step-2026-10-30").querySelector("circle[r='3.5']");
  const rise = screen.getByTestId("floor-run-2026-10-30").getAttribute("points").split(" ").slice(0, 2).map((pair) => pair.split(",").map(Number));
  const mid = (rise[0][1] + rise[1][1]) / 2;
  const stepAmount = screen.getByTestId("floor-step-amount-2026-10-30");
  const floorName = screen.getByTestId("floor-label-name");
  expect(floorLabel).toHaveAttribute("text-anchor", "end");
  expect(Number(floorLabel.getAttribute("x"))).toBe(Number(riser.getAttribute("cx")) - 6);
  expect(Number(stepAmount.getAttribute("y"))).toBeCloseTo(mid - 7, 5);
  expect(Number(floorName.getAttribute("y"))).toBeCloseTo(mid + 7, 5);
  expect(stepAmount).toHaveTextContent("+$500");
  expect(stepAmount).toHaveAttribute("fill", "var(--nmr-chart-step-label)");
  expect(floorName).toHaveTextContent("Floor $1,050");
  expect(floorName).toHaveAttribute("fill", "var(--nmr-chart-floor-label)");
  expect(screen.queryByTestId("chart-x-end")).not.toBeInTheDocument();
  expect(screen.getByTestId("chart-x-dip")).toHaveTextContent("Oct 30");
  expect(screen.getByTestId("chart-x-start")).toHaveAttribute("fill", "var(--nmr-chart-axis)");
  expect(screen.getByTestId("chart-start-dot")).toHaveAttribute("fill", "var(--nmr-chart-start)");
  expect(screen.getByTestId("chart-start-dot")).toHaveAttribute("stroke", "var(--nmr-chart-start-ring)");
  expect(screen.getByTestId("room-fill")).toBeInTheDocument();
  expect(screen.queryByTestId("curve-underlay")).not.toBeInTheDocument();
  expect(screen.queryByTestId("floor-step-tooltip")).not.toBeInTheDocument();
  const opening = screen.getByTestId("floor-run-2026-10-01").getAttribute("points").split(" ");
  const risen = screen.getByTestId("floor-run-2026-10-16").getAttribute("points").split(" ").map((pair) => pair.split(","));
  expect(opening[opening.length - 1].split(",")[0]).toBe(risen[0][0]);
  expect(risen[0][0]).toBe(risen[1][0]);
  expect(risen[0][1]).not.toBe(risen[1][1]);
  await user.hover(screen.getByTestId("floor-step-2026-10-16"));
  expect(screen.getByTestId("floor-step-tooltip")).toHaveTextContent("+$500 floor transfer, floor now $550");
  await user.hover(screen.getByTestId("chart-day-2026-10-30"));
  expect(screen.getByTestId("floor-step-tooltip")).toHaveTextContent("+$500 floor transfer, floor now $1,050");
});

test("a future step stays dashed until the row says it was imported", () => {
  const planned = {
    ...steppedFloor,
    steps: steppedFloor.steps.map((step) => ({ ...step, solid: false, status: "scheduled" })),
    points: steppedFloor.points.map((point) => ({ ...point, solid: false })),
  };
  render(
    <CashFlowChart
      points={planned.points.map((point) => ({ date: point.date, projected: "900.00" }))}
      lowPoint={{ date: "2026-10-30", projected: "900.00" }}
      today="2026-10-01"
      floorLine={planned}
    />,
  );
  expect(screen.getByTestId("floor-step-2026-10-16")).toHaveAttribute("data-dashed", "true");
  expect(screen.getByTestId("floor-step-2026-10-30")).toHaveAttribute("data-dashed", "true");
  const opening = screen.getByTestId("floor-run-2026-10-01");
  const firstRise = screen.getByTestId("floor-run-2026-10-16");
  const secondRise = screen.getByTestId("floor-run-2026-10-30");
  for (const run of [opening, firstRise, secondRise]) {
    expect(run).toHaveAttribute("data-solid", "false");
    expect(run).toHaveAttribute("stroke-dasharray", "4 4");
  }
  const openingPts = opening.getAttribute("points").split(" ");
  const firstPts = firstRise.getAttribute("points").split(" ").map((pair) => pair.split(","));
  const secondPts = secondRise.getAttribute("points").split(" ").map((pair) => pair.split(","));
  expect(openingPts[openingPts.length - 1].split(",")[0]).toBe(firstPts[0][0]);
  expect(firstPts[0][0]).toBe(firstPts[1][0]);
  expect(firstPts[0][1]).not.toBe(firstPts[1][1]);
  expect(firstPts[firstPts.length - 1][0]).toBe(secondPts[0][0]);
  expect(secondPts[0][0]).toBe(secondPts[1][0]);
  expect(secondPts[0][1]).not.toBe(secondPts[1][1]);
});

test("a phone chart tucks the room label under the dip and hides a step amount under the scrub", () => {
  vi.stubGlobal("matchMedia", (query) => ({
    matches: query.includes("max-width"),
    media: query,
    addEventListener: () => {},
    removeEventListener: () => {},
  }));
  const original = HTMLElement.prototype.getBoundingClientRect;
  HTMLElement.prototype.getBoundingClientRect = function getBoundingClientRect() {
    return { width: 390, height: 240, top: 0, left: 0, bottom: 240, right: 390, x: 0, y: 0, toJSON() { return {}; } };
  };
  try {
    const days = ["2026-10-01", "2026-10-04", "2026-10-07", "2026-10-10", "2026-10-13", "2026-10-16", "2026-10-19", "2026-10-22", "2026-10-26", "2026-10-30"];
    render(
      <CashFlowChart
        points={days.map((date) => ({
          date,
          projected: date === "2026-10-26" ? "1366.02" : "2100.00",
        }))}
        lowPoint={{ date: "2026-10-26", projected: "1366.02" }}
        today="2026-10-01"
        floorLine={{
          steps: [
            { date: "2026-10-16", applied: "500.00", floor: "550.00", solid: false },
            { date: "2026-10-30", applied: "500.00", floor: "1050.00", solid: false },
          ],
          points: days.map((date) => ({
            date,
            floor: date < "2026-10-16" ? "50.00" : date < "2026-10-30" ? "550.00" : "1050.00",
            solid: false,
          })),
        }}
      />,
    );
    const room = screen.getByTestId("room-to-spend-gap");
    const dip = screen.getByTestId("dip-beacon-core");
    const lastStep = screen.getByTestId("floor-step-2026-10-30").querySelector("circle[r='3.5']");
    const amount = screen.getByTestId("floor-step-amount-2026-10-30");
    expect(Number(room.getAttribute("y"))).toBe(Number(dip.getAttribute("cy")) + 28);
    const half = "Room to spend $816.02".length * 7.2 / 2;
    expect(Number(room.getAttribute("x")) + half).toBeLessThanOrEqual(Number(lastStep.getAttribute("cx")) - 6);
    expect(Number(room.getAttribute("x")) + half).toBeLessThanOrEqual(Number(amount.getAttribute("x")));
    expect(screen.getByTestId("floor-label")).toHaveAttribute("text-anchor", "end");
    expect(Number(amount.getAttribute("x"))).toBe(Number(lastStep.getAttribute("cx")) - 6);
    expect(screen.getByTestId("floor-label-name")).toHaveTextContent("Floor $1,050");
    const earlier = screen.getByTestId("floor-step-amount-2026-10-16");
    const earlierRiser = screen.getByTestId("floor-step-2026-10-16").querySelector("circle[r='3.5']");
    const rise = screen.getByTestId("floor-run-2026-10-16").getAttribute("points").split(" ").slice(0, 2).map((pair) => Number(pair.split(",")[1]));
    const mid = (rise[0] + rise[1]) / 2;
    expect(earlier).toHaveAttribute("text-anchor", "end");
    expect(Number(earlier.getAttribute("x"))).toBe(Number(earlierRiser.getAttribute("cx")) - 6);
    expect(Number(earlier.getAttribute("y"))).toBeCloseTo(mid, 5);
    const stackLeft = Number(screen.getByTestId("floor-label").getAttribute("x")) - "Floor $1,050".length * 7.2;
    expect(Number(earlier.getAttribute("x"))).toBeLessThanOrEqual(stackLeft);
    fireEvent.mouseEnter(screen.getByTestId("chart-day-2026-10-30"));
    expect(screen.queryByTestId("floor-step-amount-2026-10-30")).not.toBeInTheDocument();
    expect(screen.getByTestId("floor-step-amount-2026-10-16")).toBeInTheDocument();
  } finally {
    HTMLElement.prototype.getBoundingClientRect = original;
    vi.unstubAllGlobals();
  }
});

test("a phone step label leaves the gap when the room label already sits there", () => {
  vi.stubGlobal("matchMedia", (query) => ({
    matches: query.includes("max-width"),
    media: query,
    addEventListener: () => {},
    removeEventListener: () => {},
  }));
  const original = HTMLElement.prototype.getBoundingClientRect;
  HTMLElement.prototype.getBoundingClientRect = function getBoundingClientRect() {
    return { width: 390, height: 240, top: 0, left: 0, bottom: 240, right: 390, x: 0, y: 0, toJSON() { return {}; } };
  };
  try {
    render(
      <CashFlowChart
        points={[
          { date: "2026-10-01", projected: "400.00" },
          { date: "2026-10-16", projected: "400.00" },
          { date: "2026-10-26", projected: "436.00" },
          { date: "2026-10-30", projected: "400.00" },
        ]}
        lowPoint={{ date: "2026-10-26", projected: "436.00" }}
        today="2026-10-01"
        floorLine={{
          steps: [
            { date: "2026-10-16", applied: "500.00", floor: "550.00", solid: false },
            { date: "2026-10-30", applied: "500.00", floor: "1050.00", solid: false },
          ],
          points: [
            { date: "2026-10-01", floor: "50.00", solid: false },
            { date: "2026-10-16", floor: "550.00", solid: false },
            { date: "2026-10-26", floor: "550.00", solid: false },
            { date: "2026-10-30", floor: "1050.00", solid: false },
          ],
        }}
      />,
    );
    const rise = screen.getByTestId("floor-run-2026-10-16").getAttribute("points").split(" ").slice(0, 2).map((pair) => Number(pair.split(",")[1]));
    const lowerY = Math.max(...rise);
    const amount = screen.getByTestId("floor-step-amount-2026-10-16");
    const riser = screen.getByTestId("floor-step-2026-10-16").querySelector("circle[r='3.5']");
    expect(amount).toHaveAttribute("text-anchor", "end");
    expect(Number(amount.getAttribute("x"))).toBe(Number(riser.getAttribute("cx")) - 6);
    expect(Number(amount.getAttribute("y"))).toBeGreaterThan(lowerY);
  } finally {
    HTMLElement.prototype.getBoundingClientRect = original;
    vi.unstubAllGlobals();
  }
});

test("the stacked floor label follows the last riser, not a fixed date", () => {
  render(
    <CashFlowChart
      points={[
        { date: "2026-11-01", projected: "2000.00" },
        { date: "2026-11-12", projected: "1800.00" },
      ]}
      lowPoint={{ date: "2026-11-12", projected: "1800.00" }}
      today="2026-11-01"
      floorLine={{
        steps: [{ date: "2026-11-12", applied: "450.00", floor: "500.00", solid: false }],
        points: [
          { date: "2026-11-01", floor: "50.00", solid: false },
          { date: "2026-11-12", floor: "500.00", solid: false },
        ],
      }}
    />,
  );
  const riser = screen.getByTestId("floor-step-2026-11-12").querySelector("circle[r='3.5']");
  expect(Number(screen.getByTestId("floor-label").getAttribute("x"))).toBe(Number(riser.getAttribute("cx")) - 6);
  expect(screen.getByTestId("floor-step-amount-2026-11-12")).toHaveTextContent("+$450");
  expect(screen.getByTestId("floor-label-name")).toHaveTextContent("Floor $500");
});

test("a phone stack drops below the lower plateau when the balance runs through it", () => {
  vi.stubGlobal("matchMedia", (query) => ({
    matches: query.includes("max-width"),
    media: query,
    addEventListener: () => {},
    removeEventListener: () => {},
  }));
  const original = HTMLElement.prototype.getBoundingClientRect;
  HTMLElement.prototype.getBoundingClientRect = function getBoundingClientRect() {
    return { width: 390, height: 240, top: 0, left: 0, bottom: 240, right: 390, x: 0, y: 0, toJSON() { return {}; } };
  };
  try {
    render(
      <CashFlowChart
        points={[
          { date: "2026-11-01", projected: "300.00" },
          { date: "2026-11-12", projected: "300.00" },
        ]}
        lowPoint={{ date: "2026-11-12", projected: "300.00" }}
        today="2026-11-01"
        floorLine={{
          steps: [{ date: "2026-11-12", applied: "500.00", floor: "550.00", solid: false }],
          points: [
            { date: "2026-11-01", floor: "50.00", solid: false },
            { date: "2026-11-12", floor: "550.00", solid: false },
          ],
        }}
      />,
    );
    const rise = screen.getByTestId("floor-run-2026-11-12").getAttribute("points").split(" ").slice(0, 2).map((pair) => Number(pair.split(",")[1]));
    const lowerY = Math.max(...rise);
    expect(Number(screen.getByTestId("floor-step-amount-2026-11-12").getAttribute("y"))).toBeGreaterThan(lowerY);
  } finally {
    HTMLElement.prototype.getBoundingClientRect = original;
    vi.unstubAllGlobals();
  }
});

test("a low on day one draws the date once and keeps the labels off the marker", () => {
  render(
    <CashFlowChart
      points={[
        { date: "2026-11-10", projected: "12.00" },
        { date: "2026-11-20", projected: "800.00" },
        { date: "2026-11-30", projected: "1200.00" },
      ]}
      lowPoint={{ date: "2026-11-10", projected: "12.00" }}
      today="2026-11-10"
      floorLine={{
        steps: [],
        points: [
          { date: "2026-11-10", floor: "12.00", solid: false },
          { date: "2026-11-20", floor: "12.00", solid: false },
          { date: "2026-11-30", floor: "12.00", solid: false },
        ],
      }}
    />,
  );
  const dates = [screen.queryByTestId("chart-x-start"), screen.queryByTestId("chart-x-dip"), screen.getByTestId("chart-x-end")]
    .filter(Boolean)
    .map((node) => node.textContent);
  expect(dates.filter((text) => text.includes("Nov 10"))).toHaveLength(1);
  expect(dates.some((text) => text.includes("11/10"))).toBe(false);
  const room = screen.getByTestId("room-to-spend-gap");
  const dip = screen.getByTestId("dip-beacon-core");
  const amount = screen.getByTestId("chart-y-min");
  expect(room).toHaveTextContent("Room to spend $0");
  expect(amount).toHaveTextContent("$12");
  expect(Number(room.getAttribute("y"))).toBeLessThan(Number(dip.getAttribute("cy")) - 14);
  const beacon = {
    left: Number(dip.getAttribute("cx")) - 14,
    right: Number(dip.getAttribute("cx")) + 14,
    top: Number(dip.getAttribute("cy")) - 14,
    bottom: Number(dip.getAttribute("cy")) + 14,
  };
  expect(boxesOverlap(labelBox(room), beacon)).toBe(false);
  expect(boxesOverlap(labelBox(room), labelBox(screen.getByTestId("chart-x-dip")))).toBe(false);
  expect(Number(amount.getAttribute("y"))).toBeLessThan(Number(dip.getAttribute("cy")) - 14);
});

test("at phone width a day-one room label stays left of the climb", () => {
  const original = HTMLElement.prototype.getBoundingClientRect;
  HTMLElement.prototype.getBoundingClientRect = function getBoundingClientRect() {
    return { width: 390, height: 240, top: 0, left: 0, bottom: 240, right: 390, x: 0, y: 0, toJSON() { return {}; } };
  };
  try {
    const points = Array.from({ length: 11 }, (_, index) => {
      const day = String(index + 1).padStart(2, "0");
      return {
        date: `2026-11-${day}`,
        projected: index < 2 ? "50.00" : "450.00",
      };
    });
    render(
      <CashFlowChart
        points={points}
        lowPoint={{ date: "2026-11-01", projected: "50.00" }}
        today="2026-11-01"
      />,
    );
    const room = screen.getByTestId("room-to-spend-gap");
    const dip = screen.getByTestId("dip-beacon-core");
    const chunks = [...room.querySelectorAll("tspan")].map((node) => node.textContent);
    const lines = chunks.length ? chunks : [room.textContent];
    const size = Number(room.getAttribute("font-size") || 12);
    const width = Math.max(...lines.map((line) => line.length * 7.2 * (size / 12)));
    const x = Number(room.getAttribute("x"));
    const anchor = room.getAttribute("text-anchor");
    const right = anchor === "end" ? x : anchor === "middle" ? x + width / 2 : x + width;
    const climbX = 48 + (2 / 10) * (390 - 96);
    expect(room.textContent).toMatch(/Room to spend/);
    expect(room.textContent).toMatch(/\$0/);
    expect(right).toBeLessThan(climbX - 4);
    expect(Number(room.getAttribute("y"))).toBeLessThan(Number(dip.getAttribute("cy")) - 14);
  } finally {
    HTMLElement.prototype.getBoundingClientRect = original;
  }
});

test("a mid-month low keeps the room label in the gap and the date separate from the ends", () => {
  render(
    <CashFlowChart
      points={[
        { date: "2026-11-01", projected: "2000.00" },
        { date: "2026-11-15", projected: "400.00" },
        { date: "2026-11-30", projected: "1800.00" },
      ]}
      lowPoint={{ date: "2026-11-15", projected: "400.00" }}
      today="2026-11-01"
    />,
  );
  expect(screen.getByTestId("chart-x-start")).toHaveTextContent("Nov 1");
  expect(screen.getByTestId("chart-x-dip")).toHaveTextContent("Nov 15");
  expect(screen.getByTestId("chart-x-end")).toHaveTextContent("Nov 30");
  const room = screen.getByTestId("room-to-spend-gap");
  const dip = screen.getByTestId("dip-beacon-core");
  expect(room).toHaveTextContent("Room to spend $350");
  expect(Number(room.getAttribute("y"))).toBeGreaterThan(Number(dip.getAttribute("cy")));
  expect(room).toHaveAttribute("text-anchor", "middle");
});

function addDays(iso, days) {
  const [year, month, day] = iso.split("-").map(Number);
  const date = new Date(Date.UTC(year, month - 1, day));
  date.setUTCDate(date.getUTCDate() + days);
  return date.toISOString().slice(0, 10);
}

function labelBox(node) {
  const x = Number(node.getAttribute("x"));
  const y = Number(node.getAttribute("y"));
  const anchor = node.getAttribute("text-anchor") || "start";
  const baseline = node.getAttribute("dominant-baseline");
  const size = Number(node.getAttribute("font-size") || 12);
  const text = node.textContent || "";
  const width = text.length * 7.2 * (size / 12);
  let left = x;
  if (anchor === "middle") {
    left = x - width / 2;
  } else if (anchor === "end") {
    left = x - width;
  }
  const top = baseline === "middle" ? y - size / 2 : y - size;
  const bottom = baseline === "middle" ? y + size / 2 : y + size * 0.25;
  return { left, right: left + width, top, bottom, text };
}

function boxesOverlap(a, b) {
  return a.left < b.right + 4 && a.right + 4 > b.left && a.top < b.bottom + 4 && a.bottom + 4 > b.top;
}

function withPlotWidth(width, draw) {
  const original = HTMLElement.prototype.getBoundingClientRect;
  HTMLElement.prototype.getBoundingClientRect = function getBoundingClientRect() {
    return { width, height: 240, top: 0, left: 0, bottom: 240, right: width, x: 0, y: 0, toJSON() { return {}; } };
  };
  try {
    return draw();
  } finally {
    HTMLElement.prototype.getBoundingClientRect = original;
  }
}

function descendingWindow(start, days, endAmount) {
  const points = Array.from({ length: days + 1 }, (_, index) => {
    const projected = 2500 + ((endAmount - 2500) * index) / days;
    return { date: addDays(start, index), projected: projected.toFixed(2) };
  });
  const floorLine = {
    steps: [],
    points: points.map((point) => ({ date: point.date, floor: "50.00", solid: false })),
  };
  return { points, floorLine, low: points[points.length - 1] };
}

test("a below-floor amount does not cover the opening date", () => {
  const { points, floorLine, low } = descendingWindow("2026-12-05", 30, -400.50);
  withPlotWidth(1440, () => {
    render(
      <CashFlowChart
        points={points}
        lowPoint={low}
        today="2026-12-05"
        floorLine={floorLine}
      />,
    );
  });
  const amount = labelBox(screen.getByTestId("chart-y-low"));
  const opening = labelBox(screen.getByTestId("chart-x-start"));
  expect(amount.text).toBe("-$400.50");
  expect(opening.text).toBe("Dec 5, 2026");
  expect(boxesOverlap(amount, opening)).toBe(false);
});

test("quarter ticks one day apart do not paint Mar 4 on top of Mar 5", () => {
  const days = 90;
  const points = Array.from({ length: days + 1 }, (_, index) => ({
    date: addDays("2026-12-05", index),
    projected: index === days - 1 ? "-100.00" : "400.00",
  }));
  const low = points[days - 1];
  for (const width of [1440, 390]) {
    let view;
    withPlotWidth(width, () => {
      view = render(<CashFlowChart points={points} lowPoint={low} today="2026-12-05" />);
    });
    const dip = labelBox(screen.getByTestId("chart-x-dip"));
    const end = screen.queryByTestId("chart-x-end");
    expect(dip.text).toMatch(/Mar 4, 2027/);
    if (end) {
      expect(boxesOverlap(dip, labelBox(end))).toBe(false);
      expect(`${dip.text}${end.textContent}`).not.toMatch(/Mar 4Mar 5/);
    }
    view.unmount();
  }
});

test("room to spend stays off the curve and the dip date at desktop and phone width", () => {
  const { points, floorLine, low } = descendingWindow("2026-12-05", 30, -400.50);
  for (const width of [1440, 390]) {
    let view;
    withPlotWidth(width, () => {
      if (width < 600) {
        vi.stubGlobal("matchMedia", (query) => ({
          matches: String(query).includes("max-width"),
          media: query,
          addEventListener: () => {},
          removeEventListener: () => {},
        }));
      }
      view = render(
        <CashFlowChart
          points={points}
          lowPoint={low}
          today="2026-12-05"
          floorLine={floorLine}
        />,
      );
    });
    const room = labelBox(screen.getByTestId("room-to-spend-gap"));
    const dipDate = labelBox(screen.getByTestId("chart-x-dip"));
    const core = screen.getByTestId("dip-beacon-core");
    const curve = {
      left: Number(core.getAttribute("cx")) - 14,
      right: Number(core.getAttribute("cx")) + 14,
      top: Number(core.getAttribute("cy")) - 14,
      bottom: Number(core.getAttribute("cy")) + 14,
    };
    expect(room.text).toMatch(/Room to spend \$0/);
    expect(dipDate.text).toMatch(/Jan 4, 2027/);
    expect(boxesOverlap(room, dipDate)).toBe(false);
    expect(boxesOverlap(room, curve)).toBe(false);
    view.unmount();
    vi.unstubAllGlobals();
  }
});

test("chart_drops_underlay_when_show_underlay_is_off", () => {
  render(
    <CashFlowChart
      points={[
        { date: "2027-01-01", projected: "22900.00" },
        { date: "2027-01-31", projected: "22900.00" },
      ]}
      leftover="760.00"
      showUnderlay={false}
    />,
  );
  expect(screen.queryByTestId("curve-underlay")).not.toBeInTheDocument();
});
