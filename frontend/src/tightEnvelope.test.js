import { envelopeStatus, isLeftover, leftoverAssignedAfterTrim } from "./tightEnvelope.js";

// Fixture month is mid-September so remaining/assigned do not depend on today (NMR-257).
const september = {
  originally_budgeted: "0.00",
  added_mid_month: "0.00",
};

const cashAppPayback = {
  category: "Cash App Payback",
  originally_budgeted: "368.32",
  added_mid_month: "0.00",
  assigned: "368.32",
  spent: "368.32",
  remaining: "0.00",
  spent_cleared: "0.00",
  spent_planned: "368.32",
};

test("zero_assigned_zero_remaining_is_not_leftover", () => {
  expect(
    isLeftover({
      category: "ATM",
      ...september,
      assigned: "0.00",
      spent: "0.00",
      remaining: "0.00",
    }),
  ).toBe(false);
});

test("overspent_is_not_leftover", () => {
  expect(
    isLeftover({
      category: "Pet",
      ...september,
      assigned: "0.00",
      spent: "50.00",
      remaining: "-50.00",
    }),
  ).toBe(false);
});

test("funded_remaining_zero_is_allocated_not_low", () => {
  const groceries = {
    category: "Groceries",
    originally_budgeted: "200.00",
    added_mid_month: "0.00",
    assigned: "200.00",
    spent: "200.00",
    remaining: "0.00",
  };
  expect(envelopeStatus(groceries)).toBe("Allocated");
  expect(isLeftover(groceries)).toBe(false);
});

test("planned_fill_of_assigned_is_allocated_not_low", () => {
  expect(envelopeStatus(cashAppPayback)).toBe("Allocated");
  expect(isLeftover(cashAppPayback)).toBe(false);
});

test("unfunded_excludes_zero_remaining_even_when_assigned_field_is_stale", () => {
  expect(
    isLeftover({
      category: "Healthcare",
      ...september,
      assigned: "200.00",
      spent: "0.00",
      remaining: "0.00",
    }),
  ).toBe(false);
});

test("funded_remaining_at_ten_percent_is_low", () => {
  expect(
    isLeftover({
      category: "Dining",
      originally_budgeted: "100.00",
      added_mid_month: "0.00",
      assigned: "100.00",
      spent: "90.00",
      remaining: "10.00",
    }),
  ).toBe(true);
});

test("mid_month_adjustment_counts_as_assigned_this_month", () => {
  expect(
    isLeftover({
      category: "Groceries",
      originally_budgeted: "0.00",
      added_mid_month: "80.00",
      assigned: "80.00",
      spent: "72.00",
      remaining: "8.00",
    }),
  ).toBe(true);
});

test("legacy_assigned_is_used_when_lifecycle_fields_are_absent", () => {
  expect(
    isLeftover({
      category: "Groceries",
      assigned: "200.00",
      spent: "190.00",
      remaining: "10.00",
    }),
  ).toBe(true);
  expect(
    isLeftover({
      category: "ATM",
      assigned: "0.00",
      spent: "0.00",
      remaining: "0.00",
    }),
  ).toBe(false);
});

test("funded_remaining_above_ten_percent_is_not_leftover", () => {
  expect(
    isLeftover({
      category: "Dining",
      originally_budgeted: "100.00",
      added_mid_month: "0.00",
      assigned: "100.00",
      spent: "80.00",
      remaining: "20.00",
    }),
  ).toBe(false);
});

test("envelope_status_four_states", () => {
  expect(
    envelopeStatus({
      category: "Dining",
      originally_budgeted: "200.00",
      added_mid_month: "0.00",
      assigned: "200.00",
      spent: "250.00",
      remaining: "-50.00",
    }),
  ).toBe("Overspent");
  expect(
    envelopeStatus({
      category: "Dining",
      originally_budgeted: "100.00",
      added_mid_month: "0.00",
      assigned: "100.00",
      spent: "90.00",
      remaining: "10.00",
    }),
  ).toBe("Low");
  expect(envelopeStatus(cashAppPayback)).toBe("Allocated");
  expect(
    envelopeStatus({
      category: "Dining",
      originally_budgeted: "100.00",
      added_mid_month: "0.00",
      assigned: "100.00",
      spent: "80.00",
      remaining: "20.00",
    }),
  ).toBe("On track");
});

test("unfunded_zero_is_on_track_not_allocated", () => {
  expect(
    envelopeStatus({
      category: "ATM",
      ...september,
      assigned: "0.00",
      spent: "0.00",
      remaining: "0.00",
    }),
  ).toBe("On track");
});

test("trim_returns_remaining_to_rta_by_reducing_assigned", () => {
  expect(
    leftoverAssignedAfterTrim({
      assigned: "100.00",
      remaining: "10.00",
    }),
  ).toBe("90.00");
  expect(
    leftoverAssignedAfterTrim({
      assigned: "368.32",
      remaining: "30.00",
    }),
  ).toBe("338.32");
});
