// Presentation-only. Mirrors leftover-discretionary bills in budget_math.py,
// plus Healthcare from the Option F lock. Does not change envelope remaining.
export const FIXED_OR_SCHEDULED_NAMES = new Set([
  "housing",
  "rent",
  "utilities",
  "internet",
  "phone",
  "insurance",
  "transfer",
  "debt",
  "subscriptions",
  "taxes",
  "savings",
  "income",
  "cash app payback",
  "healthcare",
  "health",
]);

function moneyNumber(value) {
  const amount = Number(value);
  return Number.isFinite(amount) ? amount : 0;
}

export function remainingBarPercent(remaining, assigned) {
  const assignedAmount = moneyNumber(assigned);
  if (assignedAmount <= 0) {
    return 0;
  }
  const left = Math.max(0, moneyNumber(remaining));
  return Math.min(100, (left / assignedAmount) * 100);
}

export function isFixedOrScheduled(envelope) {
  const kind = String(envelope?.kind ?? "")
    .trim()
    .toLowerCase();
  switch (kind) {
    case "fixed":
    case "scheduled":
    case "bill":
      return true;
    case "discretionary":
      return false;
    case "":
      break;
    default:
      break;
  }
  if (envelope?.fixed === true || envelope?.scheduled === true) {
    return true;
  }
  const name = String(envelope?.category ?? "")
    .trim()
    .toLowerCase();
  return FIXED_OR_SCHEDULED_NAMES.has(name);
}

function fundedRemaining(envelopes) {
  return (envelopes || [])
    .map((row) => ({
      category: row.category,
      remaining: moneyNumber(row.remaining),
      assigned: moneyNumber(row.assigned),
      kind: row.kind,
      fixed: row.fixed,
      scheduled: row.scheduled,
    }))
    .filter((row) => row.assigned > 0 && row.remaining >= 0)
    .sort((a, b) => a.remaining - b.remaining || a.category.localeCompare(b.category));
}

function asLeftRow(row) {
  return { category: row.category, remaining: row.remaining, assigned: row.assigned };
}

export function leftInEnvelopeColumns(envelopes) {
  const funded = fundedRemaining(envelopes);
  const discretionary = [];
  const fixed = [];
  for (const row of funded) {
    if (isFixedOrScheduled(row)) {
      fixed.push(asLeftRow(row));
    } else {
      discretionary.push(asLeftRow(row));
    }
  }
  return {
    discretionary,
    fixed,
    total: funded.reduce((sum, row) => sum + row.remaining, 0),
  };
}
