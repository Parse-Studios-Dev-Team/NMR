import { addUtcDays, todayIso } from "./projectionRange.js";

export function formatSignedAmount(value) {
  const trimmed = String(value ?? "").trim();
  if (!trimmed) {
    return "";
  }
  const amount = Number(trimmed);
  if (!Number.isFinite(amount)) {
    return trimmed;
  }
  return amount.toFixed(2);
}

function pad(value) {
  return String(value).padStart(2, "0");
}

function daysInUtcMonth(year, month) {
  return new Date(Date.UTC(year, month, 0)).getUTCDate();
}

export function nextMonthlyDate(dayOfMonth, today = todayIso()) {
  const [year, month, day] = today.split("-").map(Number);
  const thisMonthDay = Math.min(dayOfMonth, daysInUtcMonth(year, month));
  if (thisMonthDay > day) {
    return `${year}-${pad(month)}-${pad(thisMonthDay)}`;
  }
  const nextYear = month === 12 ? year + 1 : year;
  const nextMonth = month === 12 ? 1 : month + 1;
  const nextMonthDay = Math.min(dayOfMonth, daysInUtcMonth(nextYear, nextMonth));
  return `${nextYear}-${pad(nextMonth)}-${pad(nextMonthDay)}`;
}

export function nextIntervalDate(startIso, stepDays, today = todayIso()) {
  let current = startIso;
  while (current < today) {
    current = addUtcDays(current, stepDays);
  }
  return current;
}

export function cadenceLabel(cadence) {
  switch (cadence) {
    case "weekly":
      return "Weekly";
    case "every_2_weeks":
      return "Every 2 weeks";
    case "monthly":
      return "Monthly";
    default:
      return "Monthly";
  }
}

export function nextScheduleDate(template, today = todayIso()) {
  const cadence = template.cadence || "monthly";
  if (cadence === "weekly" || cadence === "every_2_weeks") {
    if (!template.next_date) {
      return "";
    }
    return nextIntervalDate(template.next_date, cadence === "weekly" ? 7 : 14, today);
  }
  if (template.next_date && template.next_date >= today) {
    return template.next_date;
  }
  if (template.day_of_month) {
    return nextMonthlyDate(Number(template.day_of_month), today);
  }
  return template.next_date || "";
}

export function formatShortDate(iso) {
  if (!iso) {
    return "";
  }
  const [year, month, day] = iso.split("-").map(Number);
  return new Date(Date.UTC(year, month - 1, day)).toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    timeZone: "UTC",
  });
}

export function formatScheduleSubtitle(template, today = todayIso()) {
  const next = nextScheduleDate(template, today);
  return `${cadenceLabel(template.cadence)} · next ${formatShortDate(next)}`;
}

export function formatOccurrenceDates(occurrences) {
  return (occurrences || [])
    .map((row) => formatShortDate(row?.occurred_on))
    .filter(Boolean)
    .join(", ");
}

export function scheduledDrawerSubtitle(accountName) {
  return `${accountName} · monthly`;
}

export function scheduledDrawerHelperText(canWrite, hasRows) {
  return canWrite && hasRows
    ? "Toggle = on/off. Delete moves a schedule to Historical · cleared history stays."
    : undefined;
}

export function scheduledEmptyHint(canWrite) {
  return canWrite
    ? "Add a monthly template and it will show up here — active and paused, ready to flip."
    : "Active and paused templates for this account appear here.";
}

export function scheduledMeta(template) {
  return [cadenceLabel(template.cadence), template.category].filter(Boolean).join(" · ");
}

export function nextPlannedDate(template, today = todayIso()) {
  const upcoming = (template.occurrences || [])
    .map((row) => row?.occurred_on)
    .filter((iso) => iso && iso >= today)
    .sort()[0];
  return upcoming || nextScheduleDate(template, today);
}

export function scheduledStatusLabel(template, today = todayIso()) {
  if (template.archived_at) {
    return "Historical";
  }
  if (!template.active) {
    return "Paused";
  }
  const next = nextPlannedDate(template, today);
  return next ? `Next ${formatShortDate(next)}` : "";
}

export const SCHEDULED_FILTERS = [
  { id: "all", label: "All" },
  { id: "active", label: "Active" },
  { id: "paused", label: "Paused" },
];

export function isArchivedScheduled(template) {
  return Boolean(template?.archived_at);
}

export function filterScheduled(templates, filter) {
  const current = templates.filter((row) => !isArchivedScheduled(row));
  if (filter === "active") {
    return current.filter((row) => row.active);
  }
  if (filter === "paused") {
    return current.filter((row) => !row.active);
  }
  return current;
}

export function historicalScheduled(templates) {
  return templates.filter(isArchivedScheduled);
}
