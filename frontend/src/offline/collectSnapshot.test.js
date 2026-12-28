import { collectSnapshot } from "./collectSnapshot.js";

test("collectSnapshot stores balances, envelopes, tight warnings, and last synced", async () => {
  async function get(url) {
    if (url === "/api/accounts") {
      return { accounts: [{ id: 1, name: "Checking", type: "checking", active: true }] };
    }
    if (url === "/api/accounts/1/balance") {
      return { available: "4280.00", projected: "4000.00" };
    }
    if (url.startsWith("/api/envelopes")) {
      return {
        account_id: 1,
        month: "2026-09",
        ready_to_assign: "80.00",
        envelopes: [
          { category: "Groceries", assigned: "200.00", spent: "195.00", remaining: "5.00" },
          { category: "Dining", assigned: "100.00", spent: "98.00", remaining: "2.00" },
        ],
      };
    }
    throw new Error(`unexpected ${url}`);
  }

  const now = new Date("2026-09-04T20:12:00.000Z");
  const snap = await collectSnapshot({ get, now, month: "2026-09" });
  expect(snap.savedAt).toBe(now.toISOString());
  expect(snap.accounts.accounts[0].name).toBe("Checking");
  expect(snap.balances[1].available).toBe("4280.00");
  expect(snap.envelopes[1].ready_to_assign).toBe("80.00");
  expect(snap.warnings.tight.map((row) => row.category)).toEqual(["Groceries", "Dining"]);
});
