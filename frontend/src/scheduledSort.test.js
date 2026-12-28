import { sortScheduledTemplates } from "./scheduledSort.js";

const templates = [
  {
    id: 1,
    payee: "YouTube Premium",
    amount: "-35.00",
    cadence: "monthly",
    category: "Subscriptions",
    active: true,
    next_date: "2026-09-08",
  },
  {
    id: 2,
    payee: "ACME PAYROLL",
    amount: "1800.00",
    cadence: "every_2_weeks",
    category: "Income",
    active: true,
    next_date: "2026-09-15",
  },
  {
    id: 3,
    payee: "Device Plan North",
    amount: "-10.00",
    cadence: "monthly",
    category: "Subscriptions",
    active: true,
    next_date: "2026-09-23",
  },
];

test("scheduled date sort orders by next occurrence", () => {
  expect(
    sortScheduledTemplates(templates, { column: "date", direction: "asc" }, "2026-09-05").map((row) => row.id),
  ).toEqual([1, 2, 3]);
  expect(
    sortScheduledTemplates(templates, { column: "date", direction: "desc" }, "2026-09-05").map((row) => row.id),
  ).toEqual([3, 2, 1]);
});

test("scheduled payee sort orders alphabetically", () => {
  expect(sortScheduledTemplates(templates, { column: "payee", direction: "asc" }).map((row) => row.id)).toEqual([
    2, 3, 1,
  ]);
});
