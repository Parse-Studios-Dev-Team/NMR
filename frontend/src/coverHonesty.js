export const COVER_EMPTY_HINT =
  "Ready to assign is empty. Cover does not spend it — overspend is already counted this month.";

export const COVER_OVERASSIGNED_HINT =
  "Ready to assign is over-assigned. Cover does not spend it — overspend is already counted this month.";

export const COVER_THIN_HINT =
  "Cover uses the overspend path. It does not spend Ready to assign.";

export const COVER_UNCHANGED_HINT =
  "Ready to assign does not change. This overspend is already counted this month.";

function asMoney(value) {
  const amount = Number(value);
  if (!Number.isFinite(amount)) {
    return null;
  }
  return amount;
}

function cents(value) {
  const amount = asMoney(value);
  if (amount == null) {
    return null;
  }
  return Math.round(amount * 100);
}

function dollars(value) {
  return (value / 100).toFixed(2);
}

function isTransferCategory(category) {
  return String(category ?? "")
    .trim()
    .toLowerCase() === "transfer";
}

export function coverReadyToAssignUse({
  overage,
  spentCleared,
  spentProcessing = 0,
  assigned = 0,
  rolledIn = 0,
  category,
} = {}) {
  const need = cents(overage);
  if (need == null || need <= 0) {
    return null;
  }
  if (spentCleared == null || spentCleared === "") {
    return null;
  }
  if (isTransferCategory(category)) {
    return need / 100;
  }
  const funded = (cents(assigned) ?? 0) + (cents(rolledIn) ?? 0);
  const cash = (cents(spentCleared) ?? 0) + (cents(spentProcessing) ?? 0);
  const cashHole = Math.max(0, Math.min(need, cash - funded));
  return (need - cashHole) / 100;
}

function coverLabel(need, uses) {
  const base = `Cover $${need.toFixed(2)}`;
  if (uses == null) {
    return base;
  }
  if (uses <= 0) {
    return `${base} (Ready to assign unchanged)`;
  }
  if (uses + 0.001 < need) {
    return `${base} (uses $${uses.toFixed(2)} of Ready to assign)`;
  }
  return base;
}

function knownUse(readyToAssignUse) {
  if (readyToAssignUse == null || readyToAssignUse === "") {
    return null;
  }
  return asMoney(readyToAssignUse);
}

export function coverPresentation({ overage, readyToAssign, readyToAssignUse } = {}) {
  const need = asMoney(overage);
  if (need == null || need <= 0) {
    return null;
  }
  const uses = knownUse(readyToAssignUse);
  if (readyToAssign == null || readyToAssign === "") {
    return {
      kind: "funded",
      enabled: true,
      label: coverLabel(need, uses),
      hint: hintForKnownUse(need, uses, null),
    };
  }
  const rta = asMoney(readyToAssign);
  if (rta == null || rta <= 0) {
    return {
      kind: "empty",
      enabled: false,
      label: `Cover $${need.toFixed(2)}`,
      hint: rta != null && rta < 0 ? COVER_OVERASSIGNED_HINT : COVER_EMPTY_HINT,
    };
  }
  if (uses == null) {
    if (rta < need) {
      return { kind: "thin", enabled: true, label: coverLabel(need, uses), hint: COVER_THIN_HINT };
    }
    return { kind: "funded", enabled: true, label: coverLabel(need, uses), hint: null };
  }
  return {
    kind: uses > 0 && rta + 0.001 < uses && uses + 0.001 >= need ? "thin" : "funded",
    enabled: true,
    label: coverLabel(need, uses),
    hint: hintForKnownUse(need, uses, rta),
  };
}

function hintForKnownUse(need, uses, rta) {
  if (uses == null) {
    return null;
  }
  if (uses <= 0) {
    return COVER_UNCHANGED_HINT;
  }
  if (uses + 0.001 < need) {
    const already = dollars(Math.round(need * 100) - Math.round(uses * 100));
    return `Uses $${uses.toFixed(2)} of Ready to assign. $${already} is already out of it.`;
  }
  if (rta != null && rta + 0.001 < uses) {
    return `Uses $${uses.toFixed(2)} of Ready to assign.`;
  }
  return null;
}
