import { coverLine, coverOverspendFromReadyToAssign } from "./overspendCover.js";

function cents(amount) {
  return Math.round(Number(amount) * 100);
}

test("underspent remaining stays positive and ready to assign is unchanged", () => {
  const result = coverOverspendFromReadyToAssign({
    readyToAssign: "100.00",
    envelopes: [
      { category: "Groceries", assigned: "400.00", spent: "150.00", remaining: "250.00", spent_cleared: "150.00" },
    ],
  });
  expect(result.categories.Groceries.remainingCents).toBe(cents("250.00"));
  expect(result.categories.Groceries.overageCents).toBe(0);
  expect(result.categories.Groceries.spentCents).toBe(cents("150.00"));
  expect(result.readyToAssignCents).toBe(cents("100.00"));
  expect(result.shortfallCents).toBe(0);
  expect(coverLine(result)).toBeNull();
});

test("exactly spent remaining stays zero", () => {
  const result = coverOverspendFromReadyToAssign({
    readyToAssign: "40.00",
    envelopes: [
      { category: "Rent", assigned: "1000.00", spent: "1000.00", remaining: "0.00", spent_cleared: "1000.00" },
    ],
  });
  expect(result.categories.Rent.remainingCents).toBe(0);
  expect(result.categories.Rent.overageCents).toBe(0);
  expect(result.readyToAssignCents).toBe(cents("40.00"));
  expect(result.shortfallCents).toBe(0);
});

test("two dollars over that is not already in ready to assign reduces it once and floors remaining", () => {
  const result = coverOverspendFromReadyToAssign({
    readyToAssign: "5.00",
    envelopes: [
      {
        category: "Dining",
        assigned: "10.00",
        spent: "12.00",
        remaining: "-2.00",
        spent_cleared: "10.00",
        spent_planned: "2.00",
        spent_processing: "0.00",
      },
    ],
  });
  expect(result.categories.Dining.remainingCents).toBe(0);
  expect(result.categories.Dining.overageCents).toBe(cents("2.00"));
  expect(result.categories.Dining.spentCents).toBe(cents("12.00"));
  expect(result.readyToAssignCents).toBe(cents("3.00"));
  expect(result.shortfallCents).toBe(0);
  expect(coverLine(result)).toBe("$2.00 over in Dining · covered from Ready to Assign");
});

test("cash overspend already inside ready to assign is not subtracted again", () => {
  const result = coverOverspendFromReadyToAssign({
    readyToAssign: "8.00",
    envelopes: [
      {
        category: "Dining",
        assigned: "10.00",
        spent: "12.00",
        remaining: "-2.00",
        spent_cleared: "12.00",
        spent_planned: "0.00",
        spent_processing: "0.00",
      },
    ],
  });
  expect(result.categories.Dining.remainingCents).toBe(0);
  expect(result.categories.Dining.overageCents).toBe(cents("2.00"));
  expect(result.categories.Dining.spentCents).toBe(cents("12.00"));
  expect(result.readyToAssignCents).toBe(cents("8.00"));
  expect(result.shortfallCents).toBe(0);
  expect(result.readyToAssignCents).not.toBe(cents("6.00"));
  expect(coverLine(result)).toBe("$2.00 over in Dining · already in Ready to Assign");
});

test("several categories over draw the same ready to assign once", () => {
  const result = coverOverspendFromReadyToAssign({
    readyToAssign: "10.00",
    envelopes: [
      {
        category: "Groceries",
        assigned: "20.00",
        spent: "23.00",
        remaining: "-3.00",
        spent_cleared: "20.00",
        spent_planned: "3.00",
      },
      {
        category: "Dining",
        assigned: "8.00",
        spent: "10.00",
        remaining: "-2.00",
        spent_cleared: "8.00",
        spent_planned: "2.00",
      },
      {
        category: "Buffer",
        assigned: "50.00",
        spent: "0.00",
        remaining: "50.00",
        spent_cleared: "0.00",
      },
    ],
  });
  expect(result.categories.Dining.remainingCents).toBe(0);
  expect(result.categories.Groceries.remainingCents).toBe(0);
  expect(result.categories.Buffer.remainingCents).toBe(cents("50.00"));
  expect(result.categories.Dining.overageCents).toBe(cents("2.00"));
  expect(result.categories.Groceries.overageCents).toBe(cents("3.00"));
  expect(result.readyToAssignCents).toBe(cents("5.00"));
  expect(result.shortfallCents).toBe(0);
  expect(result.coveredFreshCents).toBe(cents("5.00"));
});

test("unassigned smaller than the overage shows the shortfall and does not invent funds", () => {
  const result = coverOverspendFromReadyToAssign({
    readyToAssign: "1.00",
    envelopes: [
      {
        category: "Dining",
        assigned: "10.00",
        spent: "12.00",
        remaining: "-2.00",
        spent_cleared: "10.00",
        spent_planned: "2.00",
      },
    ],
  });
  expect(result.categories.Dining.remainingCents).toBe(0);
  expect(result.categories.Dining.overageCents).toBe(cents("2.00"));
  expect(result.categories.Dining.spentCents).toBe(cents("12.00"));
  expect(result.categories.Dining.shortfallCents).toBe(cents("1.00"));
  expect(result.readyToAssignCents).toBe(0);
  expect(result.shortfallCents).toBe(cents("1.00"));
  expect(coverLine(result)).toBe("$2.00 over in Dining · short $1.00");
});

test("a ready to assign that is already short stays that shortfall", () => {
  const result = coverOverspendFromReadyToAssign({
    readyToAssign: "-1.00",
    envelopes: [
      {
        category: "Dining",
        assigned: "10.00",
        spent: "12.00",
        remaining: "-2.00",
        spent_cleared: "12.00",
        spent_planned: "0.00",
      },
    ],
  });
  expect(result.readyToAssignCents).toBe(cents("-1.00"));
  expect(result.categories.Dining.remainingCents).toBe(0);
  expect(result.categories.Dining.overageCents).toBe(cents("2.00"));
  expect(result.shortfallCents).toBe(0);
  expect(result.readyToAssignCents).not.toBe(cents("-3.00"));
});

test("a missing cash split does not subtract an overage that the books may already hold", () => {
  const result = coverOverspendFromReadyToAssign({
    readyToAssign: "3047.42",
    envelopes: [
      { category: "Medication", assigned: "100.00", spent: "106.39", remaining: "-6.39" },
    ],
  });
  expect(result.categories.Medication.remainingCents).toBe(0);
  expect(result.categories.Medication.overageCents).toBe(cents("6.39"));
  expect(result.categories.Medication.spentCents).toBe(cents("106.39"));
  expect(result.readyToAssignCents).toBe(cents("3047.42"));
  expect(result.shortfallCents).toBe(0);
});

test("transfer overage is not taken from ready to assign", () => {
  const result = coverOverspendFromReadyToAssign({
    readyToAssign: "20.00",
    envelopes: [
      {
        category: "Transfer",
        assigned: "0.00",
        spent: "300.00",
        remaining: "-300.00",
        spent_cleared: "300.00",
      },
    ],
  });
  expect(result.readyToAssignCents).toBe(cents("20.00"));
  expect(result.categories.Transfer.remainingCents).toBe(0);
  expect(result.categories.Transfer.overageCents).toBe(cents("300.00"));
  expect(result.shortfallCents).toBe(0);
  expect(coverLine(result)).toBeNull();
});
