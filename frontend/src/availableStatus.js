import { SAFETY_FLOOR } from "./leftoverCaptions.js";

export const AVAILABLE_TWIN_MIN_HEIGHT = 240;

export function availableStatusChips(available) {
  if (available == null || available === "") {
    return [];
  }
  const amount = Number(available);
  if (!Number.isFinite(amount)) {
    return [];
  }
  const spendable = amount > 0;
  let floorLabel = "At floor";
  if (amount > SAFETY_FLOOR) {
    floorLabel = "Above floor";
  } else if (amount < SAFETY_FLOOR) {
    floorLabel = "Below floor";
  }
  return [
    {
      id: "spendable",
      label: spendable ? "Spendable now" : "Not spendable",
      accent: spendable ? "teal" : "muted",
    },
    {
      id: "floor",
      label: floorLabel,
      accent: "ink",
    },
  ];
}
