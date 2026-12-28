export const PAYROLL_CATEGORIES = new Set(["income", "paycheck", "payroll"]);
export const PAYROLL_TOKENS = ["paycheck", "payroll", "salary"];
export const PAYROLL_PHRASES = ["direct deposit"];
export const NON_PAYROLL_TOKENS = ["roommate", "housemate", "rent", "split", "share", "payback", "reimbursement", "reimburse", "repayment", "refund", "rebate", "cashback", "utilities", "utility"];
export const NON_PAYROLL_PHRASES = ["shared bill"];
export const TRANSFER_TOKENS = ["transfer"];

function folded(value) {
  return String(value || "").toLowerCase().replace(/\s+/g, " ").trim();
}

function normalizePayrollText(value) {
  return String(value || "").toLowerCase().replace(/[^0-9a-z]+/g, " ").trim();
}

function hasPhrase(normalized, phrase) {
  return Boolean(normalized) && ` ${normalized} `.includes(` ${phrase} `);
}

function textMarksPayroll(value) {
  const normalized = normalizePayrollText(value);
  return PAYROLL_TOKENS.some((token) => hasPhrase(normalized, token))
    || PAYROLL_PHRASES.some((phrase) => hasPhrase(normalized, phrase));
}

export function textMarksNonPayroll(value) {
  const normalized = normalizePayrollText(value);
  return NON_PAYROLL_TOKENS.some((token) => hasPhrase(normalized, token))
    || NON_PAYROLL_PHRASES.some((phrase) => hasPhrase(normalized, phrase));
}

function textMarksTransfer(value) {
  const normalized = normalizePayrollText(value);
  return TRANSFER_TOKENS.some((token) => hasPhrase(normalized, token));
}

function specificPayrollCategory(name) {
  const foldedCategory = folded(name);
  return foldedCategory === "paycheck" || foldedCategory === "payroll" || textMarksPayroll(name);
}

function categoryMarksPayroll(name) {
  const foldedCategory = folded(name);
  return PAYROLL_CATEGORIES.has(foldedCategory) || textMarksPayroll(name);
}

export function suggestIncomeType({ amount, payee, category, transferAccountId, memo, notes } = {}) {
  const numeric = Number(String(amount ?? "").replace(/[$,\s]/g, ""));
  if (!Number.isFinite(numeric) || numeric <= 0) {
    return null;
  }
  const foldedPayee = folded(payee);
  const foldedCategory = folded(category);
  if (
    transferAccountId
    || foldedCategory === "transfer"
    || textMarksTransfer(payee)
    || textMarksTransfer(category)
  ) {
    return "transfer";
  }
  if (specificPayrollCategory(category) || textMarksPayroll(payee)) {
    return "payroll";
  }
  if (textMarksNonPayroll(payee) || textMarksNonPayroll(category) || textMarksNonPayroll(memo) || textMarksNonPayroll(notes)) {
    return "other";
  }
  if (categoryMarksPayroll(category)) {
    return "payroll";
  }
  if (foldedPayee.includes("bonus")) {
    return "bonus";
  }
  return "other";
}
