import { formatMoney } from "./formatMoney.js";

const GROUPED = /^(-?)\$(\d{1,3}(?:,\d{3})*\.\d{2})$/;

/** Split a formatted total so the dollar sign can be spaced without a text space. */
export function splitLeadingCurrency(formatted) {
  const match = GROUPED.exec(String(formatted ?? ""));
  if (!match) {
    return null;
  }
  return { sign: match[1], symbol: "$", amount: match[2] };
}

export function KpiAmount({ value, formatted }) {
  const text = formatted ?? formatMoney(value);
  const parts = splitLeadingCurrency(text);
  if (!parts) {
    return text;
  }
  return (
    <>
      {parts.sign}
      <span className="nmr-kpi-cur">{parts.symbol}</span>
      {parts.amount}
    </>
  );
}
