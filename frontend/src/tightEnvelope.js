/** Remaining at or below this fraction of money assigned this month is low. */
export const TIGHT_REMAINING_FRACTION = 0.1;
export const LOW_REMAINING_FRACTION = TIGHT_REMAINING_FRACTION;

export function moneyAssignedThisMonth(envelope) {
  if (envelope.originally_budgeted != null || envelope.added_mid_month != null) {
    return Number(envelope.originally_budgeted ?? 0) + Number(envelope.added_mid_month ?? 0);
  }
  return Number(envelope.assigned);
}

export function envelopeStatus(envelope) {
  const remaining = Number(envelope.remaining);
  const assigned = moneyAssignedThisMonth(envelope);
  if (remaining < 0) {
    return "Overspent";
  }
  if (assigned > 0 && remaining === 0) {
    return "Allocated";
  }
  if (assigned > 0 && remaining <= assigned * LOW_REMAINING_FRACTION) {
    return "Low";
  }
  return "On track";
}

/** Home Leftover drawer: remaining > 0 but low. Overspent and Allocated are not leftover. */
export function isLeftover(envelope) {
  return envelopeStatus(envelope) === "Low";
}

export function leftoverAssignedAfterTrim(envelope) {
  return (Number(envelope.assigned) - Number(envelope.remaining)).toFixed(2);
}
