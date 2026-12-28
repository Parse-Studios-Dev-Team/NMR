import {
  HORIZONS,
  buildRunwaySeries,
  calculateDebtPayoff,
  formatAxisTick,
  formatCashFloor,
  formatExactMoney,
  formatWholeMoney,
  niceYAxis,
  splitMoneyParts,
  wiScenarioKey,
} from "./runwayMath.js";

test("horizons match the six Zero-Chrome ranges from 14D to 1Y", () => {
  expect(HORIZONS.map((h) => [h.days, h.label])).toEqual([
    [14, "14D"],
    [30, "30D"],
    [60, "60D"],
    [90, "90D"],
    [182, "6M"],
    [365, "1Y"],
  ]);
});

test("buildRunwaySeries anchors next payday to real payroll and counts both recurring and non-recurring planned outflows before payday", () => {
  const today = "2026-12-21";
  const points = Array.from({ length: 15 }, (_, d) => {
    const dt = new Date(Date.UTC(2026, 11, 21 + d)).toISOString().slice(0, 10);
    let bal = 4321.09;
    if (d >= 2) bal -= 142.18;
    if (d >= 5) bal -= 128.0;
    if (d >= 10) bal -= 1450.0;
    if (d >= 11) bal += 2450.0;
    return { date: dt, projected: bal.toFixed(2) };
  });

  const upcoming = [
    { id: 1, date: "2026-12-23", payee: "Electric Co", amount: "-142.18", status: "planned", scheduled_id: 10, category: "Utilities" },
    // Non-recurring planned ledger outflow (scheduled_id: null) MUST count in billsBeforePayday (NMR-UI-032)
    { id: 2, date: "2026-12-26", payee: "Car Insurance", amount: "-128.00", status: "planned", scheduled_id: null, category: "Insurance" },
    // Non-payroll planned inflow MUST NOT become nextPayday (NMR-UI-029)
    { id: 3, date: "2026-12-28", payee: "Store Refund", amount: "45.00", status: "planned", scheduled_id: null, category: "Personal" },
    { id: 4, date: "2026-12-31", payee: "Landlord", amount: "-1450.00", status: "planned", scheduled_id: 11, category: "Housing" },
    { id: 5, date: "2027-01-01", payee: "Payroll", amount: "2450.00", status: "planned", scheduled_id: 12, category: "Income" },
  ];

  const result = buildRunwaySeries({
    points,
    upcoming,
    projectedOccurrences: [],
    today,
    horizonDays: 14,
    available: 4321.09,
    paydayDates: ["2027-01-01"],
    floor: 100,
    whatIfScenarios: [],
    whatIfDraft: null,
    previewPaidIds: new Set(),
  });

  expect(result.nextPayday).toBe("2027-01-01");
  expect(result.paydayDayIndex).toBe(11);
  expect(result.billsBeforePayday.map((b) => b.payee)).toEqual([
    "Electric Co",
    "Car Insurance",
    "Landlord",
  ]);
  expect(result.billsBeforePaydayTotal).toBeCloseTo(142.18 + 128 + 1450, 2);
  expect(result.prePaydayLow.date).toBe("2026-12-31");
  expect(result.prePaydayLow.bal).toBeCloseTo(2600.91, 2);
  expect(result.safeToSpend).toBeCloseTo(2500.91, 2);
  expect(result.state).toBe("ok");
});

test("non-payroll inflows like Housemate Rent Split or Reimbursement never get tagged isPayday even under Income category (NMR-UI-029)", () => {
  const today = "2026-12-21";
  const points = Array.from({ length: 15 }, (_, d) => {
    const dt = new Date(Date.UTC(2026, 11, 21 + d)).toISOString().slice(0, 10);
    let bal = 400;
    if (d >= 3) bal += 850;
    if (d >= 5) bal += 150;
    if (d >= 11) bal += 2650;
    return { date: dt, projected: bal.toFixed(2) };
  });

  const upcoming = [
    { id: 10, date: "2026-12-24", payee: "Housemate Rent Split", amount: "850.00", status: "planned", scheduled_id: 20, category: "Income" },
    { id: 11, date: "2026-12-26", payee: "Expense Reimbursement", amount: "150.00", status: "planned", scheduled_id: null, category: "Income" },
    { id: 12, date: "2027-01-01", payee: "Acme Payroll", amount: "2650.00", status: "planned", scheduled_id: 21, category: "Income", income_type: "payroll" },
    // Same-day non-payroll inflow should not inflate paydayIncome
    { id: 13, date: "2027-01-01", payee: "Store Refund", amount: "45.00", status: "planned", scheduled_id: null, category: "Personal" },
  ];

  const result = buildRunwaySeries({
    points,
    upcoming,
    projectedOccurrences: [],
    today,
    horizonDays: 14,
    available: 400,
    paydayDates: ["2027-01-01"],
    floor: 100,
  });

  expect(result.nextPayday).toBe("2027-01-01");
  expect(result.allPaydays).toEqual(["2027-01-01"]);
  expect(result.series[3].isPayday).toBe(false);
  expect(result.series[3].income).toBeCloseTo(850, 2);
  expect(result.series[5].isPayday).toBe(false);
  expect(result.series[11].isPayday).toBe(true);
  expect(result.series[11].paydayIncome).toBeCloseTo(2650, 2);
  expect(result.nextPaydayAmount).toBeCloseTo(2650, 2);
});

test("utilities reimbursements in memo or payee never get tagged isPayday (NMR-UI-041)", () => {
  const today = "2026-12-21";
  const points = Array.from({ length: 15 }, (_, d) => {
    const dt = new Date(Date.UTC(2026, 11, 21 + d)).toISOString().slice(0, 10);
    let bal = 400;
    if (d >= 11) bal += 180;
    if (d >= 12) bal += 2650;
    return { date: dt, projected: bal.toFixed(2) };
  });
  const upcoming = [
    { id: 21, date: "2027-01-01", payee: "Alex", memo: "January utilities share", amount: "180.00", status: "planned", category: "Income" },
    { id: 22, date: "2027-01-02", payee: "Acme Payroll", amount: "2650.00", status: "planned", category: "Income", income_type: "payroll" },
  ];
  const result = buildRunwaySeries({
    points,
    upcoming,
    projectedOccurrences: [],
    today,
    horizonDays: 14,
    available: 400,
    paydayDates: [],
    floor: 100,
  });
  expect(result.series[11].isPayday).toBe(false);
  expect(result.series[12].isPayday).toBe(true);
});

test("What-If live preview does not double-count a committed scenario and adjusts baseline vs simulated waves", () => {
  const today = "2026-12-21";
  const points = Array.from({ length: 15 }, (_, d) => ({
    date: new Date(Date.UTC(2026, 11, 21 + d)).toISOString().slice(0, 10),
    projected: (2000 - d * 50).toFixed(2),
  }));
  const committed = { id: "w1", type: "purchase", amt: 300, day: 2, who: "Hardware Store" };
  const duplicateDraft = { id: "draft", type: "purchase", amt: 300, day: 2, who: "Hardware Store" };

  expect(wiScenarioKey(committed)).toBe(wiScenarioKey(duplicateDraft));

  const res = buildRunwaySeries({
    points,
    upcoming: [],
    projectedOccurrences: [],
    today,
    horizonDays: 14,
    available: 2000,
    paydayDates: ["2027-01-01"],
    floor: 100,
    whatIfScenarios: [committed],
    whatIfDraft: duplicateDraft,
    committedKey: wiScenarioKey(committed),
    previewPaidIds: new Set(),
  });

  // Only applied once (-300), not twice (-600)
  expect(res.baselineSeries[5].bal - res.series[5].bal).toBeCloseTo(300, 2);
});

test("Move a Bill What-If shifts bill outflow from original due day to target day", () => {
  const today = "2026-12-21";
  const points = Array.from({ length: 15 }, (_, d) => ({
    date: new Date(Date.UTC(2026, 11, 21 + d)).toISOString().slice(0, 10),
    projected: (d >= 5 ? 1000 : 1500).toFixed(2),
  }));
  const upcoming = [
    { id: 42, date: "2026-12-26", payee: "Utility Co", amount: "-500.00", status: "planned", scheduled_id: 9 },
  ];

  const movedLater = buildRunwaySeries({
    points,
    upcoming,
    projectedOccurrences: [],
    today,
    horizonDays: 14,
    available: 1500,
    paydayDates: ["2027-01-01"],
    floor: 100,
    whatIfScenarios: [{ id: "w1", type: "bill", billId: "up-42", mode: "shift", shift: 3 }],
    whatIfDraft: null,
    previewPaidIds: new Set(),
  });

  // Day 5 has +500 restored; day 8 has -500 applied
  expect(movedLater.series[5].bal).toBeCloseTo(1500, 2);
  expect(movedLater.series[7].bal).toBeCloseTo(1500, 2);
  expect(movedLater.series[8].bal).toBeCloseTo(1000, 2);
});

test("horizonLow tracks the lowest balance across longer horizons (6M/1Y) separately from pre-payday low (NMR-UI-031)", () => {
  const today = "2026-12-21";
  const points = Array.from({ length: 183 }, (_, d) => ({
    date: new Date(Date.UTC(2026, 11, 21 + d)).toISOString().slice(0, 10),
    projected: (d === 90 ? 50 : d === 5 ? 1200 : 2000).toFixed(2),
  }));

  const res = buildRunwaySeries({
    points,
    upcoming: [],
    projectedOccurrences: [],
    today,
    horizonDays: 182,
    available: 2000,
    paydayDates: ["2027-01-01"],
    floor: 100,
    whatIfScenarios: [],
    whatIfDraft: null,
    previewPaidIds: new Set(),
  });

  expect(res.prePaydayLow.bal).toBeCloseTo(1200, 2);
  expect(res.horizonLow.bal).toBeCloseTo(50, 2);
  expect(res.horizonLow.d).toBe(90);
});

test("niceYAxis always includes zero and produces clean round dollar increments", () => {
  const axis = niceYAxis(2047, 4280, false);
  expect(axis.min).toBeLessThanOrEqual(0);
  expect(axis.ticks.every((t) => t !== 0)).toBe(true); // $0 rendered separately as baseline
  expect(axis.step).toBeGreaterThan(0);
  expect(axis.ticks.some((t) => t >= 2000)).toBe(true);

  const negativeAxis = niceYAxis(-420, 1800, false);
  expect(negativeAxis.min).toBeLessThan(-420);
});

test("calculateDebtPayoff computes avalanche payoff months and savings from extra monthly payment", () => {
  const debts = [
    { id: 1, name: "Harbor Card", current_balance: "2000.00", apr: "21.99", minimum_payment: "60.00" },
    { id: 2, name: "Auto Loan", current_balance: "6000.00", apr: "6.49", minimum_payment: "200.00" },
  ];
  const base = calculateDebtPayoff(debts, 0, "avalanche");
  const faster = calculateDebtPayoff(debts, 200, "avalanche");
  expect(base.months).toBeGreaterThan(faster.months);
  expect(faster.monthsSaved).toBe(base.months - faster.months);
  expect(faster.paidMonthById[1]).toBeLessThan(faster.paidMonthById[2]);
});

test("safe to spend stays honest when a bill after the chart horizon goes negative before payday", () => {
  const today = "2026-12-21";
  const points = Array.from({ length: 25 }, (_, d) => {
    const dt = new Date(Date.UTC(2026, 11, 21 + d)).toISOString().slice(0, 10);
    let bal = 800;
    if (d >= 16) bal -= 1200;
    if (d >= 20) bal += 2500;
    return { date: dt, projected: bal.toFixed(2) };
  });
  const upcoming = [
    { id: 1, date: "2027-01-06", payee: "Harbor Rent", amount: "-1200.00", status: "planned", scheduled_id: 11, category: "Housing" },
    { id: 2, date: "2027-01-10", payee: "Acme Payroll", amount: "2500.00", status: "planned", scheduled_id: 12, category: "Income", income_type: "payroll" },
  ];

  const result = buildRunwaySeries({
    points,
    upcoming,
    projectedOccurrences: [],
    today,
    horizonDays: 14,
    available: 800,
    paydayDates: ["2027-01-10"],
    floor: 100,
  });

  expect(result.nextPayday).toBe("2027-01-10");
  expect(result.paydayDayIndex).toBe(20);
  expect(result.prePaydayLow.date).toBe("2027-01-06");
  expect(result.prePaydayLow.bal).toBeCloseTo(-400, 2);
  expect(result.safeToSpend).toBe(0);
  expect(result.state).toBe("below");
  expect(result.series).toHaveLength(15);
});

test("formatExactMoney always renders 2 decimal places and avoids negative zero", () => {
  expect(formatExactMoney(8.14)).toBe("$8.14");
  expect(formatExactMoney(0)).toBe("$0.00");
  expect(formatExactMoney(-0.001)).toBe("$0.00");
  expect(formatExactMoney(230.45)).toBe("$230.45");
  expect(formatExactMoney(2850.75)).toBe("$2,850.75");
  expect(formatExactMoney(12345.67)).toBe("$12,345.67");
  expect(formatExactMoney(-91.86)).toBe("\u2212$91.86");
  expect(formatExactMoney(null)).toBe("$0.00");
  expect(formatExactMoney(undefined)).toBe("—");
  expect(formatExactMoney(Number.NaN)).toBe("—");
  expect(formatWholeMoney(-0.001, 2)).toBe("$0.00");
});

test("formatCashFloor renders whole dollars unless the floor value is fractional", () => {
  expect(formatCashFloor(100)).toBe("$100");
  expect(formatCashFloor("100.00")).toBe("$100");
  expect(formatCashFloor(450)).toBe("$450");
  expect(formatCashFloor(0)).toBe("$0");
  expect(formatCashFloor(100.5)).toBe("$100.50");
  expect(formatCashFloor(125.75)).toBe("$125.75");
  expect(formatCashFloor(undefined)).toBe("—");
});

test("splitMoneyParts separates dollars from fractional cents without adding whitespace", () => {
  expect(splitMoneyParts("$12,345.67")).toEqual({ main: "$12,345", cents: ".67" });
  expect(splitMoneyParts("$0.00")).toEqual({ main: "$0", cents: ".00" });
  expect(splitMoneyParts("\u2212$8.14")).toEqual({ main: "\u2212$8", cents: ".14" });
  expect(splitMoneyParts("$100")).toEqual({ main: "$100", cents: "" });
  expect(splitMoneyParts("—")).toEqual({ main: "—", cents: "" });
});

test("formatAxisTick keeps Y-axis ticks compact without trailing .00", () => {
  expect(formatAxisTick(0)).toBe("$0");
  expect(formatAxisTick(500)).toBe("$500");
  expect(formatAxisTick(1000)).toBe("$1k");
  expect(formatAxisTick(2000)).toBe("$2k");
  expect(formatAxisTick(2500)).toBe("$2.5k");
  expect(formatAxisTick(-500)).toBe("\u2212$500");
});
