/**
 * Corner dot follows the amount sign.
 * A negative amount is Expense. A positive amount is Income.
 * Zero, negative zero, and blank amounts have no corner dot.
 */
export const FLOW_DOTS = [
  { kind: "income", label: "Income" },
  { kind: "expense", label: "Expense" },
];

export function isZeroAmount(amount) {
  if (amount === null || amount === undefined) {
    return true;
  }
  const text = String(amount).trim();
  if (text === "") {
    return true;
  }
  const normalized = text.replace(/^\+/, "").replaceAll("\u2212", "-").replace(/[$,]/g, "");
  if (!/^[+-]?(?:\d+\.?\d*|\.\d+)$/.test(normalized)) {
    return false;
  }
  return Number(normalized) === 0;
}

export function flowDotForAmount(amount) {
  if (isZeroAmount(amount)) {
    return null;
  }
  const text = String(amount ?? "").trim().replaceAll("\u2212", "-");
  const numeric = Number(text.replace(/^\+/, "").replace(/[$,]/g, ""));
  const expense = Number.isFinite(numeric) ? numeric < 0 : text.startsWith("-");
  const dot = expense ? FLOW_DOTS[1] : FLOW_DOTS[0];
  return {
    kind: dot.kind,
    label: dot.label,
    name: dot.label,
  };
}
