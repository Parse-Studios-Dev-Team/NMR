import { formatMoney } from "../formatMoney.js";
import { isProcessing } from "../ledgerStatus.js";
import { formatFriendlyDate } from "../leftoverCaptions.js";
import { addUtcDays, monthEndIso, monthStartIso } from "../projectionRange.js";
import { nextScheduleDate } from "../scheduledDisplay.js";

const STATUS_WORDS = {
  SHORT: "Short",
  TIGHT: "Tight",
  CALM: "Calm",
};

const NOT_IMPORTED = "Balance not imported";
const IMPORT_HINT = "Import a statement to see balance";

export function pulseStatusWord(label) {
  if (typeof label !== "string") {
    return null;
  }
  return STATUS_WORDS[label] ?? null;
}

export function daysUntil(today, payday) {
  if (!today || !payday) {
    return null;
  }
  const start = Date.parse(`${today}T00:00:00Z`);
  const end = Date.parse(`${payday}T00:00:00Z`);
  if (!Number.isFinite(start) || !Number.isFinite(end)) {
    return null;
  }
  return Math.round((end - start) / 86400000);
}

export function previousMonthKey(monthKey) {
  const [year, month] = String(monthKey).split("-").map(Number);
  const date = new Date(Date.UTC(year, month - 2, 1));
  const nextMonth = String(date.getUTCMonth() + 1).padStart(2, "0");
  return `${date.getUTCFullYear()}-${nextMonth}`;
}

export function cashBalancePresentation(account, balance) {
  const available = balance?.available;
  if (available == null || available === "") {
    return { imported: false, label: "—", hint: null, pending: true };
  }
  const amount = Number(available);
  const hasBooks = Boolean(account?.first_ledger_month) || (Number.isFinite(amount) && amount !== 0);
  if (!hasBooks) {
    return { imported: false, label: NOT_IMPORTED, hint: IMPORT_HINT };
  }
  return { imported: true, label: formatMoney(available), hint: null };
}

export function debtBalancePresentation(debt) {
  const amount = Number(debt?.current_balance);
  if (!Number.isFinite(amount) || amount === 0) {
    return { imported: false, label: NOT_IMPORTED, hint: IMPORT_HINT };
  }
  return { imported: true, label: formatMoney(amount), hint: null };
}

export function rosterCounts(lines) {
  const known = lines.filter((line) => line.imported).length;
  const missing = lines.filter((line) => !line.imported);
  return {
    known,
    total: lines.length,
    missing: missing.length,
    cards: missing.filter((line) => line.kind === "credit_card").length,
    loans: missing.filter((line) => line.kind === "loan").length,
  };
}

function pad(value) {
  return String(value).padStart(2, "0");
}

function thisMonthOccurrence(dayOfMonth, today) {
  const [year, month] = today.split("-").map(Number);
  const dim = new Date(Date.UTC(year, month, 0)).getUTCDate();
  const day = Math.min(Number(dayOfMonth), dim);
  return `${year}-${pad(month)}-${pad(day)}`;
}

function skippedOn(template, today) {
  if (template.day_of_month) {
    const occurred = thisMonthOccurrence(template.day_of_month, today);
    if (occurred < today) {
      return occurred;
    }
  }
  return nextScheduleDate(template, today);
}

function isPlannedBillOutflow(row) {
  if (!row) {
    return false;
  }
  const amount = Number(row.amount);
  if (!Number.isFinite(amount) || amount >= 0) {
    return false;
  }
  if (row.status === "cleared" || row.posted_on) {
    return false;
  }
  return row.scheduled_id != null || row.status === "planned";
}

export function pastDueRows(overdue = []) {
  return (Array.isArray(overdue) ? overdue : []).filter((row) => row && row.payee && row.status !== "cleared" && !row.posted_on);
}

export function billRows({ upcoming = [], scheduled = [], today }) {
  const rows = [];
  const seen = new Set();
  for (const row of upcoming) {
    if (!isPlannedBillOutflow(row)) {
      continue;
    }
    const amount = Number(row.amount);
    const projected = Number(row.projected);
    const identity = row.id != null ? `id:${row.id}` : `${row.date}|${row.payee}|${row.amount}`;
    if (seen.has(identity)) {
      continue;
    }
    seen.add(identity);
    seen.add(`${row.date}-${row.payee}`);
    rows.push({
      id: row.id != null ? `up-${row.id}` : `up-${identity}`,
      date: row.date,
      payee: row.payee,
      category: row.category || "",
      amount,
      skipped: false,
      overdrawn: Number.isFinite(projected) && projected < 0,
      planned: row.status === "planned",
      projected: row.projected,
      scheduled_id: row.scheduled_id,
    });
  }
  for (const template of scheduled) {
    if (template.active || template.archived_at) {
      continue;
    }
    const amount = Number(template.amount);
    if (!Number.isFinite(amount) || amount === 0) {
      continue;
    }
    const date = skippedOn(template, today);
    if (!date) {
      continue;
    }
    const key = `${date}-${template.payee}`;
    if (seen.has(key)) {
      continue;
    }
    seen.add(key);
    rows.push({
      id: `skip-${template.id}`,
      date,
      payee: template.payee,
      category: template.category || "",
      amount,
      skipped: true,
      overdrawn: false,
      planned: false,
      projected: null,
    });
  }
  return rows.sort((a, b) => a.date.localeCompare(b.date) || a.payee.localeCompare(b.payee));
}

function counted(rows) {
  return rows.reduce((total, row) => total + (row.skipped ? 0 : row.amount), 0);
}

export function monthActivity(books) {
  const history = Array.isArray(books?.history) ? books.history : [];
  const upcoming = Array.isArray(books?.upcoming) ? books.upcoming : [];
  const month = books?.month;
  const today = books?.today || "";
  if (month && today && month < today.slice(0, 7)) {
    return history;
  }
  const current = Boolean(month && today && month === today.slice(0, 7));
  const seen = new Set();
  const rows = [];
  for (const row of [...history, ...upcoming]) {
    const planned = row.planned === true || row.status === "planned";
    if (current && !planned && String(row.date) < today) {
      continue;
    }
    const key = row.id != null ? `id:${row.id}` : `${row.date}|${row.payee}|${row.amount}`;
    if (seen.has(key)) {
      continue;
    }
    seen.add(key);
    rows.push(row);
  }
  rows.sort((left, right) => String(left.date).localeCompare(String(right.date)));
  return rows;
}

export function billGroups(rows, { today, nextPayday, month }) {
  const viewed = month || String(today || "").slice(0, 7);
  const monthStart = monthStartIso(viewed);
  const monthEnd = monthEndIso(viewed);
  const skipped = rows.filter((row) => row.skipped && row.date < today);
  const later = rows.filter((row) => row.date >= monthStart && row.date <= monthEnd && !row.skipped);
  const early = rows.filter((row) => row.date > monthEnd && !row.skipped);
  const due = rows.filter((row) => (
    !row.skipped
    && (!today || row.date >= today)
    && (!nextPayday || row.date < nextPayday)
  ));
  return {
    skipped,
    later,
    due,
    early,
    monthTotal: counted(later),
    dueBeforePayday: counted(due),
  };
}

const PAYDAY_TYPES = new Set(["payroll", "bonus"]);

function monthDay(month, dayOfMonth) {
  const [year, mon] = String(month).split("-").map(Number);
  const dim = new Date(Date.UTC(year, mon, 0)).getUTCDate();
  const day = Math.min(Number(dayOfMonth) || 1, dim);
  return `${year}-${pad(mon)}-${pad(day)}`;
}

export function templatePaydayDates(template, month) {
  if (!template || template.active === false || template.archived_at) {
    return [];
  }
  if (!PAYDAY_TYPES.has(template.income_type)) {
    return [];
  }
  const start = monthStartIso(month);
  const end = monthEndIso(month);
  const cadence = template.cadence || "monthly";
  if (cadence === "weekly" || cadence === "every_2_weeks") {
    if (!template.next_date) {
      return [];
    }
    const step = cadence === "weekly" ? 7 : 14;
    let cursor = template.next_date;
    let guard = 0;
    while (cursor > start && guard < 60) {
      cursor = addUtcDays(cursor, -step);
      guard += 1;
    }
    const dates = [];
    while (cursor <= end && guard < 120) {
      if (cursor >= start) {
        dates.push(cursor);
      }
      cursor = addUtcDays(cursor, step);
      guard += 1;
    }
    return dates;
  }
  const day = template.day_of_month || String(template.next_date || "").slice(8, 10);
  if (!day) {
    return [];
  }
  return [monthDay(month, day)];
}

export function monthPaydayDates({ templates = [], serverDates = [], month } = {}) {
  if (!month) {
    return [];
  }
  const dates = new Set();
  for (const template of templates) {
    for (const day of templatePaydayDates(template, month)) {
      dates.add(day);
    }
  }
  for (const day of serverDates || []) {
    if (String(day).slice(0, 7) === month) {
      dates.add(day);
    }
  }
  return [...dates].sort();
}

export function viewedPayday({ templates = [], serverDates = [], month, today } = {}) {
  const dates = monthPaydayDates({ templates, serverDates, month });
  if (!dates.length) {
    return null;
  }
  const anchor = month && today && month === String(today).slice(0, 7) ? today : monthStartIso(month);
  if (month && today && month < String(today).slice(0, 7)) {
    return dates[dates.length - 1];
  }
  return dates.find((day) => day >= anchor) || null;
}

export function paydayDates(_upcoming = [], nextPayday, serverDates) {
  const dates = new Set();
  if (nextPayday) {
    dates.add(nextPayday);
  }
  for (const day of serverDates || []) {
    if (day) {
      dates.add(day);
    }
  }
  return [...dates].sort();
}

export function heroStatus(periodLabel, lowProjected) {
  const low = Number(lowProjected);
  if (Number.isFinite(low) && low < 0 && periodLabel === "Calm") {
    return "Short";
  }
  return periodLabel;
}

export function emptyHomeCopy() {
  return "Nothing posted yet. Add an account and record a statement before Home can show a balance.";
}

export function homeIsEmpty(books) {
  if (!books || books.isLoading) {
    return false;
  }
  const accounts = Array.isArray(books.accounts) ? books.accounts : [];
  if (!accounts.length) {
    return true;
  }
  if (books.balance == null) {
    return false;
  }
  const points = Array.isArray(books.chartPoints) ? books.chartPoints : [];
  return books.balance.available == null && points.length === 0;
}

export function labeledBalances(balance) {
  const posted = balance?.posted != null ? balance.posted : balance?.available;
  const pending = balance?.available;
  return [
    ["Posted", posted],
    ["With pending", pending],
    ["Projected to payday", balance?.projected_to_payday],
  ];
}

export function topUpcomingBills(rows, { payday, followingPayday, limit = 3 }) {
  const end = followingPayday || payday;
  return rows
    .filter((row) => !row.skipped && row.amount < 0 && (!end || row.date < end))
    .sort((a, b) => Math.abs(b.amount) - Math.abs(a.amount) || a.date.localeCompare(b.date))
    .slice(0, limit);
}

function periodFor(rows, start, end, floor) {
  let inflow = 0;
  let outflow = 0;
  let lowest = null;
  for (const row of rows) {
    const amount = Number(row.amount);
    if (amount > 0) {
      inflow += amount;
    } else if (amount < 0) {
      outflow += amount;
    }
    const projected = Number(row.projected);
    if (!Number.isFinite(projected)) {
      continue;
    }
    if (!lowest || projected < Number(lowest.projected)) {
      lowest = row;
    }
  }
  const floorAmount = Number(floor);
  const short = Boolean(lowest) && Number.isFinite(floorAmount) && Number(lowest.projected) < floorAmount;
  return { start, end, rows, inflow, outflow, lowest, short };
}

export function payPeriods(upcoming = [], dates = [], floor) {
  const marks = [...dates].sort();
  if (!marks.length) {
    return upcoming.length ? [periodFor(upcoming, null, null, floor)] : [];
  }
  const periods = [];
  const before = upcoming.filter((row) => row.date < marks[0]);
  if (before.length) {
    periods.push(periodFor(before, null, marks[0], floor));
  }
  for (let index = 0; index < marks.length; index += 1) {
    const start = marks[index];
    const end = marks[index + 1] || null;
    const rows = upcoming.filter((row) => row.date >= start && (end ? row.date < end : true));
    if (rows.length) {
      periods.push(periodFor(rows, start, end, floor));
    }
  }
  return periods;
}

export function processingSummary(entries = []) {
  const rows = entries.filter((entry) => isProcessing(entry));
  const total = rows.reduce((sum, entry) => sum + Number(entry.amount || 0), 0);
  return { count: rows.length, total, rows };
}

export function isFuturePlanned(row, today) {
  if (!row || row.processing || row.status === "cleared") {
    return false;
  }
  const date = row.occurred_on || row.date;
  return row.status === "planned" && typeof date === "string" && Boolean(today) && date > today;
}

function countsAsSpent(row, today) {
  const date = row?.occurred_on || row?.posted_on || row?.date || "";
  if (today && date && date > today) {
    return false;
  }
  return row?.status === "cleared" || Boolean(row?.posted_on) || Boolean(row?.processing);
}

function activitySpent(envelope, today) {
  const activity = Array.isArray(envelope?.activity) ? envelope.activity : null;
  if (!activity) {
    return Math.abs(Number(envelope?.spent) || 0);
  }
  return activity.reduce((sum, row) => {
    if (!countsAsSpent(row, today)) {
      return sum;
    }
    const amount = Number(row.amount);
    if (!Number.isFinite(amount) || amount === 0) {
      return sum;
    }
    if (amount > 0) {
      return sum - amount;
    }
    return sum + Math.abs(amount);
  }, 0);
}

export function soFarMix(envelopes = [], today) {
  const rows = envelopes
    .map((envelope) => ({
      category: envelope.category,
      spent: activitySpent(envelope, today),
    }))
    .filter((row) => row.spent > 0)
    .sort((left, right) => right.spent - left.spent || String(left.category).localeCompare(String(right.category)));
  const total = rows.reduce((sum, row) => sum + row.spent, 0);
  return rows.map((row) => ({ ...row, share: total ? row.spent / total : 0, total }));
}

export function soFarFlow({ envelopes = [], incomeActivity = [], today }) {
  const mix = soFarMix(envelopes, today);
  let moneyIn = 0;
  for (const entry of incomeActivity) {
    if (isFuturePlanned(entry, today)) {
      continue;
    }
    const amount = Number(entry.amount);
    if (Number.isFinite(amount) && amount > 0) {
      moneyIn += amount;
    }
  }
  const moneyOut = -(mix[0]?.total || 0);
  return { moneyIn, moneyOut, net: moneyIn + moneyOut, mix };
}

export function projectionProcessingEntries(rows = []) {
  return rows.map((row) => ({
    ...row,
    processing: true,
    status: "planned",
    posted_on: null,
    occurred_on: row.occurred_on || row.date || null,
  }));
}

export function roomPresentation(room) {
  const amount = Number(room);
  if (room == null || !Number.isFinite(amount)) {
    return { value: null, detail: "", shortfall: false };
  }
  if (amount < 0) {
    return { value: amount, detail: "Shortfall", shortfall: true };
  }
  return { value: amount, detail: "Above floor", shortfall: false };
}

export function booksMonthWindow(month) {
  return { from: monthStartIso(month), to: monthEndIso(month) };
}

export function throughPaydayWindow(month, today, horizonDays = 45) {
  const window = booksMonthWindow(month);
  if (!today || !month || month < String(today).slice(0, 7)) {
    return window;
  }
  const horizon = addUtcDays(today, horizonDays);
  return { from: window.from, to: window.to > horizon ? window.to : horizon };
}

export function lineMovers(rows, { paydayDates = [], lowDate } = {}) {
  const paydays = new Set((paydayDates || []).filter(Boolean));
  const kept = [];
  const smaller = [];
  for (const row of rows || []) {
    const amount = Number(row.amount);
    const payday = paydays.has(row.date) && amount > 0;
    const flagged = Number(row.projected) < 0;
    const low = Boolean(lowDate) && row.date === lowDate;
    if (payday || flagged || low) {
      kept.push(row);
    } else {
      smaller.push(row);
    }
  }
  const smallerTotal = smaller.reduce((sum, row) => sum + (Number(row.amount) || 0), 0);
  return { kept, smallerCount: smaller.length, smallerTotal };
}

export function spendingMix(envelopes = []) {
  const rows = envelopes
    .map((envelope) => ({
      category: envelope.category,
      spent: Math.abs(Number(envelope.spent) || 0),
    }))
    .filter((row) => row.spent > 0)
    .sort((a, b) => b.spent - a.spent || String(a.category).localeCompare(String(b.category)));
  const total = rows.reduce((sum, row) => sum + row.spent, 0);
  return rows.map((row) => ({ ...row, share: total ? row.spent / total : 0, total }));
}

export function finiteMoney(value) {
  if (value == null || value === "") {
    return null;
  }
  const amount = Number(value);
  return Number.isFinite(amount) ? amount : null;
}

export function savedCashFloor(policyFloor) {
  return finiteMoney(policyFloor);
}

export function windowPayday(today, dates) {
  const list = [...(dates || [])].filter(Boolean).sort();
  if (!today) {
    return list[0] || null;
  }
  if (list.includes(today)) {
    return list.find((day) => day > today) || today;
  }
  return list.find((day) => day >= today) || null;
}

export function lowestInWindow(points, today, end) {
  const rows = (points || []).filter((point) => {
    const date = point?.date;
    if (!date || !Number.isFinite(Number(point.projected))) {
      return false;
    }
    if (today && date < today) {
      return false;
    }
    if (end && date > end) {
      return false;
    }
    return true;
  });
  return rows.reduce((best, point) => (
    !best || Number(point.projected) < Number(best.projected) ? point : best
  ), null);
}

export function anchoredWindowPoints({ points, today, end, available }) {
  const rows = (points || []).filter((point) => {
    const date = point?.date;
    if (!date || !Number.isFinite(Number(point.projected))) {
      return false;
    }
    if (today && date < today) {
      return false;
    }
    if (end && date > end) {
      return false;
    }
    return true;
  });
  const opening = finiteMoney(available);
  if (opening == null || !today) {
    return rows;
  }
  return [
    { date: today, projected: opening },
    ...rows.filter((point) => point.date > today),
  ];
}

export function verdictBands(floor) {
  const floorAmount = finiteMoney(floor);
  if (floorAmount == null) {
    return [];
  }
  return [
    { kind: "under", label: `Under ${formatMoney(floorAmount)}` },
    { kind: "above", label: `Above ${formatMoney(floorAmount)}` },
  ];
}

export function bandKind(amount, floor) {
  const value = Number(amount);
  const floorAmount = finiteMoney(floor);
  if (!Number.isFinite(value) || floorAmount == null) {
    return "unknown";
  }
  return value < floorAmount ? "under" : "above";
}

export function verdictFromWindow({ points, today, paydayDates, floor, available }) {
  const end = windowPayday(today, paydayDates);
  const series = anchoredWindowPoints({ points, today, end, available });
  const low = series.reduce((best, point) => (
    !best || Number(point.projected) < Number(best.projected) ? point : best
  ), null);
  const amount = low ? Number(low.projected) : finiteMoney(available);
  const floorAmount = finiteMoney(floor);
  let word = null;
  if (floorAmount == null) {
    word = amount == null ? null : "unknown";
  } else if (amount != null) {
    word = amount < floorAmount ? "Short" : "OK";
  }
  return {
    word,
    end,
    low: low ? { date: low.date, projected: Number(low.projected) } : null,
    amount,
  };
}

export function currentPeriodLabel(periods, today) {
  const list = periods || [];
  const match = list.find((period) => period.start <= today && today <= period.end);
  return pulseStatusWord((match || list[0])?.label);
}
