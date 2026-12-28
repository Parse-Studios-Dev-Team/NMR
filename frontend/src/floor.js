import { formatMoney, formatSignedMoney } from "./formatMoney.js";

const NOT_SPENDING = new Set(["transfer", "income"]);

export function isPersonalChecking(account) {
  return account?.name === "Personal Checking";
}

export function spendingRows(envelopes) {
  return (envelopes || [])
    .filter((row) => !NOT_SPENDING.has(String(row.category || "").trim().toLowerCase()))
    .map((row) => {
      const assigned = Number(row.assigned);
      const spent = Number(row.spent);
      const remaining = Number(row.remaining);
      const budget = Number.isFinite(assigned) ? assigned : 0;
      const spentAmount = Number.isFinite(spent) ? spent : 0;
      const left = Number.isFinite(remaining) ? remaining : budget - spentAmount;
      let percent = 0;
      if (budget > 0) {
        percent = Math.min(100, Math.max(0, (spentAmount / budget) * 100));
      } else if (spentAmount > 0) {
        percent = 100;
      }
      return {
        category: row.category,
        left,
        spent: spentAmount,
        budget,
        percent,
        activity: Array.isArray(row.activity) ? row.activity : [],
      };
    });
}

export function spendingTotals(rows) {
  return rows.reduce(
    (sum, row) => ({ left: sum.left + row.left, budget: sum.budget + row.budget }),
    { left: 0, budget: 0 },
  );
}

export function floorPercents(balance, marker, scaleMax) {
  const scale = Number(scaleMax);
  if (!Number.isFinite(scale) || scale <= 0) {
    return { fill: 0, marker: 0 };
  }
  return {
    fill: Math.min(100, Math.max(0, (Number(balance) / scale) * 100)),
    marker: Math.min(100, Math.max(0, (Number(marker) / scale) * 100)),
  };
}

export function formatTransferWhen(iso) {
  const date = new Date(`${iso}T00:00:00Z`);
  if (Number.isNaN(date.getTime())) {
    return iso;
  }
  const weekday = date.toLocaleDateString("en-US", { weekday: "short", timeZone: "UTC" });
  const month = date.toLocaleDateString("en-US", { month: "short", timeZone: "UTC" });
  return `${weekday} ${month} ${date.getUTCDate()}`;
}

export function formatPolicyDollars(value) {
  const amount = Number(value);
  if (!Number.isFinite(amount)) {
    return String(value ?? "");
  }
  const whole = Math.abs(amount - Math.round(amount)) < 0.001;
  const formatted = Math.abs(amount).toLocaleString("en-US", {
    minimumFractionDigits: whole ? 0 : 2,
    maximumFractionDigits: whole ? 0 : 2,
  });
  return `${amount < 0 ? "-" : ""}$${formatted}`;
}

export function sweepLine(reminder, threshold) {
  if (!reminder) {
    return null;
  }
  return `Checking is over ${formatPolicyDollars(threshold)} · ${reminder}`;
}

export function emergencyFloorLabel(amount) {
  return `Emergency target ${formatPolicyDollars(amount)}`;
}

export function cashFloorLabel(amount) {
  return `Cash Floor ${formatPolicyDollars(amount)}`;
}

export function sweepThresholdCaption(amount) {
  return `X Money sweep suggested at ${formatPolicyDollars(amount)} checking`;
}

export function floorStaysLine(amount) {
  return `Floor stays at ${formatMoney(amount)}`;
}

export function projectedFloorTitle(amount) {
  return `Projected Floor · ends at ${formatMoney(amount)}`;
}

export function transferReason(label) {
  const text = String(label || "").trim();
  return text ? `(${text})` : "";
}

export function transferTitle(amount, iso) {
  return `${formatSignedMoney(amount)} to Floor · ${formatTransferWhen(iso)}`;
}

export function openingRowCopy(opening, monthKey, projectedOpening) {
  if (!opening || opening.applies !== true) {
    return null;
  }
  const effective = String(opening.effective_on || "");
  const carried = new Date(`${effective}T00:00:00Z`);
  if (Number.isNaN(carried.getTime())) {
    return null;
  }
  const openingMonth = effective.slice(0, 7);
  const viewed = String(monthKey || openingMonth);
  if (viewed === openingMonth) {
    const prior = new Date(carried);
    prior.setUTCDate(1);
    prior.setUTCMonth(prior.getUTCMonth() - 1);
    const priorName = prior.toLocaleDateString("en-US", { month: "long", timeZone: "UTC" });
    return {
      title: `Opened ${formatMonthDay(effective)} at ${formatMoney(opening.amount)}, from ${priorName}`,
      detail: "",
      tag: "Opening",
    };
  }
  const [year, month] = viewed.split("-").map(Number);
  const monthName = new Date(Date.UTC(year, month - 1, 1)).toLocaleDateString("en-US", {
    month: "long",
    timeZone: "UTC",
  });
  const amount = projectedOpening != null && projectedOpening !== "" ? projectedOpening : opening.amount;
  return {
    title: `${monthName} opens at ${formatMoney(amount)}`,
    detail: "",
    tag: "Opening",
  };
}

export function floorAroundStep(points, stepDate, amount) {
  if (!points?.length || !stepDate) {
    return { before: null, after: null };
  }
  const index = points.findIndex((point) => point.date === stepDate);
  if (index < 0) {
    return { before: null, after: null };
  }
  const after = points[index].floor;
  if (index === 0) {
    const afterValue = Number(after);
    const stepValue = Number(amount);
    if (Number.isFinite(afterValue) && Number.isFinite(stepValue)) {
      return { before: (afterValue - stepValue).toFixed(2), after };
    }
    return { before: after, after };
  }
  return { before: points[index - 1].floor, after };
}

export function datedFloorSteps(transfers, projection) {
  const risen = new Set();
  const kept = [];
  for (const transfer of transfers || []) {
    const around = floorAroundStep(projection, transfer.scheduled_on, transfer.amount);
    const line = stepEffectLine(transfer.amount, around.before, around.after, transfer.scheduled_on);
    const landing = Number(around.after);
    const key = Number.isFinite(landing) ? landing.toFixed(2) : "";
    if (line.includes("rises to")) {
      if (key && risen.has(key)) {
        continue;
      }
      if (key) {
        risen.add(key);
      }
      kept.push(transfer);
      continue;
    }
    if (key && risen.has(key) && line.includes("stays")) {
      continue;
    }
    kept.push(transfer);
  }
  return kept;
}

export function stepEffectLine(amount, floorBefore, floorAfter, iso) {
  const before = Number(floorBefore);
  const after = Number(floorAfter);
  const same = Number.isFinite(before) && Number.isFinite(after) && Math.abs(before - after) < 0.001;
  const landing = same ? floorBefore : floorAfter;
  const effect = `${formatMoney(amount)} step, floor ${same ? "stays" : "rises to"} ${formatMoney(landing)}`;
  return iso ? `${effect} · ${formatTransferWhen(iso)}` : effect;
}

export function labelContradictsStep(label, amount, floorBefore, floorAfter) {
  const found = String(label || "").match(/\$\d[\d,]*(?:\.\d+)?/g) || [];
  if (!found.length) {
    return false;
  }
  const allowed = [amount, floorBefore, floorAfter]
    .map((value) => Number(value))
    .filter((value) => Number.isFinite(value));
  return found.some((token) => {
    const value = Number(token.replace(/[$,]/g, ""));
    return !allowed.some((ok) => Math.abs(ok - value) < 0.001);
  });
}

export function projectedAxisVisibility({
  pointCount,
  stepIndex,
  plotLeft = 54,
  plotRight = 350,
  gap = 56,
}) {
  if (stepIndex == null || stepIndex < 0 || pointCount < 2) {
    return { showStart: true, showEnd: true };
  }
  const xStep = plotLeft + (stepIndex / (pointCount - 1)) * (plotRight - plotLeft);
  return {
    showStart: Math.abs(xStep - plotLeft) >= gap,
    showEnd: Math.abs(xStep - plotRight) >= gap,
  };
}

export function formatMonthDay(iso) {
  const date = new Date(`${iso}T00:00:00Z`);
  if (Number.isNaN(date.getTime())) {
    return iso;
  }
  const month = date.toLocaleDateString("en-US", { month: "short", timeZone: "UTC" });
  return `${month} ${date.getUTCDate()}`;
}

function weekdayShort(iso) {
  const date = new Date(`${iso}T00:00:00Z`);
  return date.toLocaleDateString("en-US", { weekday: "short", timeZone: "UTC" });
}

export function trackDays(monthKey, anchorIso, extraIso) {
  const { count } = monthBounds(monthKey);
  const anchor = Number(String(anchorIso || "").slice(-2)) || 1;
  let start = anchor - 2;
  let end = anchor + 5;
  if (extraIso) {
    const extra = Number(String(extraIso).slice(-2));
    if (extra) {
      start = Math.min(start, extra);
      end = Math.max(end, extra);
    }
  }
  start = Math.max(1, start);
  end = Math.min(count, end);
  const days = [];
  for (let day = start; day <= end; day += 1) {
    const iso = isoFromDay(monthKey, day);
    days.push({ iso, day, weekday: weekdayShort(iso) });
  }
  return days;
}

export function timingCopy(timing) {
  if (timing === "done") {
    return { pill: "Done", waiting: null };
  }
  if (timing === "late") {
    return { pill: "Late", waiting: "Waiting For Bank Row" };
  }
  return { pill: "Scheduled", waiting: null };
}

export function monthBounds(monthKey) {
  const [year, month] = String(monthKey || "").split("-").map(Number);
  const last = new Date(Date.UTC(year, month, 0)).getUTCDate();
  const prefix = `${year}-${String(month).padStart(2, "0")}`;
  return {
    min: `${prefix}-01`,
    max: `${prefix}-${String(last).padStart(2, "0")}`,
    count: last,
  };
}

export function dayNumberFromRatio(ratio, count) {
  const clamped = Math.min(1, Math.max(0, Number(ratio) || 0));
  return Math.round(clamped * (count - 1)) + 1;
}

export function isoFromDay(monthKey, day) {
  const { count } = monthBounds(monthKey);
  const clamped = Math.min(count, Math.max(1, day));
  return `${monthKey}-${String(clamped).padStart(2, "0")}`;
}

export function everydayLeftLabel(total) {
  return formatMoney(total);
}
