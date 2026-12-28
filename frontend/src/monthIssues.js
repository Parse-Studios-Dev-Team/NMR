import { coverReadyToAssignUse } from "./coverHonesty.js";
import { currentMonthKey } from "./selectedMonth.js";
import { moneyAssignedThisMonth } from "./tightEnvelope.js";

export function openMonthKey(now = new Date()) {
  return currentMonthKey(now);
}

export function formatIssueMoney(value) {
  const amount = Number(value);
  if (!Number.isFinite(amount)) {
    return String(value ?? "");
  }
  const abs = Math.abs(amount);
  const whole = Number.isInteger(abs);
  const formatted = abs.toLocaleString("en-US", {
    minimumFractionDigits: whole ? 0 : 2,
    maximumFractionDigits: 2,
  });
  return `$${formatted}`;
}

export function issueFillPercent(spent, assigned) {
  const spentAmount = Number(spent);
  const budget = Number(assigned);
  if (!Number.isFinite(spentAmount) || spentAmount <= 0) {
    return 0;
  }
  if (!Number.isFinite(budget) || budget <= 0) {
    return 150;
  }
  return (spentAmount / budget) * 100;
}

function isTransferEnvelope(envelope) {
  return String(envelope?.category ?? "")
    .trim()
    .toLowerCase() === "transfer";
}

export function monthIssues(envelopes = []) {
  return envelopes
    .filter((envelope) => Number(envelope.remaining) < 0 && !isTransferEnvelope(envelope))
    .map((envelope) => {
      const assigned = moneyAssignedThisMonth(envelope);
      const rolledIn = Number(envelope.rolled_in ?? 0);
      const extra = Number.isFinite(rolledIn) ? rolledIn : 0;
      const spent = Number(envelope.spent);
      const funded = assigned + extra;
      const overage = spent - funded;
      const readyToAssignUse = coverReadyToAssignUse({
        overage,
        spentCleared: envelope.spent_cleared,
        spentProcessing: envelope.spent_processing ?? 0,
        assigned,
        rolledIn: extra,
        category: envelope.category,
      });
      const issue = {
        id: `overspend:${envelope.category}`,
        kind: "overspend",
        category: envelope.category,
        overage,
        overageLabel: `Over by ${formatIssueMoney(overage)}`,
        why:
          extra !== 0
            ? `Budget ${formatIssueMoney(assigned)} + rolled-in ${formatIssueMoney(extra)} → spent ${formatIssueMoney(spent)}`
            : `Budget ${formatIssueMoney(assigned)} → spent ${formatIssueMoney(spent)}`,
        accent: "coral",
        fill: issueFillPercent(spent, funded),
      };
      if (readyToAssignUse != null) {
        issue.readyToAssignUse = readyToAssignUse;
      }
      return issue;
    })
    .sort((left, right) => right.overage - left.overage || left.category.localeCompare(right.category));
}
