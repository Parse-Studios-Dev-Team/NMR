import { compareLedgerEntries, sortLedgerEntries } from "./ledgerSort.js";

const entries = [
  {
    id: 1,
    occurred_on: "2026-09-10",
    status: "cleared",
    amount: "-12.50",
    splits: [{ category: "Gas", amount: "12.50" }],
  },
  {
    id: 2,
    occurred_on: "2026-09-02",
    status: "planned",
    amount: "40.00",
    splits: [{ category: "Income", amount: "40.00" }],
  },
  {
    id: 3,
    occurred_on: "2026-09-02",
    status: "planned",
    amount: "-8.00",
    splits: [{ category: "Dining", amount: "8.00" }],
  },
];

test("date sort orders occurred_on both directions", () => {
  expect(sortLedgerEntries(entries, { column: "date", direction: "asc" }).map((row) => row.id)).toEqual([
    2, 3, 1,
  ]);
  expect(sortLedgerEntries(entries, { column: "date", direction: "desc" }).map((row) => row.id)).toEqual([
    1, 2, 3,
  ]);
});

test("status sort puts planned before cleared, then processing after planned", () => {
  const mixed = [
    { id: 10, occurred_on: "2026-08-01", status: "cleared", amount: "-1.00", splits: [] },
    { id: 11, occurred_on: "2026-09-26", status: "planned", amount: "-2.00", splits: [] },
    {
      id: 12,
      occurred_on: "2026-08-10",
      status: "planned",
      source: "import",
      import_key: "bank-checking-processing",
      posted_on: null,
      amount: "-3.00",
      splits: [],
    },
  ];
  expect(
    sortLedgerEntries(mixed, { column: "status", direction: "asc" }, "2026-09-02").map((row) => row.id),
  ).toEqual([11, 12, 10]);
  expect(
    sortLedgerEntries(mixed, { column: "status", direction: "desc" }, "2026-09-02").map((row) => row.id),
  ).toEqual([10, 12, 11]);
});

test("amount and category sorts are numeric and alphabetical", () => {
  expect(sortLedgerEntries(entries, { column: "amount", direction: "asc" }).map((row) => row.id)).toEqual([
    1, 3, 2,
  ]);
  expect(sortLedgerEntries(entries, { column: "category", direction: "asc" }).map((row) => row.id)).toEqual([
    3, 1, 2,
  ]);
});

test("payee sort orders alphabetically", () => {
  const named = [
    { id: 1, occurred_on: "2026-09-01", status: "cleared", amount: "-1.00", payee: "Wawa", splits: [] },
    { id: 2, occurred_on: "2026-09-02", status: "cleared", amount: "-2.00", payee: "Payroll", splits: [] },
    { id: 3, occurred_on: "2026-09-03", status: "cleared", amount: "-3.00", payee: "Verizon", splits: [] },
  ];
  expect(sortLedgerEntries(named, { column: "payee", direction: "asc" }).map((row) => row.id)).toEqual([2, 3, 1]);
});

test("compareLedgerEntries is stable for equal keys using id", () => {
  const left = { id: 4, occurred_on: "2026-09-02", status: "cleared", amount: "1.00", splits: [] };
  const right = { id: 5, occurred_on: "2026-09-02", status: "cleared", amount: "1.00", splits: [] };
  expect(compareLedgerEntries(left, right, { column: "date", direction: "asc" })).toBeLessThan(0);
});
