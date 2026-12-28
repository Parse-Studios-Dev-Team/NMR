// Display-only. Ready to assign already subtracts cash overspend once
// (budget_math: inflow − assigned − cash overspend). This does not write
// allocations. A planned hole that is not in that figure is covered from
// Ready to assign here, and only up to the unassigned dollars on hand.

function toCents(value) {
  if (typeof value === "number") {
    if (!Number.isFinite(value)) {
      return 0;
    }
    return Math.round(value * 100);
  }
  const text = String(value ?? "0").trim().replace(/[$,]/g, "");
  if (!text || text === "-" || text === ".") {
    return 0;
  }
  const negative = text.startsWith("-");
  const [wholeRaw, fracRaw = ""] = text.slice(negative ? 1 : 0).split(".");
  const whole = Number(wholeRaw || "0");
  const frac = Number((fracRaw + "00").slice(0, 2));
  if (!Number.isFinite(whole) || !Number.isFinite(frac)) {
    return 0;
  }
  const cents = whole * 100 + frac;
  return negative ? -cents : cents;
}

function formatCents(cents) {
  const amount = Number(cents);
  const negative = amount < 0;
  const abs = Math.abs(amount);
  const dollars = Math.floor(abs / 100);
  const frac = String(abs % 100).padStart(2, "0");
  return `${negative ? "-" : ""}$${dollars.toLocaleString("en-US")}.${frac}`;
}

function isTransfer(category) {
  return String(category ?? "").trim().toLowerCase() === "transfer";
}

function joinNames(names) {
  if (names.length <= 1) {
    return names[0] || "";
  }
  if (names.length === 2) {
    return `${names[0]} and ${names[1]}`;
  }
  return `${names.slice(0, -1).join(", ")}, and ${names[names.length - 1]}`;
}

function hasCashSplit(envelope) {
  return envelope?.spent_cleared != null || envelope?.spent_processing != null;
}

function cashOverAlreadyInReadyToAssign(envelope) {
  if (!hasCashSplit(envelope)) {
    return null;
  }
  const funded = toCents(envelope.assigned) + toCents(envelope.rolled_in || 0);
  const cash = toCents(envelope.spent_cleared || 0) + toCents(envelope.spent_processing || 0);
  return Math.max(0, cash - funded);
}

export function coverOverspendFromReadyToAssign({ envelopes = [], readyToAssign = "0" } = {}) {
  const ready = toCents(readyToAssign);
  const rows = (envelopes || []).map((envelope) => {
    const remaining = toCents(envelope?.remaining);
    const overage = remaining < 0 ? -remaining : 0;
    const transfer = isTransfer(envelope?.category);
    const already = transfer ? 0 : cashOverAlreadyInReadyToAssign(envelope);
    const fresh = transfer || already == null ? 0 : Math.max(0, overage - already);
    return { envelope, overage, fresh, transfer, remaining };
  });
  const ordered = [...rows].sort((left, right) =>
    String(left.envelope?.category).localeCompare(String(right.envelope?.category)),
  );
  let pool = Math.max(0, ready);
  let coveredFresh = 0;
  let shortfall = 0;
  const categories = {};
  for (const row of ordered) {
    const take = Math.min(row.fresh, pool);
    pool -= take;
    coveredFresh += take;
    const rowShort = row.fresh - take;
    shortfall += rowShort;
    const category = row.envelope?.category;
    categories[category] = {
      remainingCents: Math.max(0, row.remaining),
      overageCents: row.overage,
      shortfallCents: rowShort,
      spentCents: toCents(row.envelope?.spent),
      transfer: row.transfer,
    };
  }
  const spendableRemainingCents = Object.values(categories).reduce(
    (sum, row) => sum + row.remainingCents,
    0,
  );
  return {
    readyToAssignCents: ready - coveredFresh,
    shortfallCents: shortfall,
    coveredFreshCents: coveredFresh,
    spendableRemainingCents,
    categories,
  };
}

export function coverLine(cover) {
  if (!cover) {
    return null;
  }
  const overs = Object.entries(cover.categories || {})
    .filter(([, row]) => row.overageCents > 0 && !row.transfer)
    .sort(([left], [right]) => left.localeCompare(right));
  if (overs.length === 0) {
    return null;
  }
  const overCents = overs.reduce((sum, [, row]) => sum + row.overageCents, 0);
  const names = joinNames(overs.map(([category]) => category));
  const amount = formatCents(overCents);
  if (cover.shortfallCents > 0) {
    return `${amount} over in ${names} · short ${formatCents(cover.shortfallCents)}`;
  }
  if (cover.coveredFreshCents > 0) {
    return `${amount} over in ${names} · covered from Ready to Assign`;
  }
  return `${amount} over in ${names} · already in Ready to Assign`;
}

export function centsToAmount(cents) {
  const negative = cents < 0;
  const abs = Math.abs(cents);
  const dollars = Math.floor(abs / 100);
  const frac = String(abs % 100).padStart(2, "0");
  return `${negative ? "-" : ""}${dollars}.${frac}`;
}
