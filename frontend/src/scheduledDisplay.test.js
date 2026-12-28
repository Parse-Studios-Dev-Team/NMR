import { addUtcDays } from "./projectionRange.js";
import {
  filterScheduled,
  formatOccurrenceDates,
  formatScheduleSubtitle,
  formatSignedAmount,
  historicalScheduled,
  isArchivedScheduled,
  nextScheduleDate,
  scheduledDrawerHelperText,
  scheduledDrawerSubtitle,
  scheduledEmptyHint,
  scheduledMeta,
  scheduledStatusLabel,
} from "./scheduledDisplay.js";

test("formatSignedAmount writes two decimals without a dollar prefix", () => {
  expect(formatSignedAmount("-10")).toBe("-10.00");
  expect(formatSignedAmount("-2100.00")).toBe("-2100.00");
  expect(formatSignedAmount("1454.6")).toBe("1454.60");
  expect(formatSignedAmount("")).toBe("");
});

test("monthly subtitle uses the stored next date when it is still upcoming", () => {
  expect(
    formatScheduleSubtitle(
      { cadence: "monthly", next_date: "2026-09-01", day_of_month: 1 },
      "2026-08-15",
    ),
  ).toBe("Monthly · next Sep 1");
});

test("monthly without next_date uses day_of_month after today", () => {
  expect(
    formatScheduleSubtitle({ cadence: "monthly", day_of_month: 3 }, "2026-09-03"),
  ).toBe("Monthly · next Oct 3");
});

test("weekly walks forward from the anchor", () => {
  expect(
    formatScheduleSubtitle({ cadence: "weekly", next_date: "2026-08-20" }, "2026-09-03"),
  ).toBe("Weekly · next Sep 3");
  expect(nextScheduleDate({ cadence: "weekly", next_date: "2026-08-20" }, "2026-09-03")).toBe(
    "2026-09-03",
  );
});

test("every 2 weeks label and step", () => {
  expect(
    formatScheduleSubtitle(
      { cadence: "every_2_weeks", next_date: "2026-09-01" },
      "2026-09-03",
    ),
  ).toBe("Every 2 weeks · next Sep 15");
  expect(addUtcDays("2026-09-01", 14)).toBe("2026-09-15");
});

test("occurrence dates come from planned ledger rows not a client formula", () => {
  expect(
    formatOccurrenceDates([
      { occurred_on: "2026-09-03", status: "planned" },
      { occurred_on: "2026-10-03", status: "planned" },
    ]),
  ).toBe("Sep 3, Oct 3");
  expect(formatOccurrenceDates([])).toBe("");
  expect(formatOccurrenceDates(undefined)).toBe("");
});

test("scheduled drawer subtitle is account name times monthly", () => {
  expect(scheduledDrawerSubtitle("Personal Checking")).toBe("Personal Checking · monthly");
  expect(scheduledDrawerSubtitle("Checking")).toBe("Checking · monthly");
});

test("scheduled drawer helper is write-only when rows exist", () => {
  expect(scheduledDrawerHelperText(true, true)).toBe(
    "Toggle = on/off. Delete moves a schedule to Historical · cleared history stays.",
  );
  expect(scheduledDrawerHelperText(false, true)).toBeUndefined();
  expect(scheduledDrawerHelperText(true, false)).toBeUndefined();
  expect(scheduledDrawerHelperText(false, false)).toBeUndefined();
});

test("scheduled empty hint drops add and flip wording for viewers", () => {
  expect(scheduledEmptyHint(true)).toMatch(/add a monthly template/i);
  expect(scheduledEmptyHint(true)).toMatch(/ready to flip/i);
  expect(scheduledEmptyHint(false)).not.toMatch(/add a monthly template/i);
  expect(scheduledEmptyHint(false)).not.toMatch(/ready to flip/i);
  expect(scheduledEmptyHint(false)).not.toMatch(/toggle|delete|trim|you can return/i);
});

test("scheduled meta is cadence and category without active", () => {
  expect(scheduledMeta({ cadence: "monthly", category: "Subscriptions" })).toBe(
    "Monthly · Subscriptions",
  );
  expect(scheduledMeta({ cadence: "monthly" })).toBe("Monthly");
});

test("active status is next upcoming occurrence or computed date", () => {
  expect(
    scheduledStatusLabel(
      {
        active: true,
        cadence: "monthly",
        next_date: "2026-09-03",
        occurrences: [
          { occurred_on: "2026-09-03", status: "planned" },
          { occurred_on: "2026-10-03", status: "planned" },
        ],
      },
      "2026-09-04",
    ),
  ).toBe("Next Oct 3");
  expect(
    scheduledStatusLabel(
      { active: true, cadence: "monthly", next_date: "2026-09-18", day_of_month: 18 },
      "2026-09-04",
    ),
  ).toBe("Next Sep 18");
});

test("paused status is Paused even when planned dates remain", () => {
  expect(
    scheduledStatusLabel(
      {
        active: false,
        cadence: "monthly",
        next_date: "2026-09-18",
        occurrences: [{ occurred_on: "2026-09-18", status: "planned" }],
      },
      "2026-09-04",
    ),
  ).toBe("Paused");
});

test("archived status is Historical", () => {
  expect(
    scheduledStatusLabel({
      active: false,
      archived_at: "2026-09-05T16:00:00.000Z",
      cadence: "monthly",
    }),
  ).toBe("Historical");
});

test("filterScheduled excludes archived and historicalScheduled collects them", () => {
  const rows = [
    { id: 1, active: true, payee: "ExpressVPN" },
    { id: 2, active: false, payee: "Spotify (old V1)" },
    { id: 3, active: false, payee: "Netflix", archived_at: "2026-09-05T16:00:00.000Z" },
  ];
  expect(filterScheduled(rows, "all").map((row) => row.id)).toEqual([1, 2]);
  expect(historicalScheduled(rows).map((row) => row.id)).toEqual([3]);
  expect(isArchivedScheduled(rows[2])).toBe(true);
});

test("filterScheduled keeps all then splits active and paused", () => {
  const rows = [
    { id: 1, active: true, payee: "ExpressVPN" },
    { id: 2, active: false, payee: "Spotify (old V1)" },
    { id: 3, active: true, payee: "Apple Card" },
  ];
  expect(filterScheduled(rows, "all").map((row) => row.id)).toEqual([1, 2, 3]);
  expect(filterScheduled(rows, "active").map((row) => row.id)).toEqual([1, 3]);
  expect(filterScheduled(rows, "paused").map((row) => row.id)).toEqual([2]);
});
