import { openMonthKey } from "../monthIssues.js";
import { isLeftover } from "../tightEnvelope.js";
import { liveFetcher } from "../utils/apiClient.js";

export async function collectSnapshot({ get = liveFetcher, now = new Date(), month = openMonthKey() } = {}) {
  const accounts = await get("/api/accounts");
  const balances = {};
  const envelopes = {};
  const tight = [];
  for (const account of accounts.accounts || []) {
    const balance = await get(`/api/accounts/${account.id}/balance`);
    const budget = await get(`/api/envelopes?account_id=${account.id}&month=${month}`);
    balances[account.id] = balance;
    envelopes[account.id] = budget;
    for (const row of budget.envelopes || []) {
      if (isLeftover(row)) {
        tight.push({ accountId: account.id, category: row.category, remaining: row.remaining });
      }
    }
  }
  return {
    version: 1,
    savedAt: now.toISOString(),
    accounts,
    balances,
    envelopes,
    month,
    warnings: { tight },
  };
}
