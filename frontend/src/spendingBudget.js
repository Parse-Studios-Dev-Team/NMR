import { spendingRows } from "./floor.js";
import { isFixedOrScheduled } from "./spentByEnvelope.js";

export function toCents(value) {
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

export function formatCents(cents) {
  const amount = Number(cents);
  const negative = amount < 0;
  const abs = Math.abs(amount);
  const dollars = Math.floor(abs / 100);
  const frac = String(abs % 100).padStart(2, "0");
  return `${negative ? "-" : ""}$${dollars.toLocaleString("en-US")}.${frac}`;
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

export function reconcileSpending(rows) {
  let inEnvelopesCents = 0;
  let overspentCents = 0;
  let budgetedCents = 0;
  const overs = [];
  for (const row of rows || []) {
    const left = toCents(row.left);
    budgetedCents += toCents(row.budget);
    if (left < 0) {
      overspentCents += -left;
      overs.push({ category: row.category, cents: -left });
    } else {
      inEnvelopesCents += left;
    }
  }
  return {
    inEnvelopesCents,
    overspentCents,
    leftCents: inEnvelopesCents - overspentCents,
    budgetedCents,
    overs,
  };
}

export function reconcileLine(reconcile) {
  if (!reconcile || reconcile.overspentCents <= 0) {
    return null;
  }
  const names = reconcile.overs.map((row) => row.category);
  return `${formatCents(reconcile.inEnvelopesCents)} in envelopes − ${formatCents(reconcile.overspentCents)} over in ${joinNames(names)} = ${formatCents(reconcile.leftCents)} left`;
}

function byTightest(a, b) {
  return a.left - b.left || String(a.category).localeCompare(String(b.category));
}

function isUnallocated(row) {
  return toCents(row.budget) === 0 && toCents(row.spent) === 0 && toCents(row.left) === 0;
}

export function spendingGroups(envelopes) {
  const discretionary = [];
  const fixed = [];
  for (const row of spendingRows(envelopes)) {
    const item = {
      ...row,
      overspent: row.left < 0,
      percent: row.left < 0 ? 100 : row.percent,
    };
    if (isFixedOrScheduled(row)) {
      fixed.push(item);
    } else {
      discretionary.push(item);
    }
  }
  discretionary.sort(byTightest);
  fixed.sort(byTightest);
  const ordered = [...discretionary, ...fixed];
  return {
    discretionary: discretionary.filter((row) => !isUnallocated(row)),
    fixed: fixed.filter((row) => !isUnallocated(row)),
    reconcile: reconcileSpending(
      ordered.map((row) => ({ category: row.category, left: row.left, budget: row.budget })),
    ),
    subtotalCents: {
      discretionary: discretionary.reduce((sum, row) => sum + toCents(row.left), 0),
      fixed: fixed.reduce((sum, row) => sum + toCents(row.left), 0),
    },
  };
}

export function captionSharesLine({ amountWidth, hintWidth, dotWidth, gap, containerWidth }) {
  if (!containerWidth) {
    return true;
  }
  return amountWidth + hintWidth + dotWidth + gap * 2 <= containerWidth + 0.5;
}

export function readyToAssignCopy(amount) {
  if (amount == null || amount === "") {
    return null;
  }
  const cents = toCents(amount);
  if (cents === 0) {
    return {
      text: `Ready to Assign ${formatCents(0)}`,
      hint: "All assigned",
      tone: "balanced",
    };
  }
  if (cents < 0) {
    return {
      text: `Ready to Assign ${formatCents(cents)}`,
      hint: "Over-assigned · covering overspend",
      tone: "over",
    };
  }
  return {
    text: `Ready to Assign ${formatCents(cents)}`,
    hint: "Unassigned · not in any envelope",
    tone: "open",
  };
}
