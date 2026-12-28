import { vi } from "vitest";

/**
 * Pin the clock every app "today" reads: `new Date()` with no arguments.
 * `todayIso`, `currentMonthKey`, and `currentAsOf` all go through that.
 * Only `Date` is faked, so user-event and `findBy` keep real timers.
 */
export function freezeAppToday(year, month, day) {
  const now = new Date(year, month - 1, day, 12, 0, 0);
  vi.useFakeTimers({ toFake: ["Date"], now });
  return now;
}

export function releaseAppToday() {
  vi.useRealTimers();
}

export function lastDayOfMonth(year, month) {
  return new Date(Date.UTC(year, month, 0)).getUTCDate();
}

/** 1st, 2nd, and last day of a month (NMR-257 month-edge class). */
export function monthEdgeCases(year, month) {
  return [
    { label: "1st", day: 1 },
    { label: "2nd", day: 2 },
    { label: "last day", day: lastDayOfMonth(year, month) },
  ];
}
