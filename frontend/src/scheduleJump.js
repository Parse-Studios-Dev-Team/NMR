import { coerceMonthKey } from "./selectedMonth.js";

function ledgerSearch(params) {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value == null || value === "") {
      continue;
    }
    search.set(key, String(value));
  }
  return `/ledger?${search.toString()}`;
}

function monthOccurrences(templates, monthKey) {
  return (templates || [])
    .flatMap((template) =>
      (template?.occurrences || [])
        .filter((row) => row?.occurred_on?.startsWith(monthKey) && row.id != null)
        .map((row) => ({ template, occurrence: row })),
    )
    .sort((a, b) => String(a.occurrence.occurred_on).localeCompare(String(b.occurrence.occurred_on)));
}

export function scheduleDrawerJump({ debt, templates, accountId, monthKey } = {}) {
  if (debt) {
    if (debt.scheduled_id && debt.funding_account_id) {
      return {
        to: ledgerSearch({
          account_id: debt.funding_account_id,
          month: monthKey,
          debt_id: debt.id,
        }),
        label: "View planned minimum",
      };
    }
    return { to: "/?scheduled=1", label: "View scheduled list" };
  }

  const hit = monthOccurrences(templates, monthKey)[0];
  if (accountId && hit) {
    return {
      to: ledgerSearch({
        account_id: accountId,
        month: monthKey,
        entry: hit.occurrence.id,
      }),
      label: "View planned row",
    };
  }
  return { to: "/?scheduled=1", label: "View scheduled list" };
}

export function pickLedgerJumpEntry(entries, query = {}) {
  const entryId = query.entry ? Number(query.entry) : null;
  if (Number.isInteger(entryId)) {
    const match = (entries || []).find((row) => row.id === entryId);
    if (match) {
      return match.id;
    }
  }
  const debtId = query.debt_id;
  if (debtId) {
    const match = (entries || []).find(
      (row) => row.status === "planned" && String(row.debt_id) === String(debtId),
    );
    return match?.id;
  }
  return undefined;
}

export function shouldOpenScheduledList(searchParams) {
  return searchParams?.get("scheduled") === "1";
}

export function monthFromSearch(searchParams, fallback) {
  return coerceMonthKey(searchParams?.get("month"), fallback);
}
