import { formatMoney } from "./formatMoney.js";
import { NMR } from "./theme.js";

export const FOCUS_STRATEGIES = {
  default: "avalanche",
  avalanche: "Highest APR first",
  snowball: "Lowest balance first",
};

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

export function currentAsOf() {
  return new Date();
}

export function formatDebtMoney(value) {
  return formatMoney(value);
}

export function formatAprLabel(value) {
  if (value == null || value === "") {
    return "No APR";
  }
  const amount = Number(value);
  if (!Number.isFinite(amount)) {
    return "No APR";
  }
  const trimmed = amount.toFixed(2).replace(/\.?0+$/, "");
  return `${trimmed}% APR`;
}

export function dueDateInMonth(dueDay, asOf = currentAsOf()) {
  const year = asOf.getFullYear();
  const month = asOf.getMonth();
  const last = new Date(year, month + 1, 0).getDate();
  const day = Math.min(Math.max(Number(dueDay) || 1, 1), last);
  return new Date(year, month, day);
}

function parseIsoDate(value) {
  if (!value) {
    return null;
  }
  const [year, month, day] = String(value).split("-").map(Number);
  if (!year || !month || !day) {
    return null;
  }
  return new Date(year, month - 1, day);
}

function dueOptions(options) {
  if (!options || typeof options !== "object") {
    return { minimumCovered: false, scheduleStatus: undefined };
  }
  return {
    minimumCovered: options.minimumCovered === true,
    scheduleStatus: options.scheduleStatus,
  };
}

function addMonth(dueDay, fromDate) {
  return dueDateInMonth(dueDay, new Date(fromDate.getFullYear(), fromDate.getMonth() + 1, 1));
}

export function nextDueDate(dueDay, asOf = currentAsOf(), firstDueOn, options) {
  const { minimumCovered, scheduleStatus } = dueOptions(options);
  const today = new Date(asOf.getFullYear(), asOf.getMonth(), asOf.getDate());
  const first = parseIsoDate(firstDueOn);
  if (first) {
    const firstDue = dueDateInMonth(dueDay, first);
    if (today <= firstDue) {
      const sameMonth = today.getFullYear() === firstDue.getFullYear() && today.getMonth() === firstDue.getMonth();
      if (minimumCovered && sameMonth) {
        return addMonth(dueDay, firstDue);
      }
      return firstDue;
    }
  }
  const cycle = dueDateInMonth(dueDay, asOf);
  const covered = minimumCovered || (scheduleStatus === "on_track" && today > cycle);
  if (covered) {
    return addMonth(dueDay, cycle);
  }
  return cycle;
}

export function debtNextDueDate(debt, asOf = currentAsOf()) {
  const fromServer = parseIsoDate(debt?.next_due_on);
  if (fromServer) {
    return fromServer;
  }
  return nextDueDate(debt?.due_day, asOf, debt?.first_due_on, {
    minimumCovered: debt?.minimum_covered === true,
    scheduleStatus: debt?.schedule_status,
  });
}

function formatMonthDay(date) {
  return `${MONTHS[date.getMonth()]} ${date.getDate()}`;
}

export function formatDueShort(dueDay, asOf = currentAsOf(), firstDueOn, options) {
  return formatMonthDay(nextDueDate(dueDay, asOf, firstDueOn, options));
}

export function formatDueLabel(dueDay, asOf = currentAsOf(), firstDueOn, options) {
  return `Due ${formatDueShort(dueDay, asOf, firstDueOn, options)}`;
}

export function formatDebtDueShort(debt, asOf = currentAsOf()) {
  if (debt?.status === "paused") {
    return "Paused";
  }
  return formatMonthDay(debtNextDueDate(debt, asOf));
}

export function formatDebtDueLabel(debt, asOf = currentAsOf()) {
  if (debt?.status === "paused") {
    return "Paused";
  }
  return `Due ${formatDebtDueShort(debt, asOf)}`;
}

export function formatDebtRowMeta(debt, asOf = currentAsOf()) {
  const terms = `${formatAprLabel(debt?.apr)} · Min ${formatDebtMoney(debt?.minimum_payment)}`;
  if (debt?.status === "paused") {
    return terms;
  }
  return `${terms} · ${formatDebtDueLabel(debt, asOf)}`;
}

export function debtTrackStatus(dueDay, asOf = currentAsOf(), firstDueOn) {
  const due = nextDueDate(dueDay, asOf, firstDueOn);
  const today = new Date(asOf.getFullYear(), asOf.getMonth(), asOf.getDate());
  return today > due ? "behind" : "on_track";
}

export function scheduleStatus(debt, asOf = currentAsOf()) {
  if (debt?.schedule_status === "behind" || debt?.schedule_status === "on_track") {
    return debt.schedule_status;
  }
  return debtTrackStatus(debt?.due_day, asOf, debt?.first_due_on);
}

export function debtRowStatus(debt, asOf = currentAsOf()) {
  if (debt?.status === "paid_off") {
    return null;
  }
  if (debt?.status === "paused") {
    return "paused";
  }
  return scheduleStatus(debt, asOf);
}

export function trackStatusLabel(status) {
  if (status === "behind") {
    return "Behind";
  }
  if (status === "paused") {
    return "Paused";
  }
  return "On track";
}

export function progressTone(status) {
  if (status === "behind") {
    return NMR.coral;
  }
  if (status === "paused") {
    return NMR.muted;
  }
  return NMR.teal;
}

export function minScheduleCaption(debt, asOf = currentAsOf()) {
  if (debt?.status === "paused") {
    return "Paused";
  }
  if (!debt?.scheduled_id) {
    return "No planned minimum yet";
  }
  return `${trackStatusLabel(scheduleStatus(debt, asOf))} on the min-payment schedule`;
}

export function paidDownPercent(current, original) {
  const currentAmount = Number(current);
  const originalAmount = Number(original);
  if (!Number.isFinite(originalAmount) || originalAmount <= 0) {
    return 0;
  }
  const paid = originalAmount - currentAmount;
  if (!Number.isFinite(paid) || paid <= 0) {
    return 0;
  }
  return Math.round((paid / originalAmount) * 100);
}

export function paymentsRemaining(current, minimumPayment) {
  const currentAmount = Number(current);
  const minimum = Number(minimumPayment);
  if (!Number.isFinite(minimum) || minimum <= 0) {
    return null;
  }
  if (!Number.isFinite(currentAmount) || currentAmount <= 0) {
    return 0;
  }
  return Math.ceil(currentAmount / minimum);
}

export function formatPlanCaption(current, minimumPayment, options) {
  const left = formatDebtMoney(current);
  if (options?.status === "paused") {
    return `${left} left · paused`;
  }
  const remaining = paymentsRemaining(current, minimumPayment);
  if (remaining == null) {
    return `${left} left`;
  }
  return `${left} left · ~${remaining} payments at min`;
}

const DECIMAL_AMOUNT = /^-?(?:\d+\.?\d*|\.\d+)$/;

export function debtTermError(field, value) {
  const trimmed = String(value ?? "").trim();
  if (field === "apr") {
    if (trimmed === "") {
      return "";
    }
    if (!DECIMAL_AMOUNT.test(trimmed)) {
      return "APR must be a number";
    }
    if (Number(trimmed) < 0) {
      return "APR must be zero or greater";
    }
    return "";
  }
  if (field === "due" || field === "due_day") {
    if (!/^\d+$/.test(trimmed)) {
      return "Due day must be 1–31";
    }
    const day = Number(trimmed);
    if (day < 1 || day > 31) {
      return "Due day must be 1–31";
    }
    return "";
  }
  if (field === "min" || field === "minimum_payment") {
    if (!DECIMAL_AMOUNT.test(trimmed)) {
      return "Minimum payment must be a number";
    }
    if (Number(trimmed) < 0) {
      return "Minimum payment must be zero or greater";
    }
    return "";
  }
  return "";
}

export function debtFormError(form) {
  if (!String(form?.name ?? "").trim()) {
    return "Name is required";
  }
  const balance = String(form?.current_balance ?? "").trim();
  if (!DECIMAL_AMOUNT.test(balance)) {
    return "Current balance must be a number";
  }
  if (Number(balance) < 0) {
    return "Current balance must be zero or greater";
  }
  const aprError = debtTermError("apr", form?.apr);
  if (aprError) {
    return aprError;
  }
  const minError = debtTermError("minimum_payment", form?.minimum_payment);
  if (minError) {
    return minError;
  }
  return debtTermError("due_day", form?.due_day);
}

export function focusOrder(debts, strategy = FOCUS_STRATEGIES.default) {
  const rows = debts.filter((row) => row?.status !== "paused");
  if (strategy === "snowball") {
    rows.sort((left, right) => {
      const balanceDelta = Number(left.current_balance) - Number(right.current_balance);
      return balanceDelta !== 0 ? balanceDelta : left.id - right.id;
    });
    return rows;
  }
  rows.sort((left, right) => {
    const aprDelta = Number(right.apr || 0) - Number(left.apr || 0);
    return aprDelta !== 0 ? aprDelta : left.id - right.id;
  });
  return rows;
}
