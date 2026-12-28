import { monthFromSearch } from "./scheduleJump.js";
import {
  MONTH_STORAGE_KEY,
  budgetMonthKind,
  budgetPlanAction,
  coerceMonthKey,
  currentMonthKey,
  envelopeRemainingTotal,
  formatMonthLabel,
  formatMonthName,
  formatMonthShort,
  canStepPrevMonth,
  clampMonthKey,
  isBudgetFullyAssigned,
  isBudgetMaterialized,
  isMonthUnstarted,
  monthRelation,
  readStoredMonth,
  resolveSelectedMonth,
  shiftMonthKey,
  writeMonthSearch,
  writeStoredMonth,
} from "./selectedMonth.js";

test("current_month_key_matches_pinned_calendar_month", () => {
  expect(currentMonthKey(new Date(2026, 8, 13, 12, 0, 0))).toBe("2026-09");
  expect(currentMonthKey(new Date(2026, 9, 1, 0, 0, 0))).toBe("2026-10");
});

test("can_step_prev_month_stops_at_first_ledger_month", () => {
  expect(canStepPrevMonth("2025-01", "2025-01")).toBe(false);
  expect(canStepPrevMonth("2025-02", "2025-01")).toBe(true);
  expect(canStepPrevMonth("2025-01", null)).toBe(true);
});

test("clamp_month_key_snaps_before_first_ledger_month", () => {
  expect(clampMonthKey("2024-12", "2025-01")).toBe("2025-01");
  expect(clampMonthKey("2025-01", "2025-01")).toBe("2025-01");
  expect(clampMonthKey("2025-02", "2025-01")).toBe("2025-02");
  expect(clampMonthKey("2024-12", null)).toBe("2024-12");
});

test("shift_month_key_walks_prev_and_next_without_wrapping_year_wrong", () => {
  expect(shiftMonthKey("2026-09", -1)).toBe("2026-08");
  expect(shiftMonthKey("2026-09", 1)).toBe("2026-10");
  expect(shiftMonthKey("2026-01", -1)).toBe("2025-12");
  expect(shiftMonthKey("2025-12", 1)).toBe("2026-01");
});

test("format_month_label_is_long_month_and_year", () => {
  expect(formatMonthLabel("2026-09")).toBe("September 2026");
  expect(formatMonthLabel("2026-10")).toBe("October 2026");
  expect(formatMonthLabel("2026-08")).toBe("August 2026");
});

test("format_month_name_is_long_month_only", () => {
  expect(formatMonthName("2026-10")).toBe("October");
  expect(formatMonthName("2026-08")).toBe("August");
});

test("format_month_short_is_three_letter_month", () => {
  expect(formatMonthShort("2026-09")).toBe("Sep");
  expect(formatMonthShort("2026-10")).toBe("Oct");
  expect(formatMonthShort("2026-01")).toBe("Jan");
});

test("month_relation_is_past_current_or_future", () => {
  const now = new Date(2026, 8, 13, 12, 0, 0);
  expect(monthRelation("2026-08", now)).toBe("past");
  expect(monthRelation("2026-09", now)).toBe("current");
  expect(monthRelation("2026-10", now)).toBe("future");
});

test("coerce_month_key_rejects_blank_and_invalid", () => {
  expect(coerceMonthKey("", "2026-09")).toBe("2026-09");
  expect(coerceMonthKey(null, "2026-09")).toBe("2026-09");
  expect(coerceMonthKey("nope", "2026-09")).toBe("2026-09");
  expect(coerceMonthKey("2026-13", "2026-09")).toBe("2026-09");
  expect(coerceMonthKey("2026-10", "2026-09")).toBe("2026-10");
});

test("monthFromSearch_empty_query_uses_fallback_not_blank", () => {
  expect(monthFromSearch(new URLSearchParams("month="), "2026-09")).toBe("2026-09");
  expect(monthFromSearch(new URLSearchParams(""), "2026-09")).toBe("2026-09");
});

test("resolve_selected_month_prefers_url_then_storage_then_calendar", () => {
  const now = new Date(2026, 8, 13, 12, 0, 0);
  expect(resolveSelectedMonth({ search: "month=2026-10", stored: "2026-08", now })).toBe("2026-10");
  expect(resolveSelectedMonth({ search: "", stored: "2026-08", now })).toBe("2026-08");
  expect(resolveSelectedMonth({ search: "month=", stored: "", now })).toBe("2026-09");
  expect(resolveSelectedMonth({ search: "month=nope", stored: null, now })).toBe("2026-09");
});

test("write_month_search_sets_month_and_keeps_other_params", () => {
  const next = writeMonthSearch(new URLSearchParams("account_id=4&entry=88"), "2026-10");
  expect(next.get("month")).toBe("2026-10");
  expect(next.get("account_id")).toBe("4");
  expect(next.get("entry")).toBe("88");
});

test("stored_month_round_trips_and_ignores_blank", () => {
  expect(readStoredMonth()).toBeNull();
  writeStoredMonth("");
  expect(sessionStorage.getItem(MONTH_STORAGE_KEY)).toBeNull();
  expect(readStoredMonth()).toBeNull();
  writeStoredMonth("2026-10");
  expect(sessionStorage.getItem(MONTH_STORAGE_KEY)).toBe("2026-10");
  expect(readStoredMonth()).toBe("2026-10");
});

test("unmaterialized_future_has_no_assigned_dollars", () => {
  expect(isBudgetMaterialized(undefined)).toBe(false);
  expect(isBudgetMaterialized({ envelopes: [] })).toBe(false);
  expect(
    isBudgetMaterialized({
      envelopes: [{ category: "Groceries", assigned: "0.00", originally_budgeted: "0.00", spent: "12.00" }],
    }),
  ).toBe(false);
  expect(
    isBudgetMaterialized({
      envelopes: [{ category: "Groceries", assigned: "40.00", originally_budgeted: "0.00" }],
    }),
  ).toBe(true);
  expect(
    isBudgetMaterialized({
      envelopes: [{ category: "Groceries", assigned: "0.00", originally_budgeted: "200.00" }],
    }),
  ).toBe(true);
});

test("budget_month_kind_uses_lock_states", () => {
  const now = new Date(2026, 8, 13, 12, 0, 0);
  expect(budgetMonthKind("2026-10", undefined, now)).toBe("current");
  const leftover = {
    ready_to_assign: "1293.54",
    envelopes: [{ category: "Groceries", assigned: "0.00", originally_budgeted: "0.00", remaining: "-12.00" }],
  };
  expect(budgetMonthKind("2026-10", leftover, now)).toBe("current");
  expect(budgetMonthKind("2026-09", leftover, now)).toBe("current");
  expect(
    budgetMonthKind("2026-10", { ready_to_assign: "0.00", envelopes: [] }, now),
  ).toBe("future-empty");
  expect(
    budgetMonthKind(
      "2026-10",
      { envelopes: [{ category: "Groceries", assigned: "100.00", originally_budgeted: "100.00" }] },
      now,
    ),
  ).toBe("current");
  expect(
    budgetMonthKind("2026-08", { locked: false, envelopes: [{ remaining: "12.40" }] }, now),
  ).toBe("past");
  expect(budgetMonthKind("2026-09", { locked: true, envelopes: [] }, now)).toBe("past");
});

test("unstarted_month_is_empty_current_or_future_not_past", () => {
  const now = new Date(2026, 8, 13, 12, 0, 0);
  expect(isMonthUnstarted("2027-01", { envelopes: [] }, now)).toBe(true);
  expect(
    isMonthUnstarted(
      "2026-10",
      { envelopes: [{ category: "Groceries", assigned: "0.00", originally_budgeted: "0.00" }] },
      now,
    ),
  ).toBe(true);
  expect(
    isMonthUnstarted(
      "2026-12",
      { envelopes: [{ category: "Groceries", assigned: "350.00", originally_budgeted: "350.00" }] },
      now,
    ),
  ).toBe(false);
  expect(isMonthUnstarted("2026-08", { envelopes: [] }, now)).toBe(false);
  expect(isMonthUnstarted("2026-10", undefined, now)).toBe(false);
});

test("future_month_with_ready_to_assign_is_not_unstarted", () => {
  const now = new Date(2026, 8, 18, 12, 0, 0);
  const october = {
    ready_to_assign: "3200.00",
    month_income: "3200.00",
    envelopes: [
      {
        category: "Housing",
        assigned: "0.00",
        originally_budgeted: "0.00",
        spent: "1650.00",
        remaining: "-1650.00",
        activity: [{ payee: "Rent", amount: "1650.00", status: "planned" }],
      },
    ],
  };
  expect(isMonthUnstarted("2026-10", october, now)).toBe(false);
  expect(budgetMonthKind("2026-10", october, now)).toBe("current");
  expect(
    isMonthUnstarted("2026-10", { ready_to_assign: "3200.00", envelopes: [] }, now),
  ).toBe(false);
  expect(
    budgetMonthKind("2026-10", { ready_to_assign: "3200.00", envelopes: [] }, now),
  ).toBe("current");
  expect(
    isMonthUnstarted("2026-10", { ready_to_assign: "0.00", envelopes: [] }, now),
  ).toBe(true);
});

test("unstarted_month_is_false_when_account_has_ledger_activity", () => {
  const now = new Date(2026, 8, 17, 12, 0, 0);
  expect(
    isMonthUnstarted(
      "2026-09",
      { envelopes: [], has_ledger_activity: true, month_income: "0.00" },
      now,
    ),
  ).toBe(false);
  expect(
    isMonthUnstarted(
      "2026-10",
      {
        envelopes: [
          {
            category: "Transfer",
            assigned: "0.00",
            originally_budgeted: "0.00",
            activity: [{ payee: "Transfer from Wallet", amount: "225.00", status: "cleared" }],
          },
        ],
      },
      now,
    ),
  ).toBe(false);
  expect(isMonthUnstarted("2026-09", { envelopes: [], has_ledger_activity: false }, now)).toBe(true);
});

test("fully_assigned_means_ready_to_assign_is_zero_and_envelopes_have_a_plan", () => {
  expect(isBudgetFullyAssigned(undefined)).toBe(false);
  expect(isBudgetFullyAssigned({ ready_to_assign: "0.00", envelopes: [] })).toBe(false);
  expect(
    isBudgetFullyAssigned({
      ready_to_assign: "75.00",
      envelopes: [{ category: "Groceries", assigned: "200.00", originally_budgeted: "200.00" }],
    }),
  ).toBe(false);
  expect(
    isBudgetFullyAssigned({
      ready_to_assign: "0.00",
      envelopes: [{ category: "Groceries", assigned: "200.00", originally_budgeted: "200.00" }],
    }),
  ).toBe(true);
  expect(
    isBudgetFullyAssigned({
      locked: true,
      ready_to_assign: "0.00",
      envelopes: [{ category: "Groceries", assigned: "200.00", originally_budgeted: "200.00" }],
    }),
  ).toBe(false);
});

test("plan_action_is_start_only_for_unstarted_months", () => {
  const now = new Date(2026, 8, 19, 16, 0, 0);
  expect(budgetPlanAction("2026-09", { ready_to_assign: "0.00", envelopes: [] }, now)).toBe("start");
  expect(
    budgetPlanAction("2026-10", { ready_to_assign: "0.00", envelopes: [] }, now),
  ).toBe("start");
});

test("plan_action_is_budget_set_when_current_month_is_all_assigned", () => {
  const now = new Date(2026, 8, 19, 16, 0, 0);
  const september = {
    ready_to_assign: "0.00",
    envelopes: [{ category: "Groceries", assigned: "839.45", originally_budgeted: "800.00" }],
  };
  expect(budgetPlanAction("2026-09", september, now)).toBe("budget-set");
  expect(
    budgetPlanAction("2026-09", { ...september, ready_to_assign: "75.00" }, now),
  ).toBeNull();
});

test("plan_action_is_hidden_for_past_or_locked_months", () => {
  const now = new Date(2026, 8, 19, 16, 0, 0);
  expect(
    budgetPlanAction(
      "2026-08",
      { ready_to_assign: "0.00", envelopes: [{ category: "Groceries", assigned: "200.00" }] },
      now,
    ),
  ).toBeNull();
  expect(
    budgetPlanAction(
      "2026-09",
      {
        locked: true,
        ready_to_assign: "0.00",
        envelopes: [{ category: "Groceries", assigned: "200.00", originally_budgeted: "200.00" }],
      },
      now,
    ),
  ).toBeNull();
});

test("envelope_remaining_total_sums_historical_left", () => {
  expect(
    envelopeRemainingTotal([
      { remaining: "12.40" },
      { remaining: "0.00" },
      { remaining: "41.10" },
      { remaining: "160.50" },
    ]),
  ).toBeCloseTo(214);
  expect(envelopeRemainingTotal([])).toBe(0);
});
