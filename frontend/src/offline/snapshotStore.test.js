import {
  SNAPSHOT_STORAGE_KEY,
  clearSnapshot,
  loadSnapshot,
  saveSnapshot,
  snapshotResponse,
} from "./snapshotStore.js";

const sample = {
  version: 1,
  savedAt: "2026-09-04T20:12:00.000Z",
  accounts: { accounts: [{ id: 1, name: "Checking", type: "checking", active: true }] },
  balances: { 1: { available: "4280.00", projected: "4000.00" } },
  envelopes: {
    1: {
      account_id: 1,
      month: "2026-09",
      ready_to_assign: "100.00",
      envelopes: [{ category: "Groceries", assigned: "200.00", spent: "190.00", remaining: "10.00" }],
    },
  },
  month: "2026-09",
  warnings: { tight: [{ accountId: 1, category: "Groceries", remaining: "10.00" }] },
};

test("save and load keep balances, budget, warnings, and last synced", () => {
  saveSnapshot(sample);
  expect(JSON.parse(localStorage.getItem(SNAPSHOT_STORAGE_KEY))).toEqual(sample);
  expect(loadSnapshot()).toEqual(sample);
});

test("clear removes the carried copy", () => {
  saveSnapshot(sample);
  clearSnapshot();
  expect(loadSnapshot()).toBeNull();
});

test("snapshot lookup serves accounts, balance, and envelopes for offline browse", () => {
  expect(snapshotResponse("/api/accounts", sample)).toEqual(sample.accounts);
  expect(snapshotResponse("/api/accounts/1/balance", sample)).toEqual(sample.balances[1]);
  expect(snapshotResponse("/api/envelopes?account_id=1&month=2026-09", sample)).toEqual(sample.envelopes[1]);
  expect(snapshotResponse("/api/ledger", sample)).toBeNull();
});
