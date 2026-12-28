import { hasMonthFlow, monthFlowChipLabel, monthFlowRows, monthFlowWalkCents } from "./monthFlow.js";

test("hasMonthFlow requires a snapshot income field", () => {
  expect(hasMonthFlow(undefined)).toBe(false);
  expect(hasMonthFlow({ ready_to_assign: "10.00" })).toBe(false);
  expect(hasMonthFlow({ month_income: "0.00" })).toBe(true);
});

test("income chip prefers Cleared when any income has posted", () => {
  expect(monthFlowChipLabel("income", "cleared")).toBe("Cleared");
  expect(monthFlowChipLabel("income", "mixed")).toBe("Cleared");
  expect(monthFlowChipLabel("income", "planned")).toBe("Planned");
});

test("expense chip shows Planned for a planned or mixed bucket", () => {
  expect(monthFlowChipLabel("expense", "planned")).toBe("Planned");
  expect(monthFlowChipLabel("expense", "mixed")).toBe("Planned");
  expect(monthFlowChipLabel("expense", "cleared")).toBe("Cleared");
});

test("closed month rows sum exactly to to next month", () => {
  const rows = monthFlowRows({
    income: "10157.70",
    incomeCleared: "10157.70",
    incomePlanned: "0.00",
    fromLastMonth: "1531.72",
    expenses: "9951.77",
    expenseCleared: "9951.77",
    expensePlanned: "0.00",
    net: "205.93",
    toNextMonth: "1432.84",
    incomeStatus: "cleared",
    expenseStatus: "cleared",
    adjustments: [
      { key: "transfers", label: "Transfers", amount: "287.58", direction: "out", chip: "Cleared" },
      { key: "uncategorized", label: "Uncategorized", amount: "17.23", direction: "out", chip: "Cleared" },
    ],
  });

  expect(rows.map((row) => row.label)).toEqual([
    "Income",
    "From last month",
    "Expenses",
    "Net",
    "Transfers",
    "Uncategorized",
    "To next month",
  ]);
  expect(rows.find((row) => row.id === "from-last-month").chip).toBe("Cash");
  expect(monthFlowWalkCents(rows)).toBe(143284);
  expect(rows.find((row) => row.id === "to-next-month").amount).toBe("1432.84");
});

test("live month cleared and planned rows still sum to to next month", () => {
  const rows = monthFlowRows({
    income: "625.00",
    incomeCleared: "500.00",
    incomePlanned: "125.00",
    fromLastMonth: "1000.00",
    expenses: "110.00",
    expenseCleared: "80.00",
    expensePlanned: "30.00",
    net: "515.00",
    toNextMonth: "1393.00",
    incomeStatus: "mixed",
    expenseStatus: "mixed",
    adjustments: [
      { key: "transfers", label: "Transfers", amount: "60.00", direction: "out", chip: "Cleared" },
      {
        key: "uncategorized",
        label: "Uncategorized",
        amount: "17.00",
        direction: "out",
        chip: "Cleared and planned",
      },
      { key: "planned_debt", label: "Planned debt", amount: "45.00", direction: "out", chip: "Planned" },
    ],
  });

  expect(rows.filter((row) => row.label === "Income").map((row) => [row.chip, row.amount])).toEqual([
    ["Cleared", "500.00"],
    ["Planned", "125.00"],
  ]);
  expect(rows.filter((row) => row.label === "Expenses").map((row) => [row.chip, row.amount])).toEqual([
    ["Cleared", "80.00"],
    ["Planned", "30.00"],
  ]);
  expect(rows.map((row) => row.label)).toEqual([
    "Income",
    "Income",
    "From last month",
    "Expenses",
    "Expenses",
    "Net",
    "Transfers",
    "Uncategorized",
    "Planned debt",
    "To next month",
  ]);
  expect(monthFlowWalkCents(rows)).toBe(139300);
});
