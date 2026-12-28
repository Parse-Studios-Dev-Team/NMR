export const MONTH_STORAGE_KEY = "nmr.selectedMonth";

const MONTH_KEY = /^\d{4}-\d{2}$/;

function pad(value) {
  return String(value).padStart(2, "0");
}

function parts(monthKey) {
  const [year, month] = String(monthKey).split("-").map(Number);
  return { year, month };
}

export function currentMonthKey(now = new Date()) {
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}`;
}

export function shiftMonthKey(monthKey, delta) {
  const { year, month } = parts(monthKey);
  return currentMonthKey(new Date(year, month - 1 + delta, 1));
}

export function formatMonthLabel(monthKey) {
  const { year, month } = parts(monthKey);
  if (!year || !month) {
    return "";
  }
  return new Date(year, month - 1, 1).toLocaleString("en-US", { month: "long", year: "numeric" });
}

export function formatMonthName(monthKey) {
  const { year, month } = parts(monthKey);
  if (!year || !month) {
    return "";
  }
  return new Date(year, month - 1, 1).toLocaleString("en-US", { month: "long" });
}

export function formatMonthShort(monthKey) {
  const { year, month } = parts(monthKey);
  if (!year || !month) {
    return "";
  }
  return new Date(year, month - 1, 1).toLocaleString("en-US", { month: "short" });
}

export function monthRelation(monthKey, now = new Date()) {
  const selected = coerceMonthKey(monthKey, currentMonthKey(now));
  const current = currentMonthKey(now);
  if (selected < current) {
    return "past";
  }
  if (selected > current) {
    return "future";
  }
  return "current";
}

export function coerceMonthKey(value, fallback) {
  if (typeof value === "string" && MONTH_KEY.test(value)) {
    const { month } = parts(value);
    if (month >= 1 && month <= 12) {
      return value;
    }
  }
  return fallback;
}

export function clampMonthKey(monthKey, minMonth) {
  const floor = coerceMonthKey(minMonth, null);
  if (!floor) {
    return monthKey;
  }
  const selected = coerceMonthKey(monthKey, monthKey);
  return selected < floor ? floor : selected;
}

export function canStepPrevMonth(monthKey, minMonth) {
  const floor = coerceMonthKey(minMonth, null);
  if (!floor) {
    return true;
  }
  return monthKey > floor;
}

export function resolveSelectedMonth({ search, stored, now = new Date() } = {}) {
  const params = typeof search === "string" ? new URLSearchParams(search) : search;
  const fromSearch = coerceMonthKey(params?.get("month"), null);
  if (fromSearch) {
    return fromSearch;
  }
  const fromStored = coerceMonthKey(stored, null);
  if (fromStored) {
    return fromStored;
  }
  return currentMonthKey(now);
}

export function writeMonthSearch(searchParams, monthKey) {
  const next = new URLSearchParams(searchParams);
  next.set("month", monthKey);
  return next;
}

export function readStoredMonth() {
  try {
    return coerceMonthKey(sessionStorage.getItem(MONTH_STORAGE_KEY), null);
  } catch {
    return null;
  }
}

export function writeStoredMonth(monthKey) {
  const next = coerceMonthKey(monthKey, null);
  try {
    if (!next) {
      sessionStorage.removeItem(MONTH_STORAGE_KEY);
      return;
    }
    sessionStorage.setItem(MONTH_STORAGE_KEY, next);
  } catch {
    // sessionStorage can throw in private mode; month still lives in React state.
  }
}

export function isBudgetMaterialized(budget) {
  return (budget?.envelopes || []).some((row) => {
    const assigned = Number(row.assigned);
    const originally = Number(row.originally_budgeted);
    const added = Number(row.added_mid_month);
    return assigned > 0 || originally > 0 || added > 0;
  });
}

export function isBudgetFullyAssigned(budget) {
  if (budget == null || budget.locked) {
    return false;
  }
  const amount = Number(budget.ready_to_assign);
  if (!Number.isFinite(amount) || amount !== 0) {
    return false;
  }
  return isBudgetMaterialized(budget);
}

export function budgetPlanAction(monthKey, budget, now = new Date()) {
  if (budget == null || budget.locked) {
    return null;
  }
  if (monthRelation(monthKey, now) === "past") {
    return null;
  }
  if (isMonthUnstarted(monthKey, budget, now)) {
    return "start";
  }
  if (isBudgetFullyAssigned(budget)) {
    return "budget-set";
  }
  return null;
}

export function hasReadyToAssign(budget) {
  const amount = Number(budget?.ready_to_assign);
  return Number.isFinite(amount) && amount !== 0;
}

export function budgetMonthKind(monthKey, budget, now = new Date()) {
  const relation = monthRelation(monthKey, now);
  if (budget == null) {
    return relation === "past" ? "past" : "current";
  }
  if (relation === "future" && isMonthUnstarted(monthKey, budget, now)) {
    return "future-empty";
  }
  if (relation === "past" || budget?.locked) {
    return "past";
  }
  return "current";
}

export function hasMonthLedgerActivity(budget) {
  if (budget == null) {
    return false;
  }
  if (budget.has_ledger_activity === true) {
    return true;
  }
  if (Number(budget.month_income) > 0) {
    return true;
  }
  return (budget.envelopes || []).some((row) => {
    if ((row.activity || []).length > 0) {
      return true;
    }
    const spent = Number(row.spent);
    return Number.isFinite(spent) && spent !== 0;
  });
}

export function isMonthUnstarted(monthKey, budget, now = new Date()) {
  if (!monthKey || budget == null) {
    return false;
  }
  if (monthRelation(monthKey, now) === "past") {
    return false;
  }
  if (hasMonthLedgerActivity(budget)) {
    return false;
  }
  if (hasReadyToAssign(budget)) {
    return false;
  }
  return !isBudgetMaterialized(budget);
}

export function envelopeRemainingTotal(envelopes = []) {
  return envelopes.reduce((sum, row) => {
    const remaining = Number(row.remaining);
    return Number.isFinite(remaining) ? sum + remaining : sum;
  }, 0);
}

