import {
  floorOnDate,
  floorRunDrawEnd,
  floorRuns,
  floorStepTooltip,
  placeFloorAmountLabel,
  placeLastRiserLabel,
  placeNarrowStepLabel,
  placeRoomLabel,
  stepAmountHiddenByScrub,
  stepAmountOnLeft,
  stepsInWindow,
} from "./floorLine.js";
import { roomToSpend } from "./leftoverCaptions.js";

const dates = ["2026-10-15", "2026-10-16", "2026-10-19", "2026-10-30"];

function line(steps, points) {
  return { steps, points };
}

test("tooltip uses the applied amount and the floor after the step", () => {
  expect(floorStepTooltip("500.00", "550.00")).toBe("+$500 floor transfer, floor now $550");
  expect(floorStepTooltip("450.00", "1500.00")).toBe("+$450 floor transfer, floor now $1,500");
  expect(floorStepTooltip("500.00", "1050.00")).toBe("+$500 floor transfer, floor now $1,050");
});

test("a phone room label sits under the dip and stays left of the last riser", () => {
  const placed = placeRoomLabel({
    narrow: true,
    dipX: 207.6,
    dipY: 100,
    floorY: 180,
    label: "Room to spend $816.02",
    lastRiserX: 268.4,
    plotLeft: 48,
  });
  expect(placed.anchor).toBe("middle");
  expect(placed.y).toBeGreaterThan(100);
  const half = ("Room to spend $816.02".length * 7.2) / 2;
  expect(placed.x + half).toBeLessThanOrEqual(268.4 - 6);
  expect(placed.x).toBeLessThan(207.6);
});

test("a low on the floor at the left edge moves the room label off the marker", () => {
  const placed = placeRoomLabel({
    narrow: false,
    dipX: 48,
    dipY: 200,
    floorY: 200,
    label: "Room to spend $0",
    lastRiserX: null,
    plotLeft: 48,
    plotRight: 592,
    plotTop: 16,
  });
  expect(placed.anchor).toBe("start");
  expect(placed.x).toBeGreaterThan(48 + 14);
  expect(placed.y).toBeLessThan(200 - 14);
});

test("a day-one room label stays above the low and left of a nearby climb", () => {
  const placed = placeRoomLabel({
    narrow: false,
    dipX: 48,
    dipY: 222,
    floorY: 222,
    label: "Room to spend $0",
    lastRiserX: null,
    plotLeft: 48,
    plotRight: 276,
    plotTop: 16,
    climbX: 154,
  });
  const lines = placed.lines || ["Room to spend $0"];
  const width = Math.max(...lines.map((line) => line.length * 7.2));
  const right = placed.anchor === "start" ? placed.x + width : placed.x + width / 2;
  expect(lines.join(" ")).toBe("Room to spend $0");
  expect(right).toBeLessThan(154 - 4);
  expect(placed.y).toBeLessThan(222 - 14);
});

test("a mid-chart low on the floor lifts the room label above the marker", () => {
  const placed = placeRoomLabel({
    narrow: false,
    dipX: 320,
    dipY: 140,
    floorY: 141,
    label: "Room to spend $0",
    lastRiserX: null,
    plotLeft: 48,
    plotRight: 592,
    plotTop: 16,
  });
  expect(placed.anchor).toBe("middle");
  expect(placed.x).toBe(320);
  expect(placed.y).toBeLessThan(140 - 14);
});

test("the floor amount moves off a beacon that sits on the floor at the left edge", () => {
  const placed = placeFloorAmountLabel({
    x: 4,
    y: 200,
    label: "$0.45",
    dipX: 48,
    dipY: 200,
  });
  expect(placed.x).toBe(4);
  expect(placed.y).toBeLessThan(200 - 14);
  expect(placeFloorAmountLabel({ x: 4, y: 80, label: "$50", dipX: 320, dipY: 180 }).y).toBe(80);
});

test("a wide room label stays centered in the gap at the dip", () => {
  expect(placeRoomLabel({
    narrow: false,
    dipX: 400,
    dipY: 80,
    floorY: 160,
    label: "Room to spend $816.02",
    lastRiserX: 900,
    plotLeft: 48,
  })).toEqual({ x: 400, y: 120, anchor: "middle" });
});

test("the last phone step amount sits left of its riser", () => {
  expect(stepAmountOnLeft({ narrow: true, isLast: true, x: 268, plotRight: 276 })).toBe(true);
  expect(stepAmountOnLeft({ narrow: false, isLast: true, x: 200, plotRight: 592 })).toBe(false);
});

test("a phone step amount hides when the scrub cursor is within 24px of the label", () => {
  const label = "+$500";
  expect(stepAmountHiddenByScrub({
    narrow: true, scrubX: 250, stepX: 268, onLeft: true, label,
  })).toBe(true);
  expect(stepAmountHiddenByScrub({
    narrow: true, scrubX: 80, stepX: 268, onLeft: true, label,
  })).toBe(false);
  expect(stepAmountHiddenByScrub({
    narrow: false, scrubX: 268, stepX: 268, onLeft: true, label,
  })).toBe(false);
});

test("the last riser label stacks the amount over the floor name, 6px left of that riser", () => {
  const placed = placeLastRiserLabel({
    riserX: 720,
    upperY: 80,
    lowerY: 140,
    amountLabel: "+$500",
    floorLabel: "Floor $1,050",
    narrow: false,
    balanceSamples: [{ x: 680, y: 110 }],
  });
  expect(placed.x).toBe(714);
  expect(placed.anchor).toBe("end");
  expect((placed.amountY + placed.floorY) / 2).toBe(110);
  expect(placed.amountY).toBeLessThan(placed.floorY);
  expect(placed.dropped).toBe(false);
});

test("at phone width a last-riser label that meets the balance drops below the lower plateau", () => {
  const placed = placeLastRiserLabel({
    riserX: 268,
    upperY: 90,
    lowerY: 150,
    amountLabel: "+$450",
    floorLabel: "Floor $1,500",
    narrow: true,
    balanceSamples: [{ x: 200, y: 120 }],
  });
  expect(placed.x).toBe(262);
  expect(placed.dropped).toBe(true);
  expect(placed.amountY).toBeGreaterThan(150);
  expect(placed.floorY).toBeGreaterThan(placed.amountY);
});

test("a phone step label ends 6px left of its riser and centers in that step's gap", () => {
  const placed = placeNarrowStepLabel({
    riserX: 162,
    upperY: 174,
    lowerY: 222,
    label: "+$500",
    balanceSamples: [{ x: 140, y: 40 }],
    obstacles: [{ left: 176, right: 262, top: 130, bottom: 160 }],
  });
  expect(placed.x).toBe(156);
  expect(placed.anchor).toBe("end");
  expect(placed.y).toBe(198);
  expect(placed.dropped).toBe(false);
});

test("a phone step label drops below its lower plateau when the balance or room label occupies the gap", () => {
  const throughBalance = placeNarrowStepLabel({
    riserX: 162,
    upperY: 174,
    lowerY: 222,
    label: "+$500",
    balanceSamples: [{ x: 140, y: 198 }],
  });
  expect(throughBalance.x).toBe(156);
  expect(throughBalance.dropped).toBe(true);
  expect(throughBalance.y).toBeGreaterThan(222);

  const throughRoom = placeNarrowStepLabel({
    riserX: 162,
    upperY: 174,
    lowerY: 222,
    label: "+$500",
    obstacles: [{ left: 90, right: 210, top: 186, bottom: 210 }],
  });
  expect(throughRoom.x).toBe(156);
  expect(throughRoom.y).toBeGreaterThan(222);
  const top = throughRoom.y - 12;
  const bottom = throughRoom.y + 2;
  const hitsRoom = top <= 210 && bottom >= 186;
  expect(hitsRoom).toBe(false);
});

test("a floor run is drawn through the next step so the riser meets the plateau", () => {
  const daily = ["2026-10-14", "2026-10-15", "2026-10-16", "2026-10-17"];
  const planned = line(
    [{ date: "2026-10-16", applied: "500.00", floor: "550.00", solid: false }],
    daily.map((date) => ({
      date,
      floor: date < "2026-10-16" ? "50.00" : "550.00",
      solid: false,
    })),
  );
  const runs = floorRuns(daily, planned);
  expect(runs.map((run) => run.from)).toEqual(["2026-10-14", "2026-10-16"]);
  expect(floorRunDrawEnd(runs[0], runs[1])).toBe(runs[1].start);
  expect(runs[0].end).toBe(1);
  expect(runs[1].start).toBe(2);
});

test("room on a date uses that date's floor, so a later step drops room by the transfer", () => {
  const floorLine = line(
    [],
    [
      { date: "2026-10-12", floor: "50.00", solid: false },
      { date: "2026-10-16", floor: "550.00", solid: false },
    ],
  );
  expect(roomToSpend("737.05", floorOnDate("2026-10-12", floorLine))).toBeCloseTo(687.05);
  expect(roomToSpend("737.05", floorOnDate("2026-10-16", floorLine))).toBeCloseTo(187.05);
});

test("a slid transfer is the only step, and a planned step is dashed until it is solid", () => {
  const planned = line(
    [{ date: "2026-10-19", applied: "500.00", floor: "550.00", solid: false }],
    [
      { date: "2026-10-15", floor: "50.00", solid: false },
      { date: "2026-10-16", floor: "50.00", solid: false },
      { date: "2026-10-19", floor: "550.00", solid: false },
      { date: "2026-10-30", floor: "550.00", solid: false },
    ],
  );
  expect(stepsInWindow(planned, dates).map((step) => step.date)).toEqual(["2026-10-19"]);
  const runs = floorRuns(dates, planned);
  expect(runs.find((run) => run.from === "2026-10-19").solid).toBe(false);
  const landed = line(
    [{ date: "2026-10-19", applied: "500.00", floor: "550.00", solid: true }],
    [
      { date: "2026-10-15", floor: "50.00", solid: false },
      { date: "2026-10-16", floor: "50.00", solid: false },
      { date: "2026-10-19", floor: "550.00", solid: true },
      { date: "2026-10-30", floor: "550.00", solid: true },
    ],
  );
  expect(floorRuns(dates, landed).find((run) => run.from === "2026-10-19").solid).toBe(true);
  expect(floorRuns(dates, landed).find((run) => run.from === "2026-10-15").solid).toBe(false);
});
