import {
  isFixedOrScheduled,
  leftInEnvelopeColumns,
  remainingBarPercent,
} from "./spentByEnvelope.js";

const sampleBudget = [
  { category: "Groceries", assigned: "400.00", remaining: "40.00", spent: "360.00", spent_cleared: "360.00" },
  { category: "Nicotine", assigned: "100.00", remaining: "60.00", spent: "40.00", spent_cleared: "40.00" },
  { category: "Personal", assigned: "500.00", remaining: "80.00", spent: "420.00", spent_cleared: "420.00" },
  { category: "Dining", assigned: "200.00", remaining: "150.00", spent: "50.00", spent_cleared: "50.00" },
  { category: "ATM", assigned: "400.00", remaining: "200.00", spent: "200.00", spent_cleared: "200.00" },
  { category: "Vehicle", assigned: "300.00", remaining: "250.00", spent: "50.00", spent_cleared: "50.00" },
  { category: "Housing", assigned: "2000.00", remaining: "0.00", spent: "2000.00", spent_cleared: "2000.00" },
  { category: "Healthcare", assigned: "200.00", remaining: "100.00", spent: "100.00", spent_cleared: "100.00" },
  { category: "Utilities", assigned: "600.00", remaining: "200.00", spent: "400.00", spent_cleared: "400.00" },
];

test("left columns use remaining not share-of-spend and sort tightest first", () => {
  const columns = leftInEnvelopeColumns(sampleBudget);
  expect(columns.total).toBeCloseTo(1080);
  expect(columns.discretionary.map((row) => row.category)).toEqual([
    "Groceries",
    "Nicotine",
    "Personal",
    "Dining",
    "ATM",
    "Vehicle",
  ]);
  expect(columns.fixed.map((row) => row.category)).toEqual([
    "Housing",
    "Healthcare",
    "Utilities",
  ]);
  expect(columns.discretionary[0]).toMatchObject({
    category: "Groceries",
    remaining: 40,
    assigned: 400,
  });
  expect(columns.fixed[0]).toMatchObject({
    category: "Housing",
    remaining: 0,
    assigned: 2000,
  });
});

test("zero remaining funded envelopes stay first as fully assigned", () => {
  const columns = leftInEnvelopeColumns([
    { category: "Dining", assigned: "80.00", remaining: "50.00" },
    { category: "Rent", assigned: "2100.00", remaining: "0.00", spent_cleared: "0.00", spent_planned: "2100.00" },
    { category: "Buffer", assigned: "0.00", remaining: "0.00" },
  ]);
  expect(columns.total).toBeCloseTo(50);
  expect(columns.fixed).toEqual([{ category: "Rent", remaining: 0, assigned: 2100 }]);
  expect(columns.discretionary).toEqual([{ category: "Dining", remaining: 50, assigned: 80 }]);
});

test("unfunded empty envelopes are not left in envelopes", () => {
  expect(leftInEnvelopeColumns([])).toEqual({ discretionary: [], fixed: [], total: 0 });
  expect(
    leftInEnvelopeColumns([{ category: "Buffer", assigned: "0.00", remaining: "0.00" }]),
  ).toEqual({ discretionary: [], fixed: [], total: 0 });
});

test("overspent remaining is not left", () => {
  const columns = leftInEnvelopeColumns([
    { category: "Groceries", assigned: "200.00", remaining: "-20.00" },
    { category: "Dining", assigned: "80.00", remaining: "50.00" },
  ]);
  expect(columns.total).toBeCloseTo(50);
  expect(columns.discretionary.map((row) => row.category)).toEqual(["Dining"]);
});

test("bar is remaining over assigned so a high-spend grocery is thin", () => {
  expect(remainingBarPercent(40, 400)).toBeCloseTo((40 / 400) * 100);
  expect(remainingBarPercent(0, 2000)).toBe(0);
  expect(remainingBarPercent(250, 300)).toBeCloseTo((250 / 300) * 100);
  expect(remainingBarPercent(10, 0)).toBe(0);
});

test("share-of-spend would fill groceries; rem/assigned does not", () => {
  const groceriesSpend = 360;
  const vehicleSpend = 50;
  const discretionaryMaxSpend = groceriesSpend;
  expect((groceriesSpend / discretionaryMaxSpend) * 100).toBe(100);
  expect(remainingBarPercent(40, 400)).toBeLessThan(15);
  expect(remainingBarPercent(40, 400)).not.toBeCloseTo(
    (groceriesSpend / (groceriesSpend + vehicleSpend)) * 100,
  );
});

test("funded leftover with no cleared spend is still left", () => {
  const columns = leftInEnvelopeColumns([
    { category: "Buffer", assigned: "25.00", remaining: "25.00", spent: "0.00", spent_cleared: "0.00" },
  ]);
  expect(columns.total).toBe(25);
  expect(columns.discretionary).toEqual([{ category: "Buffer", remaining: 25, assigned: 25 }]);
});

test("explicit envelope flags win over the category name map", () => {
  expect(isFixedOrScheduled({ category: "Groceries", kind: "fixed" })).toBe(true);
  expect(isFixedOrScheduled({ category: "Groceries", kind: "scheduled" })).toBe(true);
  expect(isFixedOrScheduled({ category: "Housing", kind: "discretionary" })).toBe(false);
  expect(isFixedOrScheduled({ category: "Dining", scheduled: true })).toBe(true);
  expect(isFixedOrScheduled({ category: "Dining", fixed: true })).toBe(true);
});

test("bill and scheduled names are fixed; groceries-style names stay discretionary", () => {
  expect(isFixedOrScheduled({ category: "Housing" })).toBe(true);
  expect(isFixedOrScheduled({ category: "Utilities" })).toBe(true);
  expect(isFixedOrScheduled({ category: "Healthcare" })).toBe(true);
  expect(isFixedOrScheduled({ category: "Insurance" })).toBe(true);
  expect(isFixedOrScheduled({ category: "Groceries" })).toBe(false);
  expect(isFixedOrScheduled({ category: "Personal" })).toBe(false);
  expect(isFixedOrScheduled({ category: "ATM" })).toBe(false);
  expect(isFixedOrScheduled({ category: "Dining" })).toBe(false);
  expect(isFixedOrScheduled({ category: "Vehicle" })).toBe(false);
});
