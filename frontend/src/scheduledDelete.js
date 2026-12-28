export const SCHEDULED_ROW_DELETE_MESSAGE =
  "This is a scheduled transaction — you can't delete it directly. Delete the schedule first.";

export function scheduleDeleteHref({ scheduledId, accountId } = {}) {
  const params = new URLSearchParams();
  params.set("scheduled", "1");
  if (scheduledId != null && scheduledId !== "") {
    params.set("schedule", String(scheduledId));
  }
  if (accountId != null && accountId !== "") {
    params.set("account_id", String(accountId));
  }
  return `/?${params.toString()}`;
}

export function scheduledDeleteBlock(detail) {
  if (!detail || typeof detail !== "object" || Array.isArray(detail)) {
    return null;
  }
  if (detail.message !== SCHEDULED_ROW_DELETE_MESSAGE || detail.scheduled_id == null) {
    return null;
  }
  return {
    scheduledId: detail.scheduled_id,
    accountId: detail.account_id,
  };
}
