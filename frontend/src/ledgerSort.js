import { ledgerStatusLabel } from "./ledgerStatus.js";
import { todayIso } from "./projectionRange.js";

const STATUS_ORDER = {
  Planned: 0,
  Processing: 1,
  Stale: 1,
  Cleared: 2,
};

function categoryOf(entry) {
  return entry.splits?.[0]?.category ?? "";
}

function payeeOf(entry) {
  return entry.payee ?? "";
}

function statusRank(entry, today) {
  return STATUS_ORDER[ledgerStatusLabel(entry, today)] ?? 99;
}

export function compareLedgerEntries(a, b, sort, today = todayIso()) {
  const dir = sort.direction === "asc" ? 1 : -1;
  let cmp = 0;
  switch (sort.column) {
    case "date":
      cmp = a.occurred_on.localeCompare(b.occurred_on);
      break;
    case "status":
      cmp = statusRank(a, today) - statusRank(b, today);
      break;
    case "amount":
      cmp = Number(a.amount) - Number(b.amount);
      break;
    case "category":
      cmp = categoryOf(a).localeCompare(categoryOf(b));
      break;
    case "payee":
      cmp = payeeOf(a).localeCompare(payeeOf(b), undefined, { sensitivity: "base" });
      break;
    default: {
      const exhaustive = sort.column;
      throw new Error(`Unknown sort column: ${exhaustive}`);
    }
  }
  if (cmp !== 0) {
    return cmp * dir;
  }
  return a.id - b.id;
}

export function sortLedgerEntries(entries, sort, today = todayIso()) {
  return [...entries].sort((a, b) => compareLedgerEntries(a, b, sort, today));
}

export const LEDGER_SORT_OPTIONS = [
  { value: "date:desc", label: "Date (newest)" },
  { value: "date:asc", label: "Date (oldest)" },
  { value: "payee:asc", label: "Name A–Z" },
  { value: "payee:desc", label: "Name Z–A" },
  { value: "category:asc", label: "Category A–Z" },
  { value: "category:desc", label: "Category Z–A" },
  { value: "amount:asc", label: "Amount (low)" },
  { value: "amount:desc", label: "Amount (high)" },
  { value: "status:asc", label: "Status" },
  { value: "status:desc", label: "Status (reverse)" },
];

export function nextLedgerSort(current, column) {
  if (current.column === column) {
    return { column, direction: current.direction === "asc" ? "desc" : "asc" };
  }
  return { column, direction: "asc" };
}
