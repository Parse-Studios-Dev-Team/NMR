import { isProcessing } from "../ledgerStatus.js";
import {
  billGroups,
  lowestInWindow,
  bandKind,
  verdictBands,
  verdictFromWindow,
  windowPayday,
  billRows,
  monthActivity,
  monthPaydayDates,
  pastDueRows,
  viewedPayday,
  cashBalancePresentation,
  daysUntil,
  emptyHomeCopy,
  heroStatus,
  debtBalancePresentation,
  payPeriods,
  paydayDates,
  previousMonthKey,
  processingSummary,
  projectionProcessingEntries,
  pulseStatusWord,
  roomPresentation,
  booksMonthWindow,
  throughPaydayWindow,
  soFarFlow,
  rosterCounts,
  savedCashFloor,
  spendingMix,
  topUpcomingBills,
} from "./pulse.js";

test("pulse status word is the existing Short, Tight, or Calm label", () => {
  expect(pulseStatusWord("SHORT")).toBe("Short");
  expect(pulseStatusWord("TIGHT")).toBe("Tight");
  expect(pulseStatusWord("CALM")).toBe("Calm");
  expect(pulseStatusWord("OK")).toBeNull();
  expect(pulseStatusWord(null)).toBeNull();
  expect(pulseStatusWord("short")).toBeNull();
});

test("days until payday counts the gap and refuses a missing date", () => {
  expect(daysUntil("2030-06-07", "2030-06-11")).toBe(4);
  expect(daysUntil("2030-06-11", "2030-06-11")).toBe(0);
  expect(daysUntil("2030-06-07", null)).toBeNull();
});

test("a cash account with no ledger month has no imported balance", () => {
  expect(cashBalancePresentation({ first_ledger_month: null }, { available: "0.00" })).toEqual({
    imported: false,
    label: "Balance not imported",
    hint: "Import a statement to see balance",
  });
  expect(cashBalancePresentation({ first_ledger_month: "2026-10" }, { available: "40.00" }).imported).toBe(true);
  expect(cashBalancePresentation({ first_ledger_month: "2026-10" }, { available: "40.00" }).label).toBe("$40.00");
  expect(cashBalancePresentation({ first_ledger_month: null }, { available: "987.50" }).label).toBe("$987.50");
  expect(cashBalancePresentation({ first_ledger_month: "2026-10" }, { available: "0.00" }).label).toBe("$0.00");
});

test("a debt shows a stored balance and never a made-up zero", () => {
  expect(debtBalancePresentation({ current_balance: "0.00" })).toMatchObject({
    imported: false,
    label: "Balance not imported",
  });
  expect(debtBalancePresentation({ current_balance: "240.50" })).toMatchObject({
    imported: true,
    label: "$240.50",
  });
});

test("roster counts known balances and what is still not imported", () => {
  const counts = rosterCounts([
    { imported: true, kind: "checking" },
    { imported: false, kind: "credit_card" },
    { imported: false, kind: "credit_card" },
    { imported: false, kind: "loan" },
    { imported: false, kind: "loan" },
  ]);
  expect(counts).toEqual({ known: 1, total: 5, missing: 4, cards: 2, loans: 2 });
});

test("bills keep payday rows in this month and leave early next month out of the total", () => {
  const rows = billRows({
    today: "2030-06-07",
    upcoming: [
      { date: "2030-06-11", payee: "Acme Auto", amount: "-600.00", projected: "900.00", category: "Car", scheduled_id: 1, status: "planned" },
      { date: "2030-06-11", payee: "ACME PAYROLL", amount: "1800.00", projected: "1800.00" },
      { date: "2030-06-23", payee: "Acme Phone", amount: "-300.00", projected: "-180.25", category: "Phone", scheduled_id: 2, status: "planned" },
      { date: "2030-06-27", payee: "Acme Loan", amount: "0.00", projected: "10.00" },
      { date: "2030-07-01", payee: "Corner Pharmacy", amount: "-40.00", projected: "80.00", category: "Other", scheduled_id: 3, status: "planned" },
    ],
    scheduled: [
      { id: 3, payee: "Acme Card", amount: "-30.00", day_of_month: 3, cadence: "monthly", active: false },
    ],
  });

  expect(rows.map((row) => row.payee)).toEqual([
    "Acme Card",
    "Acme Auto",
    "Acme Phone",
    "Corner Pharmacy",
  ]);
  expect(rows.find((row) => row.payee === "Acme Card").skipped).toBe(true);
  expect(rows.find((row) => row.payee === "Acme Phone").overdrawn).toBe(true);

  const groups = billGroups(rows, { today: "2030-06-07", nextPayday: "2030-06-11" });
  expect(groups.skipped.map((row) => row.payee)).toEqual(["Acme Card"]);
  expect(groups.later.map((row) => row.payee)).toEqual(["Acme Auto", "Acme Phone"]);
  expect(groups.early.map((row) => row.payee)).toEqual(["Corner Pharmacy"]);
  expect(groups.monthTotal).toBeCloseTo(-900, 2);
  expect(groups.dueBeforePayday).toBe(0);
});

test("the current month leaves a cleared bill out and keeps the planned one", () => {
  const books = {
    month: "2030-06",
    today: "2030-06-07",
    history: [
      { id: 1, date: "2030-06-02", payee: "Acme Auto", amount: "-40.00", status: "cleared", projected: "80.00" },
    ],
    upcoming: [
      { id: 2, date: "2030-06-20", payee: "Acme Phone", amount: "-90.00", status: "planned", projected: "10.00", scheduled_id: 4 },
    ],
  };
  const activity = monthActivity(books);
  expect(activity.map((row) => row.payee)).toEqual(["Acme Phone"]);
  const rows = billRows({ upcoming: activity, scheduled: [], today: books.today });
  const groups = billGroups(rows, { today: books.today, nextPayday: "2030-06-28", month: books.month });
  expect(groups.later.map((row) => row.payee)).toEqual(["Acme Phone"]);
  expect(groups.monthTotal).toBeCloseTo(-90, 2);
  expect(groups.dueBeforePayday).toBeCloseTo(-90, 2);
});

test("repeat purchases on the same day stay separate when they have different ids", () => {
  const rows = monthActivity({
    month: "2030-06",
    today: "2030-06-07",
    history: [],
    upcoming: [
      { id: 8, date: "2030-06-20", payee: "Cedar Coffee", amount: "-4.00", scheduled_id: 8, status: "planned" },
      { id: 9, date: "2030-06-20", payee: "Cedar Coffee", amount: "-4.00", scheduled_id: 9, status: "planned" },
    ],
  });
  expect(rows.map((row) => row.id)).toEqual([8, 9]);
  const bills = billRows({ upcoming: rows, scheduled: [], today: "2030-06-07" });
  expect(bills.map((row) => row.payee)).toEqual(["Cedar Coffee", "Cedar Coffee"]);
});

test("top bills are the largest ones due before the following payday", () => {
  const rows = billRows({
    today: "2030-06-07",
    upcoming: [
      { date: "2030-06-11", payee: "Acme Auto", amount: "-600.00", projected: "100.00", scheduled_id: 1, status: "planned" },
      { date: "2030-06-11", payee: "Acme Insurance", amount: "-400.00", projected: "100.00", scheduled_id: 2, status: "planned" },
      { date: "2030-06-23", payee: "Acme Phone", amount: "-250.00", projected: "-10.00", scheduled_id: 3, status: "planned" },
      { date: "2030-06-26", payee: "Acme Music", amount: "-15.00", projected: "50.00", scheduled_id: 4, status: "planned" },
    ],
    scheduled: [],
  });
  const top = topUpcomingBills(rows, { payday: "2030-06-11", followingPayday: "2030-06-25" });
  expect(top.map((row) => row.payee)).toEqual(["Acme Auto", "Acme Insurance", "Acme Phone"]);
});

test("pay periods split on payday and report the lowest balance", () => {
  const upcoming = [
    { date: "2030-06-11", payee: "ACME PAYROLL", amount: "1800.00", projected: "1840.00" },
    { date: "2030-06-11", payee: "Acme Auto", amount: "-600.00", projected: "1240.00" },
    { date: "2030-06-24", payee: "Acme VPN", amount: "-15.00", projected: "-240.50" },
    { date: "2030-06-25", payee: "ACME PAYROLL", amount: "1800.00", projected: "1559.50" },
  ];
  const dates = paydayDates(upcoming, "2030-06-11", ["2030-06-11", "2030-06-25"]);
  expect(dates).toEqual(["2030-06-11", "2030-06-25"]);
  const periods = payPeriods(upcoming, dates, 125);
  expect(periods).toHaveLength(2);
  expect(periods[0].inflow).toBeCloseTo(1800, 2);
  expect(periods[0].outflow).toBeCloseTo(-615, 2);
  expect(periods[0].lowest.projected).toBe("-240.50");
  expect(periods[0].short).toBe(true);
  expect(periods[0].rows.map((row) => row.payee)).toEqual(["ACME PAYROLL", "Acme Auto", "Acme VPN"]);
  expect(periods[1].rows.map((row) => row.payee)).toEqual(["ACME PAYROLL"]);
});

test("processing summary sums only bank-processing rows", () => {
  const summary = processingSummary([
    { status: "planned", processing: true, source: "import", import_key: "bank-1", amount: "-12.00", posted_on: null },
    { status: "cleared", amount: "-40.00", posted_on: "2030-06-01" },
    { status: "planned", source: "manual", amount: "-9.00" },
  ]);
  expect(summary.count).toBe(1);
  expect(summary.total).toBeCloseTo(-12, 2);
  expect(summary.rows.every((row) => isProcessing(row))).toBe(true);
});

test("so-far totals include refunds, every inflow, and leave out future planned rows", () => {
  const today = "2030-01-15";
  const envelopes = [
    {
      category: "Rent",
      spent: "-163.45",
      activity: [
        { payee: "Fictional Flats", occurred_on: "2030-01-02", amount: "-40.00", status: "cleared" },
        { payee: "Fictional Flats", occurred_on: "2030-01-28", amount: "-123.45", status: "planned" },
      ],
    },
    {
      category: "Groceries",
      spent: "-10.00",
      activity: [
        { payee: "Corner Market", occurred_on: "2030-01-08", amount: "-10.00", status: "planned", processing: true },
      ],
    },
  ];
  const prior = [
    {
      category: "Rent",
      spent: "-40.00",
      activity: [
        { payee: "Fictional Flats", occurred_on: "2029-12-02", amount: "-40.00", status: "cleared" },
        { payee: "Fictional Flats", occurred_on: "2030-01-28", amount: "-123.45", status: "planned" },
      ],
    },
  ];
  const incomeActivity = [
    { payee: "Sample Payroll", amount: "1750.00", status: "cleared", occurred_on: "2030-01-02" },
    { payee: "Sample Refund", amount: "25.00", status: "cleared", occurred_on: "2030-01-08" },
    { payee: "Sample Payroll", amount: "1750.00", status: "planned", occurred_on: "2030-01-28" },
    ...Array.from({ length: 101 }, () => ({
      payee: "Sample Deposit",
      amount: "1.00",
      status: "cleared",
      occurred_on: "2030-01-03",
    })),
  ];
  const flow = soFarFlow({ envelopes, incomeActivity, today });
  const priorFlow = soFarFlow({ envelopes: prior, incomeActivity: [], today });
  expect(flow.mix.reduce((sum, row) => sum + row.spent, 0)).toBeCloseTo(50, 2);
  expect(Math.abs(flow.moneyOut)).toBeCloseTo(flow.mix[0].total, 2);
  expect(Math.abs(flow.moneyOut)).toBeCloseTo(50, 2);
  expect(flow.moneyIn).toBeCloseTo(1750 + 25 + 101, 2);
  expect(flow.net).toBeCloseTo(flow.moneyIn - 50, 2);
  expect(flow.mix.map((row) => row.category)).toEqual(["Rent", "Groceries"]);
  expect(Math.abs(priorFlow.moneyOut)).toBeCloseTo(40, 2);
});

test("projection processing rows count even when the ledger query omitted them", () => {
  const entries = projectionProcessingEntries([
    { date: "2030-06-08", payee: "Fictional Flats", amount: "-123.45" },
  ]);
  const summary = processingSummary(entries);
  expect(summary.count).toBe(1);
  expect(summary.total).toBeCloseTo(-123.45, 2);
  expect(summary.rows[0].payee).toBe("Fictional Flats");
});

test("room shows a negative shortfall instead of clamping to zero", () => {
  expect(roomPresentation(-40)).toMatchObject({ value: -40, detail: "Shortfall", shortfall: true });
  expect(roomPresentation(15)).toMatchObject({ value: 15, detail: "Above floor", shortfall: false });
  expect(roomPresentation(null)).toMatchObject({ value: null, shortfall: false });
});

test("cash flow and bills windows follow the selected month", () => {
  expect(booksMonthWindow("2030-05")).toEqual({ from: "2030-05-01", to: "2030-05-31" });
  expect(booksMonthWindow("2030-06")).toEqual({ from: "2030-06-01", to: "2030-06-30" });
});

test("spending mix uses envelope spent and skips empty categories", () => {
  const mix = spendingMix([
    { category: "Groceries", spent: "80.00" },
    { category: "Rent", spent: "20.00" },
    { category: "Buffer", spent: "0.00" },
  ]);
  expect(mix.map((row) => row.category)).toEqual(["Groceries", "Rent"]);
  expect(mix[0].share).toBeCloseTo(0.8, 5);
});

test("previous month key steps back across the year", () => {
  expect(previousMonthKey("2026-12")).toBe("2026-11");
  expect(previousMonthKey("2026-01")).toBe("2025-12");
});

test("a missing floor is not $0.00, and the saved policy floor wins over runway", () => {
  expect(savedCashFloor("1000.00", null)).toBe(1000);
  expect(savedCashFloor(null, "125.00")).toBeNull();
  expect(savedCashFloor(null, null)).toBeNull();
  expect(savedCashFloor("0.00", "1000.00")).toBe(0);
});

test("due before payday includes both recurring scheduled outflows and non-recurring planned ledger outflows (NMR-UI-032)", () => {
  const rows = billRows({
    today: "2030-06-07",
    upcoming: [
      { id: 1, date: "2030-06-09", payee: "Electric Co", amount: "-140.00", status: "planned", scheduled_id: 5 },
      { id: 2, date: "2030-06-10", payee: "Car Insurance", amount: "-128.00", status: "planned", scheduled_id: null },
      { id: 3, date: "2030-06-08", payee: "Coffee Shop", amount: "-5.50", status: "cleared", posted_on: "2030-06-08" },
    ],
    scheduled: [],
  });
  expect(rows.map((r) => r.payee)).toEqual(["Electric Co", "Car Insurance"]);
  const groups = billGroups(rows, { today: "2030-06-07", nextPayday: "2030-06-15", month: "2030-06" });
  expect(groups.due.map((r) => r.payee)).toEqual(["Electric Co", "Car Insurance"]);
  expect(groups.dueBeforePayday).toBeCloseTo(-268, 2);
});

test("server payday dates ignore a positive inflow that is not payroll", () => {
  const upcoming = [
    { date: "2030-06-08", payee: "Rent share", amount: "1200.00" },
    { date: "2030-06-11", payee: "Payroll", amount: "2000.00" },
    { date: "2030-06-25", payee: "Salary", amount: "2000.00" },
  ];
  expect(paydayDates(upcoming, "2030-06-11")).toEqual(["2030-06-11"]);
  expect(paydayDates(upcoming, "2030-06-11", ["2030-06-11"])).toEqual(["2030-06-11"]);
  expect(paydayDates(upcoming, null, ["2030-06-25"])).toEqual(["2030-06-25"]);
});

test("a projected dip below zero is not Calm", () => {
  expect(heroStatus("Calm", "-12.00")).toBe("Short");
  expect(heroStatus("Calm", "40.00")).toBe("Calm");
  expect(heroStatus("Tight", "-12.00")).toBe("Tight");
  expect(emptyHomeCopy()).toMatch(/nothing posted yet/i);
});

test("a cleared purchase is not a bill and a cleared row is not planned", () => {
  const rows = billRows({
    today: "2030-06-07",
    upcoming: [
      { id: 1, date: "2030-06-07", payee: "Corner Market", amount: "-43.21", status: "cleared", posted_on: "2030-06-07" },
      { id: 2, date: "2030-06-09", payee: "Acme Power", amount: "-43.21", status: "planned", scheduled_id: 6 },
    ],
    scheduled: [],
  });
  expect(rows.map((row) => row.payee)).toEqual(["Acme Power"]);
  expect(rows[0].planned).toBe(true);
});

test("cleared spending counts a signed expense through today", () => {
  const flow = soFarFlow({
    today: "2030-01-15",
    envelopes: [
      {
        category: "Groceries",
        spent: "43.21",
        activity: [
          { payee: "Corner Market", occurred_on: "2030-01-08", amount: "-43.21", status: "cleared" },
          { payee: "Corner Market", occurred_on: "2030-01-20", amount: "-10.00", status: "planned" },
        ],
      },
    ],
    incomeActivity: [],
  });
  expect(flow.moneyOut).toBeCloseTo(-43.21, 2);
});

test("a positive envelope activity amount reduces spending", () => {
  const flow = soFarFlow({
    today: "2030-01-15",
    envelopes: [
      {
        category: "Groceries",
        spent: "43.21",
        activity: [
          { payee: "Corner Market", occurred_on: "2030-01-08", amount: "-43.21", status: "cleared" },
          { payee: "Corner Market refund", occurred_on: "2030-01-09", amount: "12.34", status: "cleared" },
        ],
      },
    ],
    incomeActivity: [],
  });
  expect(flow.moneyOut).toBeCloseTo(-(43.21 - 12.34), 2);
  expect(flow.mix[0].spent).toBeCloseTo(43.21 - 12.34, 2);
});

test("payday labels follow the viewed month", () => {
  const templates = [
    { payee: "Payroll", amount: "2000.00", income_type: "payroll", cadence: "monthly", day_of_month: 15, active: true },
    { payee: "Rent share", amount: "1200.00", income_type: "other", cadence: "monthly", day_of_month: 1, active: true },
  ];
  expect(monthPaydayDates({ templates, month: "2030-01" })).toEqual(["2030-01-15"]);
  expect(viewedPayday({ templates, month: "2030-01", today: "2029-12-13" })).toBe("2030-01-15");
  expect(viewedPayday({ templates, serverDates: ["2029-12-15"], month: "2030-01", today: "2029-12-13" })).toBe("2030-01-15");
  expect(viewedPayday({ templates, month: "2030-02", today: "2030-02-20" })).toBe(null);
});

test("the home verdict uses only the today-to-payday window", () => {
  expect(windowPayday("2026-12-15", ["2026-12-15", "2027-01-15"])).toBe("2027-01-15");
  expect(windowPayday("2026-12-12", ["2026-12-15", "2027-01-15"])).toBe("2026-12-15");
  const healthy = verdictFromWindow({
    today: "2026-12-15",
    paydayDates: ["2026-12-15", "2027-01-15"],
    floor: 1000,
    available: 2531,
    points: [
      { date: "2026-12-15", projected: "2531.00" },
      { date: "2026-12-20", projected: "1800.00" },
      { date: "2027-01-20", projected: "-420.00" },
    ],
  });
  expect(healthy.word).toBe("OK");
  expect(healthy.end).toBe("2027-01-15");
  expect(healthy.low.date).toBe("2026-12-20");
  const dipped = verdictFromWindow({
    today: "2026-12-12",
    paydayDates: ["2026-12-15"],
    floor: 1000,
    available: 400,
    points: [
      { date: "2026-12-12", projected: "400.00" },
      { date: "2026-12-14", projected: "80.00" },
      { date: "2027-01-12", projected: "-420.00" },
    ],
  });
  expect(dipped.word).toBe("Short");
  expect(dipped.low.date).toBe("2026-12-14");
  expect(lowestInWindow(dipped && [
    { date: "2027-01-12", projected: "-420.00" },
  ], "2026-12-12", "2026-12-15")).toBeNull();
});

test("a missing floor is unknown and the legend uses the floor the word uses", () => {
  const unknown = verdictFromWindow({
    today: "2026-12-15",
    paydayDates: ["2027-01-15"],
    floor: null,
    available: 5,
    points: [{ date: "2026-12-20", projected: "80.00" }],
  });
  expect(unknown.word).toBe("unknown");
  expect(unknown.amount).toBeCloseTo(5, 2);
  expect(verdictBands(null)).toEqual([]);

  const floor = 1000;
  const short = verdictFromWindow({
    today: "2026-12-15",
    paydayDates: ["2027-01-15"],
    floor,
    available: 5,
    points: [],
  });
  expect(short.word).toBe("Short");
  const aboveBuffer = verdictFromWindow({
    today: "2026-12-15",
    paydayDates: ["2027-01-15"],
    floor,
    available: 1100,
    points: [{ date: "2026-12-20", projected: "1100.00" }],
  });
  expect(aboveBuffer.word).toBe("OK");
  expect(verdictBands(floor).map((band) => band.label)).toEqual(["Under $1,000.00", "Above $1,000.00"]);
  expect(bandKind(5, floor)).toBe("under");
  expect(bandKind(1000, floor)).toBe("above");
  expect(bandKind(1100, floor)).toBe("above");
});

test("verdict, lowest point, and spendable share one series that starts at spendable", () => {
  const spendable = -668.49;
  const verdict = verdictFromWindow({
    today: "2026-12-15",
    paydayDates: ["2026-12-15", "2026-12-19"],
    floor: 1000,
    available: spendable,
    points: [
      { date: "2026-12-15", projected: "2436.51" },
      { date: "2026-12-19", projected: "2436.51" },
    ],
  });
  expect(verdict.end).toBe("2026-12-19");
  expect(verdict.word).toBe("Short");
  expect(verdict.amount).toBeCloseTo(spendable, 2);
  expect(verdict.low.date).toBe("2026-12-15");
  expect(verdict.low.projected).toBeCloseTo(spendable, 2);
});

test("scheduled and home share the payday after today and the bills before it", () => {
  const today = "2026-12-15";
  const dates = paydayDates([], "2027-01-15", ["2026-12-15", "2027-01-15"]);
  const payday = windowPayday(today, dates);
  expect(payday).toBe("2027-01-15");
  const rows = billRows({
    today,
    upcoming: [
      { date: "2026-12-15", payee: "Rent", amount: "-100.00", status: "planned", scheduled_id: 1 },
      { date: "2027-01-01", payee: "Property tax", amount: "-500.00", status: "planned", scheduled_id: 2 },
      { date: "2027-01-08", payee: "Car loan", amount: "-200.00", status: "planned", scheduled_id: 3 },
      { date: "2027-01-20", payee: "Later bill", amount: "-50.00", status: "planned", scheduled_id: 4 },
    ],
    scheduled: [],
  });
  const groups = billGroups(rows, { today, nextPayday: payday, month: "2026-12" });
  expect(groups.due.map((row) => row.payee)).toEqual(["Rent", "Property tax", "Car loan"]);
  expect(groups.early.map((row) => row.payee)).toEqual(["Property tax", "Car loan", "Later bill"]);
  expect(groups.dueBeforePayday).toBeCloseTo(-800, 2);
  expect(throughPaydayWindow("2029-11", "2030-01-15", 45)).toEqual({ from: "2029-11-01", to: "2029-11-30" });
  expect(throughPaydayWindow("2026-12", "2026-12-15", 45)).toEqual({ from: "2026-12-01", to: "2027-01-29" });
});

test("past due is the overdue list and drops cleared rows", () => {
  const rows = pastDueRows([
    { date: "2030-06-01", payee: "Acme Power", amount: "-43.21", status: "planned" },
    { date: "2030-06-02", payee: "Corner Market", amount: "-10.00", status: "cleared" },
  ]);
  expect(rows.map((row) => row.payee)).toEqual(["Acme Power"]);
});
