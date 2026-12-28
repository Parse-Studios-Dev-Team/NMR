import { suggestIncomeType, textMarksNonPayroll } from "./incomeType.js";
import { addUtcDays } from "./projectionRange.js";

export const DEFAULT_CASH_FLOOR = 100;
export const MIN_CASH_FLOOR = 100;
export const MAX_CASH_FLOOR = 3000;

export const HORIZONS = [
  { days: 14, label: "14D", ariaLabel: "14-Day", prose: "14-day" },
  { days: 30, label: "30D", ariaLabel: "30-Day", prose: "30-day" },
  { days: 60, label: "60D", ariaLabel: "60-Day", prose: "60-day" },
  { days: 90, label: "90D", ariaLabel: "90-Day", prose: "90-day" },
  { days: 182, label: "6M", ariaLabel: "6-Month", prose: "6-month" },
  { days: 365, label: "1Y", ariaLabel: "1-Year", prose: "1-year" },
];

export const HORIZON_PROSE = Object.fromEntries(HORIZONS.map((item) => [item.days, item.prose]));

export function formatWholeMoney(amount, decimals = 0) {
  const num = Number(amount);
  if (!Number.isFinite(num)) {
    return "—";
  }
  const threshold = 0.5 / (10 ** decimals);
  const normalized = Math.abs(num) < threshold ? 0 : num;
  return (
    (normalized < 0 ? "\u2212" : "")
    + "$"
    + Math.abs(normalized).toLocaleString("en-US", {
      minimumFractionDigits: decimals,
      maximumFractionDigits: decimals,
    })
  );
}

export function formatExactMoney(amount) {
  return formatWholeMoney(amount, 2);
}

export function formatCashFloor(amount) {
  const num = Number(amount);
  if (!Number.isFinite(num)) {
    return "—";
  }
  const cents = Math.round(Math.abs(num) * 100);
  return formatWholeMoney(num, cents % 100 === 0 ? 0 : 2);
}

export function splitMoneyParts(formatted) {
  const text = String(formatted ?? "");
  const match = /^(.*?)(\.\d{2})$/.exec(text);
  if (!match) {
    return { main: text, cents: "" };
  }
  return { main: match[1], cents: match[2] };
}

export function dayOffset(fromIso, toIso) {
  if (!fromIso || !toIso) {
    return null;
  }
  const a = Date.parse(`${fromIso}T00:00:00Z`);
  const b = Date.parse(`${toIso}T00:00:00Z`);
  if (!Number.isFinite(a) || !Number.isFinite(b)) {
    return null;
  }
  return Math.round((b - a) / 86400000);
}

export function formatIsoWeekday(iso) {
  if (!iso) {
    return "";
  }
  const [y, m, d] = String(iso).split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d)).toLocaleDateString("en-US", {
    weekday: "short",
    month: "short",
    day: "numeric",
    timeZone: "UTC",
  });
}

export function formatIsoShort(iso) {
  if (!iso) {
    return "";
  }
  const [y, m, d] = String(iso).split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d)).toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    timeZone: "UTC",
  });
}

export function formatIsoMonthShort(iso) {
  if (!iso) {
    return "";
  }
  const [y, m, d] = String(iso).split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d)).toLocaleDateString("en-US", {
    month: "short",
    timeZone: "UTC",
  });
}

export function wiScenarioKey(scenario) {
  if (!scenario) {
    return "";
  }
  return JSON.stringify({ ...scenario, id: 0 });
}

export function effectiveWhatIfList(scenarios = [], draft = null, committedKey = null) {
  const active = Array.isArray(scenarios) ? scenarios : [];
  if (!draft) {
    return active;
  }
  const key = wiScenarioKey(draft);
  if (committedKey && key === committedKey) {
    return active;
  }
  if (draft.type === "bill") {
    return active
      .filter((item) => !(item.type === "bill" && item.billId === draft.billId))
      .concat([draft]);
  }
  return active.concat([draft]);
}

function isPaydayInflow(row) {
  const amount = Number(row?.amount);
  if (!Number.isFinite(amount) || amount <= 0) {
    return false;
  }
  if (
    textMarksNonPayroll(row?.memo)
    || textMarksNonPayroll(row?.notes)
    || textMarksNonPayroll(row?.payee)
    || textMarksNonPayroll(row?.category)
  ) {
    return false;
  }
  const suggested = suggestIncomeType({
    amount,
    payee: row?.payee,
    category: row?.category,
    transferAccountId: row?.transfer_account_id,
    memo: row?.memo,
    notes: row?.notes,
  });
  if (row?.is_payday === true) {
    return true;
  }
  if (row?.is_payday === false) {
    return false;
  }
  const explicit = row?.income_type;
  if (explicit === "payroll" || explicit === "bonus") {
    return true;
  }
  if (explicit === "other" || explicit === "transfer" || explicit === "shared_bill") {
    return false;
  }
  return suggested === "payroll" || suggested === "bonus";
}

function normalizeUpcomingItems(upcoming = [], projectedOccurrences = [], today = "") {
  const merged = [];
  const seen = new Set();

  for (const row of upcoming || []) {
    if (!row || !row.date) {
      continue;
    }
    if (row.status === "cleared" || row.posted_on) {
      continue;
    }
    const amount = Number(row.amount);
    if (!Number.isFinite(amount) || amount === 0) {
      continue;
    }
    const id = row.id != null ? `up-${row.id}` : `up-${row.date}-${row.payee}-${amount}`;
    const dedup = row.scheduled_id != null
      ? `sched:${row.scheduled_id}:${row.date}`
      : `row:${id}`;
    if (seen.has(dedup)) {
      continue;
    }
    seen.add(dedup);
    merged.push({
      id,
      entryId: row.id ?? null,
      scheduledId: row.scheduled_id ?? null,
      date: row.date,
      day: dayOffset(today, row.date),
      payee: row.payee || "Scheduled item",
      name: row.payee || "Scheduled item",
      amount,
      amt: Math.abs(amount),
      category: row.category || "",
      memo: row.memo || row.notes || "",
      notes: row.notes || row.memo || "",
      income_type: row.income_type || null,
      is_payday: typeof row.is_payday === "boolean" ? row.is_payday : null,
      status: row.status || "planned",
      unmaterialized: false,
    });
  }

  let seq = 0;
  for (const row of projectedOccurrences || []) {
    if (!row || !row.date) {
      continue;
    }
    const amount = Number(row.amount);
    if (!Number.isFinite(amount) || amount === 0) {
      continue;
    }
    const dedup = row.scheduled_id != null
      ? `sched:${row.scheduled_id}:${row.date}`
      : `prev:${row.date}:${row.payee}:${amount}`;
    if (seen.has(dedup)) {
      continue;
    }
    seen.add(dedup);
    seq += 1;
    merged.push({
      id: `proj-${row.scheduled_id ?? seq}-${row.date}`,
      entryId: null,
      scheduledId: row.scheduled_id ?? null,
      date: row.date,
      day: dayOffset(today, row.date),
      payee: row.payee || "Scheduled item",
      name: row.payee || "Scheduled item",
      amount,
      amt: Math.abs(amount),
      category: row.category || "",
      memo: row.memo || row.notes || "",
      notes: row.notes || row.memo || "",
      income_type: row.income_type || null,
      is_payday: typeof row.is_payday === "boolean" ? row.is_payday : null,
      status: "planned",
      unmaterialized: true,
    });
  }

  return merged.sort((a, b) => a.date.localeCompare(b.date) || a.payee.localeCompare(b.payee));
}

export function resolveNextPayday({ today, paydayDates = [], items = [] }) {
  const candidates = new Set();
  for (const day of paydayDates || []) {
    if (day && (!today || day > today)) {
      candidates.add(day);
    }
  }
  for (const item of items || []) {
    if (item.date && (!today || item.date > today) && isPaydayInflow(item)) {
      candidates.add(item.date);
    }
  }
  const sorted = [...candidates].sort();
  return {
    nextPayday: sorted[0] || null,
    allPaydays: sorted,
  };
}

export function buildRunwaySeries({
  points = [],
  upcoming = [],
  projectedOccurrences = [],
  today,
  horizonDays = 14,
  available = null,
  paydayDates = [],
  floor = DEFAULT_CASH_FLOOR,
  whatIfScenarios = [],
  whatIfDraft = null,
  committedKey = null,
  previewPaidIds = new Set(),
}) {
  const floorNum = Number.isFinite(Number(floor)) ? Number(floor) : DEFAULT_CASH_FLOOR;
  const paidSet = previewPaidIds instanceof Set ? previewPaidIds : new Set(previewPaidIds || []);
  const anchor = today || points[0]?.date || new Date().toISOString().slice(0, 10);
  const items = normalizeUpcomingItems(upcoming, projectedOccurrences, anchor);
  const { nextPayday, allPaydays } = resolveNextPayday({
    today: anchor,
    paydayDates,
    items,
  });
  const paydaySet = new Set(allPaydays);
  const paydayDayIndex = nextPayday ? dayOffset(anchor, nextPayday) : null;
  const preEnd = paydayDayIndex != null && paydayDayIndex > 0
    ? paydayDayIndex - 1
    : horizonDays;
  const walkDays = Math.max(horizonDays, preEnd);

  const pointMap = new Map();
  for (const pt of points || []) {
    if (pt?.date && Number.isFinite(Number(pt.projected))) {
      pointMap.set(pt.date, Number(pt.projected));
    }
  }

  const opening = Number.isFinite(Number(available))
    ? Number(available)
    : pointMap.has(anchor)
      ? pointMap.get(anchor)
      : points[0] && Number.isFinite(Number(points[0].projected))
        ? Number(points[0].projected)
        : 0;

  const billsAll = items.filter((item) => item.amount < 0 && item.day != null && item.day >= 0);
  const inflowsAll = items.filter((item) => item.amount > 0 && item.day != null && item.day >= 0);
  const pointDates = [...pointMap.keys()].sort();
  const lastPointDate = pointDates.length ? pointDates[pointDates.length - 1] : "";

  // Walk through the chart horizon and the pre-payday window, whichever is longer.
  const rawBal = new Array(walkDays + 1);
  let lastKnown = opening;
  for (let d = 0; d <= walkDays; d += 1) {
    const iso = addUtcDays(anchor, d);
    if (pointMap.has(iso)) {
      lastKnown = pointMap.get(iso);
    } else if (!lastPointDate || iso > lastPointDate) {
      for (const item of items) {
        if (item.date === iso && Number.isFinite(item.amount)) {
          lastKnown += item.amount;
        }
      }
    }
    rawBal[d] = lastKnown;
  }

  // Apply preview-paid bills onto baseline (preview only)
  const paidDelta = new Array(walkDays + 1).fill(0);
  for (const bill of billsAll) {
    if (paidSet.has(bill.id) && bill.day >= 0 && bill.day <= walkDays) {
      paidDelta[bill.day] += bill.amt;
    }
  }
  const baselineSeries = [];
  let paidCarry = 0;
  for (let d = 0; d <= walkDays; d += 1) {
    paidCarry += paidDelta[d];
    const iso = addUtcDays(anchor, d);
    const dayBills = billsAll.filter((b) => b.day === d && !paidSet.has(b.id));
    const dayInflows = inflowsAll.filter((i) => i.day === d);
    const incomeTotal = dayInflows.reduce((sum, i) => sum + i.amount, 0);
    const paydayIncomeTotal = dayInflows
      .filter((i) => isPaydayInflow(i))
      .reduce((sum, i) => sum + i.amount, 0);
    const billOutTotal = dayBills.reduce((sum, b) => sum + b.amt, 0);
    baselineSeries.push({
      d,
      date: iso,
      bal: rawBal[d] + paidCarry,
      bills: dayBills,
      inflows: dayInflows,
      income: incomeTotal,
      paydayIncome: paydayIncomeTotal,
      spend: billOutTotal,
      isPayday: paydaySet.has(iso),
      wi: [],
    });
  }

  // Apply What-If scenarios (without double-counting live draft)
  const activeWi = effectiveWhatIfList(whatIfScenarios, whatIfDraft, committedKey);
  const billById = new Map(billsAll.map((b) => [b.id, b]));
  const effDayOf = (bill) => {
    const moved = activeWi.find((sc) => sc.type === "bill" && sc.billId === bill.id);
    if (!moved) {
      return bill.day;
    }
    if (moved.mode === "early") {
      return 0;
    }
    return Math.max(0, bill.day + Number(moved.shift || 0));
  };

  const wiDailyDelta = new Array(walkDays + 1).fill(0);
  const wiItemsByDay = Array.from({ length: walkDays + 1 }, () => []);
  const wiInByDay = new Array(walkDays + 1).fill(0);
  const wiOutByDay = new Array(walkDays + 1).fill(0);

  for (const sc of activeWi) {
    if (sc.type === "bill") {
      const target = billById.get(sc.billId);
      if (!target || paidSet.has(target.id)) {
        continue;
      }
      const orig = target.day;
      const next = effDayOf(target);
      if (orig === next) {
        continue;
      }
      if (orig >= 0 && orig <= walkDays) {
        wiDailyDelta[orig] += target.amt;
      }
      if (next >= 0 && next <= walkDays) {
        wiDailyDelta[next] -= target.amt;
        wiItemsByDay[next].push(sc);
      }
      continue;
    }
    const day = Number(sc.day ?? 0);
    const amt = Number(sc.amt ?? 0);
    if (!Number.isFinite(amt) || amt <= 0 || day < 0 || day > walkDays) {
      continue;
    }
    if (sc.type === "purchase" || sc.type === "debt") {
      wiDailyDelta[day] -= amt;
      wiOutByDay[day] += amt;
      wiItemsByDay[day].push(sc);
    } else if (sc.type === "income") {
      wiDailyDelta[day] += amt;
      wiInByDay[day] += amt;
      wiItemsByDay[day].push(sc);
    } else if (sc.type === "transfer") {
      if (sc.dir === "toSavings") {
        wiDailyDelta[day] -= amt;
        wiOutByDay[day] += amt;
      } else {
        wiDailyDelta[day] += amt;
        wiInByDay[day] += amt;
      }
      wiItemsByDay[day].push(sc);
    }
  }

  const walkedSeries = [];
  let wiCarry = 0;
  for (let d = 0; d <= walkDays; d += 1) {
    wiCarry += wiDailyDelta[d];
    const base = baselineSeries[d];
    const dayBills = billsAll.filter((b) => !paidSet.has(b.id) && effDayOf(b) === d);
    walkedSeries.push({
      ...base,
      bal: base.bal + wiCarry,
      bills: dayBills,
      income: base.income + wiInByDay[d],
      spend: dayBills.reduce((sum, b) => sum + b.amt, 0) + wiOutByDay[d],
      wi: wiItemsByDay[d],
    });
  }

  const findLow = (arr, endIdx) => {
    let low = arr[0];
    for (let i = 1; i <= endIdx && i < arr.length; i += 1) {
      if (arr[i].bal < low.bal) {
        low = arr[i];
      }
    }
    return low;
  };

  const prePaydayLow = findLow(walkedSeries, preEnd);
  const baselinePrePaydayLow = findLow(baselineSeries, preEnd);
  const series = walkedSeries.slice(0, horizonDays + 1);
  const chartBaseline = baselineSeries.slice(0, horizonDays + 1);
  const horizonLow = findLow(series, horizonDays);

  // Bills before payday: BOTH recurring scheduled outflows AND non-recurring planned ledger outflows (NMR-UI-032)
  const billsBeforePayday = billsAll.filter((bill) => {
    if (paidSet.has(bill.id)) {
      return false;
    }
    if (bill.date < anchor) {
      return false;
    }
    if (nextPayday) {
      return bill.date < nextPayday;
    }
    return bill.day <= horizonDays;
  });
  const billsBeforePaydayTotal = billsBeforePayday.reduce((sum, b) => sum + b.amt, 0);

  const nextPaydayAmount = nextPayday
    ? inflowsAll
      .filter((i) => i.date === nextPayday && isPaydayInflow(i))
      .reduce((sum, i) => sum + i.amount, 0)
    : 0;

  const safeToSpend = Math.max(0, prePaydayLow.bal - floorNum);
  const state = prePaydayLow.bal < floorNum
    ? "below"
    : prePaydayLow.bal - floorNum < 500
      ? "tight"
      : "ok";

  return {
    today: anchor,
    horizonDays,
    floor: floorNum,
    series,
    baselineSeries: chartBaseline,
    bills: billsAll,
    inflows: inflowsAll,
    nextPayday,
    paydayDayIndex,
    nextPaydayAmount,
    allPaydays,
    prePaydayLow,
    baselinePrePaydayLow,
    horizonLow,
    safeToSpend,
    billsBeforePayday,
    billsBeforePaydayTotal,
    hasWhatIf: activeWi.length > 0,
    state,
  };
}

export function niceStep(raw) {
  if (!Number.isFinite(raw) || raw <= 0) {
    return 500;
  }
  const p = 10 ** Math.floor(Math.log10(raw));
  const f = raw / p;
  return (f <= 1 ? 1 : f <= 2 ? 2 : f <= 2.5 ? 2.5 : f <= 5 ? 5 : 10) * p;
}

export function niceYAxis(minVal, maxVal, narrow = false) {
  const lowest = Math.min(minVal, maxVal, 0);
  let mn = Math.min(minVal, 0);
  let mx = Math.max(maxVal, 0);
  const pad = Math.max(300, (mx - mn) * 0.22);
  mn -= lowest < 0 ? pad : Math.max(60, (mx - mn) * 0.05);
  mx += pad * 0.6;
  const step = niceStep((mx - mn) / (narrow ? 4 : 5));
  const ticks = [];
  for (let v = Math.ceil(mn / step) * step; v <= mx; v += step) {
    if (Math.abs(v) < 1e-6) {
      continue;
    }
    ticks.push(Math.round(v * 100) / 100);
  }
  return { min: mn, max: mx, step, ticks };
}

export function formatAxisTick(value) {
  const abs = Math.abs(value);
  const text = abs >= 1000
    ? `$${Number((abs / 1000).toFixed(1))}k`
    : `$${Math.round(abs)}`;
  return (value < 0 ? "\u2212" : "") + text;
}

export function calculateDebtPayoff(debts = [], extraMonthly = 0, strategy = "avalanche") {
  const active = (debts || [])
    .filter((d) => d.status !== "paused" && d.status !== "paid_off" && Number(d.current_balance) > 0)
    .map((d) => ({
      id: d.id,
      bal: Number(d.current_balance) || 0,
      apr: (Number(d.apr) || 0) / 100,
      min: Math.max(1, Number(d.minimum_payment) || 0),
    }));

  const simulate = (extra) => {
    const ds = active.map((d) => ({ ...d }));
    let months = 0;
    const paidMonthById = {};
    while (ds.some((d) => d.bal > 0.005) && months < 600) {
      months += 1;
      for (const d of ds) {
        if (d.bal > 0) {
          d.bal += (d.bal * d.apr) / 12;
        }
      }
      let pool = Math.max(0, Number(extra) || 0);
      for (const d of ds) {
        if (d.bal > 0) {
          const pay = Math.min(d.min, d.bal);
          d.bal -= pay;
          pool += d.min - pay;
        }
      }
      const order = ds
        .filter((d) => d.bal > 0)
        .sort((a, b) => (strategy === "snowball" ? a.bal - b.bal : b.apr - a.apr));
      for (const d of order) {
        if (pool <= 0) {
          break;
        }
        const pay = Math.min(pool, d.bal);
        d.bal -= pay;
        pool -= pay;
      }
      for (const d of ds) {
        if (d.bal <= 0.005 && !paidMonthById[d.id]) {
          paidMonthById[d.id] = months;
        }
      }
    }
    return { months, paidMonthById };
  };

  if (!active.length) {
    return { months: 0, baseMonths: 0, monthsSaved: 0, paidMonthById: {} };
  }
  const base = simulate(0);
  const current = simulate(extraMonthly);
  return {
    months: current.months,
    baseMonths: base.months,
    monthsSaved: Math.max(0, base.months - current.months),
    paidMonthById: current.paidMonthById,
  };
}
