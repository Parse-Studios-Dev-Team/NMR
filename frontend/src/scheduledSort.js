import { nextPlannedDate, scheduledStatusLabel } from "./scheduledDisplay.js";
import { todayIso } from "./projectionRange.js";

const STATUS_ORDER = {
  Active: 0,
  Paused: 1,
  Historical: 2,
};

export const SCHEDULED_SORT_OPTIONS = [
  { value: "date:asc", label: "Next date (soonest)" },
  { value: "date:desc", label: "Next date (latest)" },
  { value: "payee:asc", label: "Name A–Z" },
  { value: "payee:desc", label: "Name Z–A" },
  { value: "amount:asc", label: "Amount (low)" },
  { value: "amount:desc", label: "Amount (high)" },
  { value: "category:asc", label: "Category A–Z" },
  { value: "category:desc", label: "Category Z–A" },
  { value: "status:asc", label: "Status" },
  { value: "status:desc", label: "Status (reverse)" },
];

function categoryOf(template) {
  return template.category ?? "";
}

function payeeOf(template) {
  return template.payee ?? "";
}

function nextDateSortKey(template, today, direction) {
  const next = nextPlannedDate(template, today);
  if (next) {
    return next;
  }
  return direction === "asc" ? "9999-99-99" : "0000-00-00";
}

function statusRank(template, today) {
  return STATUS_ORDER[scheduledStatusLabel(template, today)] ?? 99;
}

export function compareScheduledTemplates(a, b, sort, today = todayIso()) {
  const dir = sort.direction === "asc" ? 1 : -1;
  let cmp = 0;
  switch (sort.column) {
    case "date":
      cmp = nextDateSortKey(a, today, sort.direction).localeCompare(nextDateSortKey(b, today, sort.direction));
      break;
    case "payee":
      cmp = payeeOf(a).localeCompare(payeeOf(b), undefined, { sensitivity: "base" });
      break;
    case "amount":
      cmp = Number(a.amount) - Number(b.amount);
      break;
    case "category":
      cmp = categoryOf(a).localeCompare(categoryOf(b));
      break;
    case "status":
      cmp = statusRank(a, today) - statusRank(b, today);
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

export function sortScheduledTemplates(templates, sort, today = todayIso()) {
  return [...templates].sort((a, b) => compareScheduledTemplates(a, b, sort, today));
}

export function parseScheduledSortValue(value) {
  const [column, direction] = value.split(":");
  return { column, direction };
}

export function scheduledSortValue(sort) {
  return `${sort.column}:${sort.direction}`;
}
