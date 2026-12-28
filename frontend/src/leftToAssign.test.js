import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import {
  breakdownIdentityCents,
  breakdownSumsToLeft,
  equationAmount,
  leftToAssignFromBudget,
  linkedTransferGapCents,
  stillToCome,
  whereComesFromHeading,
} from "./leftToAssign.js";
import { toCents } from "./spendingBudget.js";

const overspendAndPay = {
  cashCarriedIn: "400.00",
  incomeReceived: "1000.00",
  payStillExpected: "500.00",
  setAside: "200.00",
  overBudget: "50.00",
  releasedUnused: "0.00",
  leftToAssign: "1650.00",
};

test("the displayed left to assign equals the server's left_to_assign", () => {
  const serverLeft = "2650.00";
  const parts = leftToAssignFromBudget({
    ready_to_assign: serverLeft,
    left_to_assign_breakdown: {
      cash_carried_in: "4250.00",
      income_received: "0.00",
      pay_still_expected: "3200.00",
      set_aside: "2826.00",
      over_budget: "1974.00",
      released_unused: "0.00",
      left_to_assign: serverLeft,
    },
    income_activity: [
      { payee: "Paycheck", amount: "3200.00", status: "planned", occurred_on: "2026-12-15" },
    ],
  });
  expect(parts.payStillExpected).toBe("3200.00");
  expect(parts.incomeReceived).toBe("0.00");
  expect(parts.leftToAssign).toBe(serverLeft);
  expect(breakdownSumsToLeft(parts)).toBe(true);
});

test("a matching received and expected figure is not subtracted again", () => {
  const serverLeft = "5850.00";
  const parts = leftToAssignFromBudget({
    ready_to_assign: serverLeft,
    left_to_assign_breakdown: {
      cash_carried_in: "4250.00",
      income_received: "3200.00",
      pay_still_expected: "3200.00",
      set_aside: "2826.00",
      over_budget: "1974.00",
      released_unused: "0.00",
      left_to_assign: serverLeft,
    },
    income_activity: [
      { payee: "Paycheck", amount: "3200.00", status: "planned", occurred_on: "2026-12-15" },
    ],
  });
  expect(parts.incomeReceived).toBe("3200.00");
  expect(parts.payStillExpected).toBe("3200.00");
  expect(parts.leftToAssign).toBe(serverLeft);
});

test("a cleared paycheck and a later planned paycheck both stay", () => {
  const parts = leftToAssignFromBudget({
    left_to_assign_breakdown: {
      cash_carried_in: "0.00",
      income_received: "3200.00",
      pay_still_expected: "3200.00",
      set_aside: "0.00",
      over_budget: "0.00",
      released_unused: "0.00",
      left_to_assign: "6400.00",
    },
    income_activity: [
      { payee: "Paycheck", amount: "3200.00", status: "cleared", occurred_on: "2026-12-01" },
      { payee: "Paycheck", amount: "3200.00", status: "planned", occurred_on: "2026-12-15" },
    ],
  });
  expect(parts.incomeReceived).toBe("3200.00");
  expect(parts.payStillExpected).toBe("3200.00");
  expect(parts.leftToAssign).toBe("6400.00");
});

test("breakdown sums to left to assign with carry-in, planned pay, and overspend", () => {
  expect(breakdownSumsToLeft(overspendAndPay)).toBe(true);
  expect(breakdownIdentityCents(overspendAndPay)).toBe(toCents("1650.00"));
});

test("a negative left to assign still matches the lines", () => {
  const parts = {
    cashCarriedIn: "0.00",
    incomeReceived: "100.00",
    payStillExpected: "80.00",
    setAside: "200.00",
    overBudget: "50.00",
    releasedUnused: "0.00",
    leftToAssign: "-70.00",
  };
  expect(breakdownSumsToLeft(parts)).toBe(true);
});

test("where this comes from drops cents in the heading only", () => {
  expect(whereComesFromHeading("950.00")).toBe("Where $950 comes from");
  expect(whereComesFromHeading("1070.40")).toBe("Where $1,070 comes from");
  expect(whereComesFromHeading("-20.00")).toBe("Where −$20 comes from");
});

test("returned set-aside is part of the sum on a closed month", () => {
  const parts = {
    cashCarriedIn: "0.00",
    incomeReceived: "400.00",
    payStillExpected: "0.00",
    setAside: "100.00",
    overBudget: "0.00",
    releasedUnused: "100.00",
    leftToAssign: "400.00",
  };
  expect(breakdownSumsToLeft(parts)).toBe(true);
});

test("server breakdown is used as-is and linked transfers are the month-flow gap", () => {
  const budget = {
    ready_to_assign: "165.00",
    month_income: "350.00",
    left_to_assign_breakdown: {
      cash_carried_in: "0.00",
      income_received: "0.00",
      pay_still_expected: "200.00",
      set_aside: "10.00",
      over_budget: "25.00",
      released_unused: "0.00",
      left_to_assign: "165.00",
      linked_transfer_inflow: "150.00",
      over_budget_categories: ["Dining"],
    },
  };
  const parts = leftToAssignFromBudget(budget);
  expect(parts.incomeReceived).toBe("0.00");
  expect(parts.payStillExpected).toBe("200.00");
  expect(parts.overBudget).toBe("25.00");
  expect(breakdownSumsToLeft(parts)).toBe(true);
  expect(linkedTransferGapCents(budget)).toBe(toCents("150.00"));
  expect(linkedTransferGapCents(budget)).toBe(toCents(parts.linkedTransferInflow));
});

test("fallback lines still sum when the server breakdown is absent", () => {
  const parts = leftToAssignFromBudget({
    ready_to_assign: "75.00",
    from_last_month: "10.00",
    planned_income_in_ready_to_assign: "20.00",
    envelopes: [
      { category: "Groceries", assigned: "40.00", remaining: "15.00" },
      { category: "Dining", assigned: "10.00", remaining: "-5.00" },
    ],
  });
  expect(parts.source).toBe("fallback");
  expect(breakdownSumsToLeft(parts)).toBe(true);
  expect(parts.overBudget).toBe("5.00");
  expect(parts.payStillExpected).toBe("20.00");
});

test("still to come lists planned rows by date and skips posted ones", () => {
  const items = stillToCome({
    income_activity: [
      { payee: "Payday", occurred_on: "2026-11-20", amount: "2000.00", status: "planned", processing: false },
      { payee: "Already paid", occurred_on: "2026-11-01", amount: "3000.00", status: "cleared", processing: false },
    ],
    envelopes: [
      {
        category: "Utilities",
        activity: [
          { payee: "Power", occurred_on: "2026-11-16", amount: "-100.00", status: "planned", processing: false },
          { payee: "Water", occurred_on: "2026-11-02", amount: "-40.00", status: "cleared", processing: false },
        ],
      },
    ],
  });
  expect(items.map((item) => item.date)).toEqual(["2026-11-16", "2026-11-20"]);
  expect(items[0].note).toMatch(/Reserved in Utilities/);
  expect(items[1].note).toMatch(/month forecast/);
});

test("left to assign stays ready to assign when safe to assign is lower", () => {
  const breakdown = {
    cash_carried_in: "800.00",
    income_received: "0.00",
    pay_still_expected: "0.00",
    set_aside: "0.00",
    over_budget: "0.00",
    released_unused: "0.00",
    left_to_assign: "800.00",
    linked_transfer_inflow: "0.00",
    over_budget_categories: [],
  };
  const beforePayroll = leftToAssignFromBudget({
    ready_to_assign: "800.00",
    safe_to_assign: {
      amount: "0.00",
      envelopes: "200.00",
      floor: "50.00",
      low_point: { date: "2026-11-10", projected: "10.00" },
    },
    left_to_assign_breakdown: breakdown,
  });
  expect(beforePayroll.heldForRent).toBe("0.00");
  expect(beforePayroll.leftToAssign).toBe("800.00");
  expect(breakdownSumsToLeft(beforePayroll)).toBe(true);

  const afterPayroll = leftToAssignFromBudget({
    ready_to_assign: "800.00",
    safe_to_assign: {
      amount: "150.00",
      envelopes: "200.00",
      floor: "50.00",
      low_point: { date: "2026-11-26", projected: "400.00" },
    },
    left_to_assign_breakdown: breakdown,
  });
  expect(afterPayroll.heldForRent).toBe("0.00");
  expect(afterPayroll.leftToAssign).toBe("800.00");
  expect(breakdownSumsToLeft(afterPayroll)).toBe(true);
});

test("planned debt above what is set aside is not called reserved", () => {
  const items = stillToCome({
    envelopes: [
      {
        category: "Debt",
        assigned: "150.00",
        activity: [
          { payee: "Chase", occurred_on: "2026-12-05", amount: "95.00", status: "planned", processing: false },
          { payee: "Car loan", occurred_on: "2026-12-08", amount: "310.00", status: "planned", processing: false },
          { payee: "Student loan", occurred_on: "2026-12-22", amount: "85.00", status: "planned", processing: false },
        ],
      },
    ],
  });
  expect(items).toHaveLength(3);
  for (const item of items) {
    expect(item.note).not.toMatch(/Reserved in Debt/);
    expect(item.note).toBe("Planned in Debt · $150.00 set aside");
  }
});

test("hold stays zero when safe to assign already covers ready to assign", () => {
  const parts = leftToAssignFromBudget({
    ready_to_assign: "10.00",
    safe_to_assign: { amount: "40.00" },
    left_to_assign_breakdown: {
      cash_carried_in: "10.00",
      income_received: "0.00",
      pay_still_expected: "0.00",
      set_aside: "0.00",
      over_budget: "0.00",
      released_unused: "0.00",
      left_to_assign: "10.00",
      linked_transfer_inflow: "0.00",
      over_budget_categories: [],
    },
  });
  expect(parts.heldForRent).toBe("0.00");
  expect(parts.leftToAssign).toBe("10.00");
  expect(breakdownSumsToLeft(parts)).toBe(true);
});

test("equationAmount formats zero as $0.00 without a negative sign", () => {
  expect(equationAmount("0.00", "subtract")).toBe("$0.00");
  expect(equationAmount("-0.00", "subtract")).toBe("$0.00");
  expect(equationAmount(0, "add")).toBe("$0.00");
  expect(equationAmount(0, "total")).toBe("$0.00");
  expect(equationAmount("50.00", "subtract")).toBe("−$50.00");
  expect(equationAmount("50.00", "add")).toBe("+$50.00");
});

test("warm graphite over-budget ink and the wide month row are specified", () => {
  const css = readFileSync(join(dirname(fileURLToPath(import.meta.url)), "budgetEquation.css"), "utf8");
  expect(css).toMatch(/\[data-theme="dark"\] \.nmr-equation-card \.nmr-equation-line\.is-over b[\s\S]*color:\s*#E88282/);
  expect(css).toMatch(/\[data-theme="dark"\] \.nmr-equation-card \.nmr-envelope-row\.is-over \.nmr-envelope-track i[\s\S]*#E88282/);
  expect(css).toMatch(/min-width:\s*1600px[\s\S]*height:\s*56px/);
});
