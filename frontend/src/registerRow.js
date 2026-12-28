import { isZeroAmount } from "./flowDot.js";

export const CATEGORY_STATUS_SEPARATOR = " \u00B7 ";
const MINUS = "\u2212";

export function categoryStatusText(category, status) {
  return `${category}${CATEGORY_STATUS_SEPARATOR}${status}`;
}

function unsignedGrouped(amount) {
  const text = String(amount ?? "")
    .trim()
    .replace(/^[+\u2212-]/, "")
    .replace(/[$,]/g, "");
  const [whole, frac] = text.split(".");
  const digits = (whole ?? "").replace(/\D/g, "");
  const grouped = digits.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  return frac === undefined ? grouped : `${grouped}.${frac}`;
}

function isNegativeAmount(amount) {
  const text = String(amount ?? "").trim().replaceAll("\u2212", "-");
  const numeric = Number(text.replace(/^\+/, "").replace(/[$,]/g, ""));
  if (Number.isFinite(numeric)) {
    return numeric < 0;
  }
  return text.startsWith("-");
}

export function formatRegisterAmount(amount) {
  if (isZeroAmount(amount)) {
    return "$0.00";
  }
  const body = unsignedGrouped(amount);
  return isNegativeAmount(amount) ? `${MINUS}$${body}` : `+$${body}`;
}

export function registerAmountClass(amount) {
  if (isZeroAmount(amount)) {
    return "nmr-register-amount--zero";
  }
  return isNegativeAmount(amount) ? "nmr-register-amount--expense" : "nmr-register-amount--income";
}

export function registerDayNumber(iso) {
  const day = String(iso ?? "").split("-")[2];
  if (!day) {
    return "";
  }
  return String(Number(day));
}
