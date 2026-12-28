// Same bound as the server: at most two decimals, absolute value at most 1,000,000.00.
export const MONEY_ABS_MAX = 1000000;
const MONEY = /^[+-]?(?:\d+|\d+\.\d{1,2})$/;
const TOO_FINE = /^[+-]?(?:\d+\.\d{3,})$/;

export function moneyFieldError(value, { allowZero = false, required = true } = {}) {
  const trimmed = String(value ?? "").trim();
  if (!trimmed) {
    return required ? "Enter an amount like 12.34." : "";
  }
  if (TOO_FINE.test(trimmed)) {
    return "Use at most 2 decimal places.";
  }
  if (!MONEY.test(trimmed)) {
    return "Enter an amount like 12.34.";
  }
  const amount = Number(trimmed);
  if (!Number.isFinite(amount)) {
    return "Enter an amount like 12.34.";
  }
  if (!allowZero && amount === 0) {
    return "Amount must not be zero";
  }
  if (Math.abs(amount) > MONEY_ABS_MAX) {
    return "Amount must be at most 1,000,000.00.";
  }
  return "";
}

export function assignedAmountError(value) {
  return moneyFieldError(value, { allowZero: true, required: false });
}
