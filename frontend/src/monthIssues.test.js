import { formatIssueMoney, monthIssues, openMonthKey } from "./monthIssues.js";

const september = {
  originally_budgeted: "0.00",
  added_mid_month: "0.00",
};

test("open_month_key_uses_pinned_mid_month_date", () => {
  expect(openMonthKey(new Date(2026, 8, 15, 12, 0, 0))).toBe("2026-09");
  expect(openMonthKey(new Date(2026, 8, 3, 9, 0, 0))).toBe("2026-09");
});

test("format_issue_money_matches_signed_mock_dollars", () => {
  expect(formatIssueMoney(600)).toBe("$600");
  expect(formatIssueMoney(800)).toBe("$800");
  expect(formatIssueMoney(1400)).toBe("$1,400");
  expect(formatIssueMoney("400.00")).toBe("$400");
  expect(formatIssueMoney("47.50")).toBe("$47.50");
});

test("overspend_card_maps_budget_spent_and_coral_overage", () => {
  const issues = monthIssues([
    {
      category: "Groceries",
      originally_budgeted: "800.00",
      added_mid_month: "0.00",
      assigned: "800.00",
      spent: "1400.00",
      remaining: "-600.00",
    },
  ]);
  expect(issues).toEqual([
    {
      id: "overspend:Groceries",
      kind: "overspend",
      category: "Groceries",
      overage: 600,
      overageLabel: "Over by $600",
      why: "Budget $800 → spent $1,400",
      accent: "coral",
      fill: 175,
    },
  ]);
});

test("mid_month_adjustment_counts_toward_budget_line", () => {
  const issues = monthIssues([
    {
      category: "Dining out",
      originally_budgeted: "300.00",
      added_mid_month: "100.00",
      assigned: "400.00",
      spent: "610.00",
      remaining: "-210.00",
    },
  ]);
  expect(issues[0].why).toBe("Budget $400 → spent $610");
  expect(issues[0].overageLabel).toBe("Over by $210");
  expect(issues[0].fill).toBe(152.5);
});

test("on_track_and_unfunded_zero_are_not_issues", () => {
  expect(
    monthIssues([
      {
        category: "Groceries",
        originally_budgeted: "200.00",
        added_mid_month: "0.00",
        assigned: "200.00",
        spent: "20.00",
        remaining: "180.00",
      },
      {
        category: "ATM",
        ...september,
        assigned: "0.00",
        spent: "0.00",
        remaining: "0.00",
      },
      {
        category: "Healthcare",
        ...september,
        assigned: "200.00",
        spent: "0.00",
        remaining: "0.00",
      },
    ]),
  ).toEqual([]);
});

test("legacy_assigned_is_used_when_lifecycle_fields_are_absent", () => {
  const issues = monthIssues([
    { category: "Groceries", assigned: "200.00", spent: "220.00", remaining: "-20.00" },
  ]);
  expect(issues[0].why).toBe("Budget $200 → spent $220");
  expect(issues[0].overageLabel).toBe("Over by $20");
  expect(issues[0].fill).toBeCloseTo(110);
});

test("issues_sort_largest_overage_first", () => {
  const issues = monthIssues([
    {
      category: "Dining out",
      originally_budgeted: "400.00",
      added_mid_month: "0.00",
      assigned: "400.00",
      spent: "610.00",
      remaining: "-210.00",
    },
    {
      category: "Groceries",
      originally_budgeted: "800.00",
      added_mid_month: "0.00",
      assigned: "800.00",
      spent: "1400.00",
      remaining: "-600.00",
    },
  ]);
  expect(issues.map((issue) => issue.category)).toEqual(["Groceries", "Dining out"]);
  expect(issues.map((issue) => issue.fill)).toEqual([175, 152.5]);
});

test("unfunded_overspend_fills_past_an_empty_budget", () => {
  const issues = monthIssues([
    { category: "Pet", assigned: "0.00", spent: "50.00", remaining: "-50.00" },
  ]);
  expect(issues[0].fill).toBeGreaterThan(100);
});

test("mixed overspend names how much ready to assign cover will use", () => {
  const issues = monthIssues([
    {
      category: "Dining",
      assigned: "54.90",
      originally_budgeted: "54.90",
      added_mid_month: "0.00",
      spent: "113.33",
      spent_cleared: "91.11",
      spent_planned: "22.22",
      remaining: "-58.43",
    },
  ]);
  expect(issues[0].readyToAssignUse).toBeCloseTo(22.22);
  expect(issues[0].overage).toBeCloseTo(58.43);
});

test("cleared overspend already out of ready to assign uses none of it", () => {
  const issues = monthIssues([
    {
      category: "Groceries",
      assigned: "350.00",
      originally_budgeted: "350.00",
      spent: "424.46",
      spent_cleared: "424.46",
      spent_planned: "0.00",
      remaining: "-74.46",
    },
  ]);
  expect(issues[0].readyToAssignUse).toBe(0);
});

test("overage_hero_is_over_by_not_bare_plus", () => {
  const issues = monthIssues([
    { category: "Pet", assigned: "0.00", spent: "200.00", remaining: "-200.00" },
  ]);
  expect(issues[0].overageLabel).toBe("Over by $200");
  expect(issues[0].why).toBe("Budget $0 → spent $200");
  expect(issues[0].overageLabel).not.toMatch(/^\+/);
  expect(issues[0].accent).toBe("coral");
});

test("seed_transfer_overspend_is_not_a_month_issue", () => {
  expect(
    monthIssues([
      {
        category: "Transfer",
        originally_budgeted: "0.00",
        added_mid_month: "0.00",
        assigned: "0.00",
        spent: "200.00",
        remaining: "-200.00",
      },
    ]),
  ).toEqual([]);
});

test("linked_transfer_does_not_bump_overspend", () => {
  expect(
    monthIssues([
      {
        category: "Transfer",
        originally_budgeted: "0.00",
        added_mid_month: "0.00",
        assigned: "0.00",
        spent: "225.00",
        remaining: "-225.00",
      },
    ]),
  ).toEqual([]);
});

test("transfer_overspend_does_not_hide_merchant_overspend", () => {
  const issues = monthIssues([
    {
      category: "Transfer",
      originally_budgeted: "0.00",
      added_mid_month: "0.00",
      assigned: "0.00",
      spent: "225.00",
      remaining: "-225.00",
    },
    {
      category: "Groceries",
      originally_budgeted: "200.00",
      added_mid_month: "0.00",
      assigned: "200.00",
      spent: "220.00",
      remaining: "-20.00",
    },
  ]);
  expect(issues.map((issue) => issue.category)).toEqual(["Groceries"]);
  expect(issues[0].overageLabel).toBe("Over by $20");
});

test("housing_hold_covered_by_rolled_in_is_not_an_issue", () => {
  expect(
    monthIssues([
      {
        category: "Housing",
        originally_budgeted: "900.00",
        added_mid_month: "0.00",
        assigned: "900.00",
        rolled_in: "1600.00",
        spent: "2500.00",
        remaining: "0.00",
      },
    ]),
  ).toEqual([]);
});

test("housing_overspend_beyond_extra_subtracts_rolled_in", () => {
  const issues = monthIssues([
    {
      category: "Housing",
      originally_budgeted: "900.00",
      added_mid_month: "0.00",
      assigned: "900.00",
      rolled_in: "1600.00",
      spent: "2700.00",
      remaining: "-200.00",
    },
  ]);
  expect(issues).toHaveLength(1);
  expect(issues[0].overage).toBe(200);
  expect(issues[0].overageLabel).toBe("Over by $200");
  expect(issues[0].why).toBe("Budget $900 + rolled-in $1,600 → spent $2,700");
});

test("housing_overspend_why_names_rolled_in_same_as_budget", () => {
  const issues = monthIssues([
    {
      category: "Housing",
      originally_budgeted: "900.00",
      added_mid_month: "0.00",
      assigned: "900.00",
      rolled_in: "200.00",
      spent: "1650.00",
      remaining: "-550.00",
    },
  ]);
  expect(issues).toEqual([
    {
      id: "overspend:Housing",
      kind: "overspend",
      category: "Housing",
      overage: 550,
      overageLabel: "Over by $550",
      why: "Budget $900 + rolled-in $200 → spent $1,650",
      accent: "coral",
      fill: 150,
    },
  ]);
});
