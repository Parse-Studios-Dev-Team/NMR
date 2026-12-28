import { formatMoney } from "./formatMoney.js";
import { formatMonthName, formatMonthShort, monthRelation, shiftMonthKey } from "./selectedMonth.js";

export const SAFETY_FLOOR = 50;

function money(value) {
  return Number(value).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

export function formatFriendlyDate(iso) {
  if (!iso) {
    return "";
  }
  const [year, month, day] = String(iso).split("-").map(Number);
  if (!year || !month || !day) {
    return "";
  }
  const date = new Date(year, month - 1, day);
  const weekday = date.toLocaleDateString("en-US", { weekday: "short" });
  const monthDay = date.toLocaleDateString("en-US", { month: "short", day: "numeric" });
  return `${weekday} ${monthDay}`;
}

export function formatRegisterDate(iso) {
  const friendly = formatFriendlyDate(iso);
  const splitAt = friendly.indexOf(" ");
  if (splitAt < 0) {
    return friendly;
  }
  return `${friendly.slice(0, splitAt)}, ${friendly.slice(splitAt + 1)}`;
}

export function formatNextDipHero(projected, isoDate) {
  const amount = Number(projected);
  const friendly = formatFriendlyDate(isoDate);
  if (!Number.isFinite(amount) || !friendly) {
    return "—";
  }
  return `${formatMoney(amount)} · ${friendly}`;
}

export function formatAxisDate(iso, options = {}) {
  if (!iso) {
    return "";
  }
  const [year, month, day] = String(iso).split("-").map(Number);
  if (!year || !month || !day) {
    return "";
  }
  const format = { month: "short", day: "numeric" };
  if (options.year) {
    format.year = "numeric";
  }
  return new Date(year, month - 1, day).toLocaleDateString("en-US", format);
}

export function axisSpansYears(points = []) {
  if (points.length < 2) {
    return false;
  }
  return points[0].date.slice(0, 4) !== points[points.length - 1].date.slice(0, 4);
}

export function formatExactMoney(value) {
  const amount = Number(value);
  if (!Number.isFinite(amount)) {
    return "—";
  }
  const abs = Math.abs(amount);
  const sign = amount < 0 ? "-" : "";
  const whole = Number.isInteger(abs);
  const formatted = abs.toLocaleString("en-US", {
    minimumFractionDigits: whole ? 0 : 2,
    maximumFractionDigits: whole ? 0 : 2,
  });
  return `${sign}$${formatted}`;
}

export function formatSignedCompactMoney(value) {
  const amount = Number(value);
  if (!Number.isFinite(amount)) {
    return "—";
  }
  if (amount > 0) {
    return `+${formatCompactMoney(amount)}`;
  }
  if (amount < 0) {
    return `-${formatCompactMoney(Math.abs(amount))}`;
  }
  return formatCompactMoney(0);
}

export function formatCompactMoney(value) {
  const amount = Number(value);
  if (!Number.isFinite(amount)) {
    return "—";
  }
  const abs = Math.abs(amount);
  const sign = amount < 0 ? "-" : "";
  if (abs >= 1000) {
    const thousands = abs / 1000;
    const compact = thousands.toFixed(thousands >= 10 ? 0 : 1).replace(/\.0$/, "");
    return `${sign}$${compact}k`;
  }
  return formatExactMoney(amount);
}

function lowestPoint(points) {
  return points.reduce((best, point) => {
    const value = Number(point.projected);
    const bestValue = Number(best.projected);
    if (value < bestValue) {
      return point;
    }
    if (value === bestValue && point.date < best.date) {
      return point;
    }
    return best;
  });
}

export function inWindowLowPoint(points = [], lowPoint, { lookingBack = false, notBefore = null } = {}) {
  if (lookingBack) {
    return lowPoint || null;
  }
  const scoped = notBefore ? points.filter((point) => point.date >= notBefore) : points;
  if (!scoped.length) {
    if (lowPoint && (!notBefore || lowPoint.date >= notBefore)) {
      return lowPoint;
    }
    return null;
  }
  const plotted =
    lowPoint &&
    scoped.find(
      (point) => point.date === lowPoint.date && Number(point.projected) === Number(lowPoint.projected),
    );
  if (plotted) {
    return lowPoint;
  }
  return lowestPoint(scoped);
}

export function roomPointFromToday(points = [], today) {
  if (!today) {
    return null;
  }
  const scoped = points.filter((point) => point.date >= today);
  if (!scoped.length) {
    return null;
  }
  return lowestPoint(scoped);
}

export function forwardFirstNegative(points = [], firstNegative, notBefore) {
  if (firstNegative && (!notBefore || firstNegative.date >= notBefore)) {
    return firstNegative;
  }
  const point = points.find((row) => Number(row.projected) < 0);
  if (!point) {
    return null;
  }
  return { date: point.date, projected: point.projected };
}

export function cashFlowSolvencyLine({ lowPoint, firstNegative, windowStart, floor = SAFETY_FLOOR } = {}) {
  const dip = Number(lowPoint?.projected);
  const floorAmount = Number(floor);
  const floorLabel = formatExactMoney(Number.isFinite(floorAmount) ? floorAmount : SAFETY_FLOOR);
  if (firstNegative) {
    if (windowStart && firstNegative.date === windowStart) {
      return `Already below $0 (${firstNegative.projected})`;
    }
    return `${firstNegative.projected} on ${firstNegative.date}`;
  }
  if (Number.isFinite(dip) && dip < 0) {
    if (windowStart && lowPoint.date === windowStart) {
      return `Already below $0 (${lowPoint.projected})`;
    }
    return `${lowPoint.projected} on ${lowPoint.date}`;
  }
  if (Number.isFinite(dip) && lowPoint?.date) {
    return `Floor on ${formatAxisDate(lowPoint.date)} · ${floorLabel}`;
  }
  return `Floor on ${formatAxisDate(windowStart)} · ${floorLabel}`;
}

export function cashFlowStoryChips({
  start,
  lowPoint,
  roomPoint,
  lookingBack = false,
  floor = SAFETY_FLOOR,
  roomFloor = floor,
}) {
  if (!start || !lowPoint) {
    return [];
  }
  const floorAmount = Number.isFinite(Number(floor)) ? Number(floor) : SAFETY_FLOOR;
  const roomFloorAmount = Number.isFinite(Number(roomFloor)) ? Number(roomFloor) : floorAmount;
  const roomSource = roomPoint === undefined ? lowPoint : roomPoint;
  const room = roomSource ? roomToSpend(roomSource.projected, roomFloorAmount) : 0;
  const dip = Number(roomSource?.projected);
  let roomValue = roomSource ? formatExactMoney(room) : "—";
  let roomDetail = "At floor";
  if (!roomSource) {
    roomDetail = "From today";
  } else if (room > 0) {
    roomDetail = "Above floor";
  } else if (Number.isFinite(dip) && dip < roomFloorAmount) {
    roomDetail = "Below floor";
  }
  return [
    {
      id: "start",
      label: "START",
      value: formatCompactMoney(start.projected),
      detail: formatFriendlyDate(start.date),
      accent: "ink",
    },
    {
      id: "next-dip",
      label: lookingBack ? "LOW POINT" : "NEXT DIP",
      value: formatFriendlyDate(lowPoint.date),
      detail: formatExactMoney(lowPoint.projected),
      accent: "coral",
    },
    {
      id: "room",
      label: "ROOM",
      value: roomValue,
      detail: roomDetail,
      accent: "teal",
    },
    {
      id: "floor",
      label: "FLOOR",
      value: formatExactMoney(floorAmount),
      detail: `On ${formatAxisDate(lowPoint.date)}`,
      accent: "yellow",
    },
  ];
}

export function roomToSpend(nextDip, floor = SAFETY_FLOOR) {
  const dip = Number(nextDip);
  if (!Number.isFinite(dip)) {
    return 0;
  }
  return Math.max(0, dip - floor);
}

export function unscheduledRemaining(envelopes = []) {
  const rows = [];
  for (const envelope of envelopes) {
    const remaining = Number(envelope.remaining);
    if (!Number.isFinite(remaining) || remaining <= 0) {
      continue;
    }
    const planned = Number(envelope.spent_planned ?? 0);
    const hasPlanned = (envelope.activity || []).some((row) => row.status === "planned");
    if ((Number.isFinite(planned) && planned > 0) || hasPlanned) {
      continue;
    }
    rows.push({ category: envelope.category, remaining });
  }
  if (!rows.length) {
    return { leftover: 0, highlight: null };
  }
  const leftover = rows.reduce((sum, row) => sum + row.remaining, 0);
  const highlight = [...rows].sort((left, right) => {
    if (right.remaining !== left.remaining) {
      return right.remaining - left.remaining;
    }
    return String(left.category).localeCompare(String(right.category));
  })[0];
  return { leftover, highlight };
}

export function scheduledClimb(points = []) {
  if (points.length < 2) {
    return 0;
  }
  const start = Number(points[0].projected);
  const end = Number(points[points.length - 1].projected);
  if (!Number.isFinite(start) || !Number.isFinite(end)) {
    return 0;
  }
  return end - start;
}

export function cashFlowHonestyChip({
  unstarted = false,
  climb,
  leftover,
  highlight,
} = {}) {
  if (unstarted) {
    return { kind: "unstarted", text: "Month not started" };
  }
  const leftoverN = Number(leftover);
  if (!Number.isFinite(leftoverN) || leftoverN <= 0) {
    return null;
  }
  const leftoverLabel = formatExactMoney(leftoverN);
  const climbLabel = formatSignedCompactMoney(climb);
  const highlightRemaining = Number(highlight?.remaining);
  const highlightText =
    highlight?.category && Number.isFinite(highlightRemaining) && highlightRemaining > 0
      ? ` (${formatExactMoney(highlightRemaining)} ${highlight.category})`
      : "";
  return {
    kind: "leftover",
    text: `${climbLabel} climb ignores ${leftoverLabel} leftover in envelopes this month${highlightText}.`,
  };
}

export function leftoverStory(leftover, nextDip, floor = SAFETY_FLOOR) {
  const leftoverN = Number(leftover);
  if (!Number.isFinite(leftoverN) || leftoverN <= 0) {
    return null;
  }
  const room = roomToSpend(nextDip, floor);
  const roomText = money(room);
  const leftoverText = money(leftoverN);
  if (leftoverN <= room) {
    return {
      leftover: leftoverText,
      room: roomText,
      kind: "fits",
      roomLabel: `Room to spend · $${roomText}`,
      leftoverLabel: `Leftover envelopes · $${leftoverText} — fits`,
    };
  }
  return {
    leftover: leftoverText,
    room: roomText,
    kind: "breach",
    roomLabel: `Room to spend · $${roomText}`,
    leftoverLabel: `Leftover would breach floor by $${money(leftoverN - room)}`,
  };
}

export function monthEndPointInWindow(points, todayIso) {
  if (!points?.length || !todayIso) {
    return null;
  }
  const [year, month] = String(todayIso).split("-");
  const prefix = `${year}-${month}`;
  const inMonth = points.filter((point) => point.date.startsWith(prefix));
  return inMonth.length ? inMonth[inMonth.length - 1] : null;
}

export function monthEndBudgetCallout({ points, envelopeRemaining, todayIso }) {
  const monthEnd = monthEndPointInWindow(points, todayIso);
  if (!monthEnd || envelopeRemaining == null) {
    return null;
  }
  const scheduled = Number(monthEnd.projected);
  const remaining = Number(envelopeRemaining);
  if (!Number.isFinite(scheduled) || !Number.isFinite(remaining) || remaining <= 0) {
    return null;
  }
  return {
    dateLabel: formatFriendlyDate(monthEnd.date),
    scheduledLabel: formatExactMoney(scheduled),
    fullBudgetLabel: formatExactMoney(scheduled - remaining),
  };
}

export function formatMonthEndBudgetCallout(callout) {
  if (!callout) {
    return null;
  }
  return `${callout.dateLabel} if everything hits: Scheduled ${callout.scheduledLabel} · With full budget ~${callout.fullBudgetLabel}`;
}

export function extraFromPriorMonth(monthKey) {
  if (!monthKey) {
    return "Extra";
  }
  const priorShort = formatMonthShort(shiftMonthKey(monthKey, -1));
  return priorShort ? `Extra · from ${priorShort}` : "Extra";
}

function housingEnvelope(envelopes = []) {
  return envelopes.find((row) => String(row.category).toLowerCase() === "housing");
}

export function housingLeftoverThatRolls(envelopes = []) {
  const housing = housingEnvelope(envelopes);
  if (!housing) {
    return 0;
  }
  const originally = Number(housing.originally_budgeted ?? 0);
  const added = Number(housing.added_mid_month ?? 0);
  const spent = Number(housing.spent ?? 0);
  if (![originally, added, spent].every(Number.isFinite)) {
    return 0;
  }
  return Math.max(0, originally + added - spent);
}

export function nextHousingRolledIn(envelopes = []) {
  const housing = housingEnvelope(envelopes);
  if (!housing) {
    return 0;
  }
  const rolledIn = Number(housing.rolled_in);
  return Number.isFinite(rolledIn) ? rolledIn : 0;
}

export function closedMonthLeftoverCaption(historyImported = false) {
  return historyImported ? "Historical leftover · read-only" : "Carried after close · read-only";
}

export function closedHousingExtraSubtitle(monthKey, envelopes = [], { nextRolledIn } = {}) {
  if (!monthKey || housingLeftoverThatRolls(envelopes) <= 0) {
    return undefined;
  }
  const remaining = Number(housingEnvelope(envelopes)?.remaining);
  if (Number.isFinite(remaining) && remaining > 0) {
    return undefined;
  }
  const rolledIn = Number(nextRolledIn);
  if (!Number.isFinite(rolledIn)) {
    return undefined;
  }
  if (rolledIn > 0) {
    const nextShort = formatMonthShort(shiftMonthKey(monthKey, 1));
    if (!nextShort) {
      return undefined;
    }
    return `Housing leftover went to ${nextShort} as Ready to assign`;
  }
  const thisShort = formatMonthShort(monthKey);
  if (!thisShort) {
    return undefined;
  }
  return `Housing leftover stayed in ${thisShort} as leftover Ready to assign`;
}

export function leftoverDrawerSubtitle(canWrite, { openMonth = true } = {}) {
  if (!openMonth) {
    return "Leftover is for the open calendar month — not this one.";
  }
  return canWrite ? "Remaining you can return to Ready to assign" : undefined;
}

export function issuesStripHeading(monthKey, now = new Date()) {
  return monthRelation(monthKey, now) === "current" ? "This month" : formatMonthName(monthKey);
}

export function homeReadyToAssignHint(monthKey, now = new Date()) {
  if (monthRelation(monthKey, now) === "current") {
    return "Budget dollars not yet put into envelopes this month";
  }
  return `Budget dollars not yet put into envelopes in ${formatMonthName(monthKey)}`;
}

export function homeOverassignedHint(monthKey, now = new Date()) {
  if (monthRelation(monthKey, now) === "current") {
    return "Over-assigned this month · covering overspend";
  }
  return `Over-assigned in ${formatMonthName(monthKey)} · covering overspend`;
}
