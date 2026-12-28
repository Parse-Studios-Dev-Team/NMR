import {
  captionSharesLine,
  reconcileLine,
  reconcileSpending,
  spendingGroups,
  toCents,
} from "./spendingBudget.js";

test("reconcile subtracts overspent cents from envelope cents", () => {
  const result = reconcileSpending([
    { category: "Groceries", left: "3000.00", budget: "4000.00" },
    { category: "Dining", left: "44.30", budget: "80.00" },
    { category: "Medication", left: "-6.39", budget: "100.00" },
  ]);
  expect(result.inEnvelopesCents).toBe(304430);
  expect(result.overspentCents).toBe(639);
  expect(result.leftCents).toBe(303791);
  expect(result.inEnvelopesCents - result.overspentCents).toBe(result.leftCents);
  expect(result.budgetedCents).toBe(418000);
  expect(result.overs).toEqual([{ category: "Medication", cents: 639 }]);
  expect(result.readyToAssignCents).toBeUndefined();
});

test("reconcile line names one overspent category and hides when nothing is over", () => {
  const over = reconcileSpending([
    { category: "Groceries", left: "10.00", budget: "20.00" },
    { category: "Medication", left: "-6.39", budget: "100.00" },
  ]);
  expect(reconcileLine(over)).toBe(
    "$10.00 in envelopes − $6.39 over in Medication = $3.61 left",
  );
  const clear = reconcileSpending([
    { category: "Groceries", left: "10.00", budget: "20.00" },
  ]);
  expect(clear.overspentCents).toBe(0);
  expect(reconcileLine(clear)).toBeNull();
});

test("several overspent categories share one reconcile line", () => {
  const result = reconcileSpending([
    { category: "Groceries", left: "20.00", budget: "20.00" },
    { category: "Dining", left: "-2.00", budget: "40.00" },
    { category: "Medication", left: "-6.39", budget: "100.00" },
    { category: "Personal", left: "-1.50", budget: "10.00" },
  ]);
  expect(result.overspentCents).toBe(200 + 639 + 150);
  expect(result.leftCents).toBe(2000 - result.overspentCents);
  expect(reconcileLine(result)).toBe(
    "$20.00 in envelopes − $9.89 over in Dining, Medication, and Personal = $10.11 left",
  );
});

test("a row is hidden only when budget, spent, and left are all zero", () => {
  const base = [
    { category: "Groceries", assigned: "40.00", spent: "10.00", remaining: "30.00" },
    { category: "Housing", assigned: "100.00", spent: "0.00", remaining: "100.00" },
  ];
  const withBlanks = [
    ...base,
    { category: "Pet", assigned: "0.00", spent: "0.00", remaining: "0.00" },
    { category: "Insurance", assigned: "0.00", spent: "0.00", remaining: "0.00" },
  ];
  const shown = spendingGroups(withBlanks);
  const baseline = spendingGroups(base);
  expect([...shown.discretionary, ...shown.fixed].map((row) => row.category)).toEqual([
    "Groceries",
    "Housing",
  ]);
  expect(shown.reconcile).toEqual(baseline.reconcile);
  expect(shown.subtotalCents).toEqual(baseline.subtotalCents);
  expect(shown.reconcile.budgetedCents).toBe(toCents("140.00"));
  expect(shown.reconcile.leftCents).toBe(toCents("130.00"));
});

test("a zero budget with spending or a nonzero balance stays visible", () => {
  const groups = spendingGroups([
    { category: "Pet", assigned: "0.00", spent: "12.00", remaining: "-12.00" },
    { category: "Gifts", assigned: "0.00", spent: "0.00", remaining: "8.00" },
    { category: "Fun", assigned: "0.00", spent: "4.00", remaining: "0.00" },
  ]);
  expect(groups.discretionary.map((row) => row.category)).toEqual(["Pet", "Fun", "Gifts"]);
  expect(groups.discretionary[0].overspent).toBe(true);
  expect(groups.reconcile.overspentCents).toBe(toCents("12.00"));
  expect(groups.reconcile.leftCents).toBe(toCents("-4.00"));
  expect(groups.reconcile.budgetedCents).toBe(0);
  expect(groups.subtotalCents.discretionary).toBe(toCents("-4.00"));
});

test("ungrouped and overspent categories stay in discretionary, tightest first", () => {
  const groups = spendingGroups([
    { category: "Housing", assigned: "1000.00", spent: "1000.00", remaining: "0.00" },
    { category: "Groceries", assigned: "200.00", spent: "50.00", remaining: "150.00" },
    { category: "Medication", assigned: "100.00", spent: "106.39", remaining: "-6.39" },
    { category: "Utilities", assigned: "80.00", spent: "90.00", remaining: "-10.00" },
    { category: "Transfer", assigned: "0.00", spent: "300.00", remaining: "-300.00" },
    { category: "Income", assigned: "0.00", spent: "0.00", remaining: "0.00" },
  ]);
  expect(groups.discretionary.map((row) => row.category)).toEqual(["Medication", "Groceries"]);
  expect(groups.fixed.map((row) => row.category)).toEqual(["Utilities", "Housing"]);
  const shown = [...groups.discretionary, ...groups.fixed].map((row) => row.category);
  expect(shown).toContain("Medication");
  expect(shown).not.toContain("Transfer");
  expect(shown).not.toContain("Income");
  expect(groups.discretionary[0].overspent).toBe(true);
  expect(groups.discretionary[0].percent).toBe(100);
  expect(groups.subtotalCents.discretionary).toBe(toCents("150.00") + toCents("-6.39"));
  expect(groups.subtotalCents.fixed).toBe(toCents("-10.00"));
  expect(groups.reconcile.leftCents).toBe(
    groups.reconcile.inEnvelopesCents - groups.reconcile.overspentCents,
  );
});

test("ready to assign dot stays only when the caption fits on the amount line", () => {
  expect(
    captionSharesLine({ amountWidth: 180, hintWidth: 220, dotWidth: 16, gap: 8, containerWidth: 460 }),
  ).toBe(true);
  expect(
    captionSharesLine({ amountWidth: 180, hintWidth: 280, dotWidth: 16, gap: 8, containerWidth: 320 }),
  ).toBe(false);
  expect(
    captionSharesLine({ amountWidth: 200, hintWidth: 100, dotWidth: 12, gap: 8, containerWidth: 328 }),
  ).toBe(true);
  expect(
    captionSharesLine({ amountWidth: 200, hintWidth: 100, dotWidth: 12, gap: 8, containerWidth: 327 }),
  ).toBe(false);
});

test("ready to assign is not part of the spending reconcile", () => {
  const envelopes = [
    { category: "Groceries", assigned: "200.00", spent: "50.00", remaining: "150.00" },
    { category: "Medication", assigned: "100.00", spent: "106.39", remaining: "-6.39" },
  ];
  const first = spendingGroups(envelopes);
  const second = spendingGroups(envelopes);
  expect(second.reconcile).toEqual(first.reconcile);
  expect(first.reconcile.leftCents).toBe(toCents("150.00") - toCents("6.39"));
  expect(JSON.stringify(first)).not.toMatch(/3047/);
});
