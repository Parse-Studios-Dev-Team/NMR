import {
  addUtcDays,
  projectionAnchor,
  projectionToDate,
  projectionWindow,
  PROJECTION_RANGES,
  readRunwayRange,
  runwayWindow,
} from "./projectionRange.js";

test("projection ranges cover 3 days through a year", () => {
  expect(PROJECTION_RANGES.map((range) => range.id)).toEqual([
    "3d",
    "week",
    "2w",
    "month",
    "quarter",
    "year",
    "payday",
  ]);
  expect(projectionToDate("2026-09-02", "3d")).toBe("2026-09-05");
  expect(projectionToDate("2026-09-02", "week")).toBe("2026-09-09");
  expect(projectionToDate("2026-09-02", "2w")).toBe("2026-09-16");
  expect(projectionToDate("2026-09-02", "month")).toBe("2026-10-02");
  expect(projectionToDate("2026-09-02", "quarter")).toBe("2026-12-01");
  expect(projectionToDate("2026-09-02", "year")).toBe("2027-09-02");
});

test("forward window starts today and backward year is the last 365 days", () => {
  expect(projectionWindow("2026-09-02", "forward", "year")).toEqual({
    from: "2026-09-02",
    to: "2027-09-02",
  });
  expect(projectionWindow("2026-09-02", "backward", "year")).toEqual({
    from: "2025-09-02",
    to: "2026-09-02",
  });
  expect(projectionWindow("2026-09-02", "backward", "month")).toEqual({
    from: "2026-09-01",
    to: "2026-09-02",
  });
  expect(projectionWindow("2026-09-02", "backward", "quarter")).toEqual({
    from: "2026-07-01",
    to: "2026-09-02",
  });
  expect(projectionWindow("2026-09-02", "backward", "week")).toEqual({
    from: "2026-08-30",
    to: "2026-09-02",
  });
  expect(projectionWindow("2026-09-02", "backward", "2w")).toEqual({
    from: "2026-08-19",
    to: "2026-09-02",
  });
  expect(projectionWindow("2026-09-02", "backward", "3d")).toEqual({
    from: "2026-08-30",
    to: "2026-09-02",
  });
});

test("runway window follows the selected month and the chosen range", () => {
  expect(runwayWindow("2030-01-15", "2030-01", "month")).toEqual({
    from: "2030-01-15",
    to: "2030-02-14",
  });
  expect(runwayWindow("2030-01-15", "2030-01", "2w")).toEqual({
    from: "2030-01-15",
    to: "2030-01-29",
  });
  expect(runwayWindow("2030-01-15", "2030-01", "year")).toEqual({
    from: "2030-01-15",
    to: "2031-01-15",
  });
  expect(runwayWindow("2030-01-15", "2030-02", "year")).toEqual({
    from: "2030-02-01",
    to: "2031-01-15",
  });
  expect(readRunwayRange("year")).toBe("year");
  expect(readRunwayRange("nope")).toBe("month");
});

test("addUtcDays does not shift around local DST", () => {
  expect(addUtcDays("2026-03-08", 1)).toBe("2026-03-09");
});

test("projection anchor stays today in the open month and uses the selected month otherwise", () => {
  expect(projectionAnchor("2026-09-13", "2026-09")).toBe("2026-09-13");
  expect(projectionAnchor("2026-09-13", "2026-10")).toBe("2026-10-01");
  expect(projectionAnchor("2026-09-13", "2026-08")).toBe("2026-09-13");
  expect(projectionAnchor("2026-09-13", "2026-10", "backward")).toBe("2026-10-31");
  expect(projectionAnchor("2026-09-13", "2026-08", "backward")).toBe("2026-08-31");
  expect(projectionWindow(projectionAnchor("2026-09-13", "2026-10"), "forward", "month")).toEqual({
    from: "2026-10-01",
    to: "2026-10-31",
  });
});

test("forward year on a future month clamps to 365 days from today", () => {
  const today = "2026-10-01";
  const november = projectionAnchor(today, "2026-11", "forward");
  expect(projectionWindow(november, "forward", "year", today)).toEqual({
    from: "2026-11-01",
    to: "2027-10-01",
    clamped: true,
    outOfRange: false,
  });
  const decemberFromNovember = projectionWindow(
    projectionAnchor("2026-11-01", "2026-12", "forward"),
    "forward",
    "year",
    "2026-11-01",
  );
  expect(decemberFromNovember).toEqual({
    from: "2026-12-01",
    to: "2027-11-01",
    clamped: true,
    outOfRange: false,
  });
  expect(decemberFromNovember.to <= "2027-11-01").toBe(true);
  const tooFar = projectionWindow(
    projectionAnchor(today, "2027-11", "forward"),
    "forward",
    "year",
    today,
  );
  expect(tooFar.outOfRange).toBe(true);
  expect(tooFar.from > "2027-10-01").toBe(true);
});

test("forward on a closed month starts at today for every range", () => {
  const today = "2026-10-01";
  const closedMonth = "2026-09";
  const anchor = projectionAnchor(today, closedMonth, "forward");
  expect(anchor).toBe(today);
  expect(projectionWindow(anchor, "forward", "month")).toEqual({
    from: "2026-10-01",
    to: "2026-10-31",
  });
  expect(projectionWindow(anchor, "forward", "quarter")).toEqual({
    from: "2026-10-01",
    to: "2026-12-30",
  });
  expect(projectionWindow(anchor, "forward", "year")).toEqual({
    from: "2026-10-01",
    to: "2027-10-01",
  });
  expect(projectionAnchor(today, closedMonth, "backward")).toBe("2026-09-30");
});
