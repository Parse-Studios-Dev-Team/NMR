import { SAFETY_FLOOR } from "./leftoverCaptions.js";
import { AVAILABLE_TWIN_MIN_HEIGHT, availableStatusChips } from "./availableStatus.js";

test("available_status_chips_are_spendable_now_and_above_floor", () => {
  expect(SAFETY_FLOOR).toBe(50);
  expect(availableStatusChips("107.65")).toEqual([
    { id: "spendable", label: "Spendable now", accent: "teal" },
    { id: "floor", label: "Above floor", accent: "ink" },
  ]);
});

test("available_status_chips_adapt_below_floor_and_not_spendable", () => {
  expect(availableStatusChips("18.47")).toEqual([
    { id: "spendable", label: "Spendable now", accent: "teal" },
    { id: "floor", label: "Below floor", accent: "ink" },
  ]);
  expect(availableStatusChips("0.00")).toEqual([
    { id: "spendable", label: "Not spendable", accent: "muted" },
    { id: "floor", label: "Below floor", accent: "ink" },
  ]);
  expect(availableStatusChips("-5.00")).toEqual([
    { id: "spendable", label: "Not spendable", accent: "muted" },
    { id: "floor", label: "Below floor", accent: "ink" },
  ]);
});

test("available_status_chips_are_at_floor_when_exactly_fifty", () => {
  expect(availableStatusChips("50.00")).toEqual([
    { id: "spendable", label: "Spendable now", accent: "teal" },
    { id: "floor", label: "At floor", accent: "ink" },
  ]);
});

test("available_status_chips_are_empty_when_unanchored", () => {
  expect(availableStatusChips(undefined)).toEqual([]);
  expect(availableStatusChips(null)).toEqual([]);
  expect(availableStatusChips("—")).toEqual([]);
});

test("available_twin_min_height_pairs_with_rta_b", () => {
  expect(AVAILABLE_TWIN_MIN_HEIGHT).toBe(240);
});
