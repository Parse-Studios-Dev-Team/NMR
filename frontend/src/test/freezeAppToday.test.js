import { currentAsOf } from "../debtDisplay.js";
import { openMonthKey } from "../monthIssues.js";
import { todayIso } from "../projectionRange.js";
import { currentMonthKey } from "../selectedMonth.js";
import { freezeAppToday, monthEdgeCases, releaseAppToday } from "./freezeAppToday.js";

const septemberEdges = monthEdgeCases(2026, 9);

test.each(septemberEdges)(
  "app today sources follow one frozen clock on the $label of the month",
  ({ day }) => {
    freezeAppToday(2026, 9, day);
    try {
      const iso = `2026-09-${String(day).padStart(2, "0")}`;
      expect(todayIso()).toBe(iso);
      expect(currentMonthKey()).toBe("2026-09");
      expect(openMonthKey()).toBe("2026-09");
      expect(currentAsOf().getFullYear()).toBe(2026);
      expect(currentAsOf().getMonth()).toBe(8);
      expect(currentAsOf().getDate()).toBe(day);
    } finally {
      releaseAppToday();
    }
  },
);
