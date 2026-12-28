import { formatMoney } from "./formatMoney.js";

export function cashFloorLine(cash, floor) {
  const gap = Number(cash) - Number(floor);
  if (!Number.isFinite(gap)) {
    return null;
  }
  if (gap < 0) {
    return {
      label: "Below the cash floor",
      amount: `${formatMoney(Math.abs(gap))} below`,
      below: true,
    };
  }
  return {
    label: "Above the cash floor",
    amount: formatMoney(gap),
    below: false,
  };
}
