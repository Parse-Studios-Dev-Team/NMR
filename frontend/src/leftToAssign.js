import { formatMoney } from "./formatMoney.js";
import { toCents } from "./spendingBudget.js";

function centsToAmount(cents) {
  const amount = Number(cents);
  const negative = amount < 0;
  const abs = Math.abs(amount);
  const dollars = Math.floor(abs / 100);
  const frac = String(abs % 100).padStart(2, "0");
  return `${negative ? "-" : ""}${dollars}.${frac}`;
}

function sumAssignedCents(envelopes) {
  return (envelopes || []).reduce((sum, row) => sum + toCents(row.assigned), 0);
}

function overBudgetCents(envelopes) {
  return (envelopes || []).reduce((sum, row) => {
    if (String(row.category || "").trim().toLowerCase() === "transfer") {
      return sum;
    }
    const left = toCents(row.remaining);
    return left < 0 ? sum - left : sum;
  }, 0);
}

function withRentHold(parts) {
  return {
    ...parts,
    heldForRent: "0.00",
  };
}

export function breakdownIdentityCents(parts) {
  return (
    toCents(parts.cashCarriedIn) +
    toCents(parts.incomeReceived) +
    toCents(parts.payStillExpected) -
    toCents(parts.setAside) -
    toCents(parts.overBudget) +
    toCents(parts.releasedUnused) -
    toCents(parts.heldForRent)
  );
}

export function breakdownSumsToLeft(parts) {
  return breakdownIdentityCents(parts) === toCents(parts.leftToAssign);
}

export function leftToAssignFromBudget(budget) {
  const server = budget?.left_to_assign_breakdown;
  if (server) {
    return withRentHold({
      cashCarriedIn: server.cash_carried_in ?? "0.00",
      incomeReceived: server.income_received ?? "0.00",
      payStillExpected: server.pay_still_expected ?? "0.00",
      setAside: server.set_aside ?? "0.00",
      overBudget: server.over_budget ?? "0.00",
      releasedUnused: server.released_unused ?? "0.00",
      leftToAssign: server.left_to_assign ?? budget?.ready_to_assign ?? "0.00",
      linkedTransferInflow: server.linked_transfer_inflow ?? "0.00",
      overBudgetCategories: server.over_budget_categories || [],
      source: "server",
    });
  }
  const leftToAssign = budget?.ready_to_assign ?? "0.00";
  const cashCarriedIn = budget?.from_last_month ?? "0.00";
  const payStillExpected = budget?.planned_income_in_ready_to_assign ?? "0.00";
  const setAsideCents = sumAssignedCents(budget?.envelopes);
  const overCents = overBudgetCents(budget?.envelopes);
  const receivedCents =
    toCents(leftToAssign) - toCents(cashCarriedIn) - toCents(payStillExpected) + setAsideCents + overCents;
  return withRentHold({
    cashCarriedIn,
    incomeReceived: centsToAmount(receivedCents),
    payStillExpected,
    setAside: centsToAmount(setAsideCents),
    overBudget: centsToAmount(overCents),
    releasedUnused: "0.00",
    leftToAssign,
    linkedTransferInflow: "0.00",
    overBudgetCategories: [],
    source: "fallback",
  });
}

export function linkedTransferGapCents(budget) {
  const parts = leftToAssignFromBudget(budget);
  if (parts.source !== "server" || budget?.month_income == null || budget.month_income === "") {
    return null;
  }
  return toCents(budget.month_income) - (toCents(parts.incomeReceived) + toCents(parts.payStillExpected));
}

export function whereComesFromHeading(amount) {
  const cents = toCents(amount);
  const negative = cents < 0;
  const dollars = Math.trunc(Math.abs(cents) / 100);
  const text = `$${dollars.toLocaleString("en-US")}`;
  return `Where ${negative ? `−${text}` : text} comes from`;
}

export function equationAmount(value, role) {
  const cents = toCents(value);
  if (cents === 0) {
    return "$0.00";
  }
  const text = formatMoney(Math.abs(cents) / 100);
  if (role === "total") {
    return cents < 0 ? `−${text}` : text;
  }
  if (role === "subtract") {
    return `−${text}`;
  }
  return cents < 0 ? `−${text}` : `+${text}`;
}

function plannedRow(row) {
  return row?.status === "planned" && !row.processing;
}

function plannedNote(envelope) {
  const reserved = `Reserved in ${envelope.category} · not an extra deduction`;
  if (envelope.assigned == null || envelope.assigned === "") {
    return reserved;
  }
  const planned = (envelope.activity || []).reduce((sum, row) => {
    if (!plannedRow(row)) {
      return sum;
    }
    return sum + Math.abs(toCents(row.amount));
  }, 0);
  if (planned > toCents(envelope.assigned)) {
    return `Planned in ${envelope.category} · ${formatMoney(envelope.assigned)} set aside`;
  }
  return reserved;
}

export function stillToCome(budget) {
  const items = [];
  for (const row of budget?.income_activity || []) {
    if (!plannedRow(row)) {
      continue;
    }
    items.push({
      id: `income-${row.occurred_on}-${row.payee || "income"}`,
      date: row.occurred_on,
      label: row.payee || "Income",
      note: "Already included in the month forecast",
      amount: row.amount,
      direction: "in",
    });
  }
  for (const envelope of budget?.envelopes || []) {
    for (const row of envelope.activity || []) {
      if (!plannedRow(row)) {
        continue;
      }
      items.push({
        id: `spend-${envelope.category}-${row.occurred_on}-${row.payee || envelope.category}`,
        date: row.occurred_on,
        label: row.payee || envelope.category,
        note: plannedNote(envelope),
        amount: row.amount,
        direction: "out",
      });
    }
  }
  items.sort((a, b) => String(a.date).localeCompare(String(b.date)) || a.label.localeCompare(b.label));
  return items;
}

export function formatPlanDate(iso) {
  const [year, month, day] = String(iso || "").split("-").map(Number);
  if (!year || !month || !day) {
    return String(iso || "");
  }
  const date = new Date(Date.UTC(year, month - 1, day));
  const label = date.toLocaleDateString("en-US", { month: "short", timeZone: "UTC" });
  return `${label} ${day}`;
}
