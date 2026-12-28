import { NMR } from "./theme.js";
import {
  FOCUS_STRATEGIES,
  debtTrackStatus,
  scheduleStatus,
  focusOrder,
  formatAprLabel,
  formatDebtMoney,
  debtFormError,
  debtRowStatus,
  debtTermError,
  formatDebtDueLabel,
  formatDebtDueShort,
  formatDebtRowMeta,
  minScheduleCaption,
  formatDueLabel,
  formatDueShort,
  formatPlanCaption,
  paidDownPercent,
  paymentsRemaining,
  progressTone,
  trackStatusLabel,
} from "./debtDisplay.js";

const asOf = new Date(2026, 8, 6);

const chase = {
  id: 1,
  name: "Chase Sapphire",
  current_balance: "4200.00",
  original_balance: "6461.54",
  apr: "22.90",
  minimum_payment: "95.00",
  due_day: 1,
};

const car = {
  id: 2,
  name: "Car loan",
  current_balance: "12800.00",
  original_balance: "33684.21",
  apr: "6.10",
  minimum_payment: "310.00",
  due_day: 12,
};

const student = {
  id: 3,
  name: "Student loan",
  current_balance: "8100.00",
  original_balance: "13728.81",
  apr: "5.50",
  minimum_payment: "180.00",
  due_day: 28,
};

const capOne = {
  id: 4,
  name: "Cap One Platinum",
  current_balance: "2400.00",
  original_balance: "4615.38",
  apr: "19.90",
  minimum_payment: "65.00",
  due_day: 22,
};

test("formatDebtMoney formats all currency values consistently with two decimal places", () => {
  expect(formatDebtMoney(4200)).toBe("$4,200.00");
  expect(formatDebtMoney("95.00")).toBe("$95.00");
  expect(formatDebtMoney("95.50")).toBe("$95.50");
  expect(formatDebtMoney(300)).toBe("$300.00");
});

test("formatAprLabel trims trailing zeros", () => {
  expect(formatAprLabel("22.90")).toBe("22.9% APR");
  expect(formatAprLabel("6.10")).toBe("6.1% APR");
  expect(formatAprLabel(null)).toBe("No APR");
});

test("formatDueShort is the date value without a due prefix", () => {
  expect(formatDueShort(18, asOf)).toBe("Sep 18");
  expect(formatDueShort(1, asOf)).toBe("Sep 1");
});

test("formatDueLabel uses the as-of month and clamped day", () => {
  expect(formatDueLabel(18, asOf)).toBe("Due Sep 18");
  expect(formatDueLabel(31, new Date(2026, 8, 6))).toBe("Due Sep 30");
});

test("formatDueLabel uses first due month when it is still upcoming", () => {
  expect(formatDueLabel(9, asOf, "2026-10-09")).toBe("Due Oct 9");
  expect(formatDueLabel(9, new Date(2026, 9, 10), "2026-10-09")).toBe("Due Oct 9");
  expect(formatDueLabel(9, new Date(2026, 10, 5), "2026-10-09")).toBe("Due Nov 9");
});

test("a server next_due_on is the date every debt surface formats", () => {
  const debt = {
    due_day: 15,
    schedule_status: "behind",
    minimum_covered: false,
    next_due_on: "2026-10-15",
  };
  const sep25 = new Date(2026, 8, 25);
  expect(formatDebtDueLabel(debt, sep25)).toBe("Due Oct 15");
  expect(formatDebtDueShort(debt, sep25)).toBe("Oct 15");
});

test("next due rolls forward once the minimum is covered or an on-track due date has passed", () => {
  const sep25 = new Date(2026, 8, 25);
  const sep10 = new Date(2026, 8, 10);
  expect(formatDueLabel(15, sep25, undefined, { minimumCovered: true })).toBe("Due Oct 15");
  expect(formatDueLabel(15, sep25)).toBe("Due Sep 15");
  expect(formatDueLabel(15, sep10, undefined, { minimumCovered: true })).toBe("Due Oct 15");
  expect(formatDueLabel(15, sep10, undefined, { minimumCovered: false })).toBe("Due Sep 15");
  expect(formatDueLabel(15, sep25, undefined, { scheduleStatus: "on_track" })).toBe("Due Oct 15");
  expect(formatDueLabel(15, sep25, undefined, { scheduleStatus: "behind" })).toBe("Due Sep 15");
  expect(formatDueShort(15, sep25, undefined, { minimumCovered: true })).toBe("Oct 15");
});

test("next due clamps a 31st due day and rolls December into January", () => {
  expect(formatDueLabel(31, new Date(2026, 8, 25))).toBe("Due Sep 30");
  expect(formatDueLabel(31, new Date(2026, 3, 30), undefined, { minimumCovered: true })).toBe("Due May 31");
  expect(formatDueLabel(31, new Date(2026, 0, 31), undefined, { minimumCovered: true })).toBe("Due Feb 28");
  expect(formatDueLabel(31, new Date(2024, 0, 31), undefined, { minimumCovered: true })).toBe("Due Feb 29");
  expect(formatDueLabel(15, new Date(2026, 11, 25), undefined, { minimumCovered: true })).toBe("Due Jan 15");
  expect(formatDueLabel(31, new Date(2026, 11, 31), undefined, { minimumCovered: true })).toBe("Due Jan 31");
  expect(formatDueLabel(9, new Date(2026, 9, 1), "2026-10-09", { minimumCovered: true })).toBe("Due Nov 9");
  expect(formatDueLabel(9, new Date(2026, 8, 25), "2026-10-09", { minimumCovered: true })).toBe("Due Oct 9");
});

test("track status is behind only after this month's due day", () => {
  expect(debtTrackStatus(1, asOf)).toBe("behind");
  expect(debtTrackStatus(18, asOf)).toBe("on_track");
  expect(trackStatusLabel("behind")).toBe("Behind");
  expect(trackStatusLabel("on_track")).toBe("On track");
});

test("schedule status prefers the min-payment schedule over due-day preview", () => {
  expect(scheduleStatus({ due_day: 28, schedule_status: "behind" }, asOf)).toBe("behind");
  expect(scheduleStatus({ due_day: 1, schedule_status: "on_track" }, asOf)).toBe("on_track");
  expect(scheduleStatus({ due_day: 18 }, asOf)).toBe("on_track");
});

test("progress tone is coral for behind and teal for on track", () => {
  expect(progressTone("behind")).toBe(NMR.coral);
  expect(progressTone("on_track")).toBe(NMR.teal);
});

test("paid down and remaining payments are a plan preview from baseline and min", () => {
  expect(paidDownPercent("4200.00", "6461.54")).toBe(35);
  expect(paymentsRemaining("4200.00", "95.00")).toBe(45);
  expect(formatPlanCaption("4200.00", "95.00")).toBe("$4,200.00 left · ~45 payments at min");
  expect(paidDownPercent("4200.00", null)).toBe(0);
  expect(paymentsRemaining("4200.00", "0.00")).toBeNull();
});

test("paused debts drop the due date and behind status", () => {
  const paused = {
    status: "paused",
    due_day: 22,
    schedule_status: "behind",
    next_due_on: "2026-09-22",
    apr: "4.50",
    minimum_payment: "85.00",
    scheduled_id: 12,
  };
  expect(debtRowStatus(paused, asOf)).toBe("paused");
  expect(trackStatusLabel("paused")).toBe("Paused");
  expect(formatDebtDueLabel(paused, asOf)).toBe("Paused");
  expect(formatDebtDueShort(paused, asOf)).toBe("Paused");
  expect(formatDebtRowMeta(paused, asOf)).toBe("4.5% APR · Min $85.00");
  expect(formatPlanCaption("6400.00", "85.00", { status: "paused" })).toBe("$6,400.00 left · paused");
  expect(minScheduleCaption(paused, asOf)).toBe("Paused");
  expect(progressTone("paused")).toBe(NMR.muted);
});

test("focus order skips a paused debt that would otherwise be first", () => {
  const pausedStudent = { ...student, status: "paused", apr: "99.00" };
  expect(focusOrder([pausedStudent, chase], "avalanche").map((row) => row.name)).toEqual(["Chase Sapphire"]);
});

test("negative amounts are numbers that must be zero or greater", () => {
  expect(debtTermError("apr", "-5")).toBe("APR must be zero or greater");
  expect(debtTermError("apr", "-1.5")).toBe("APR must be zero or greater");
  expect(debtTermError("min", "-5")).toBe("Minimum payment must be zero or greater");
  expect(
    debtFormError({ name: "Chase", current_balance: "-5", minimum_payment: "25", due_day: "15", apr: "1" }),
  ).toBe("Current balance must be zero or greater");
  expect(
    debtFormError({ name: "Chase", current_balance: "10", minimum_payment: "25", due_day: "15", apr: "-5" }),
  ).toBe("APR must be zero or greater");
});

test("term and add-debt validators reject non-numeric and out-of-range values", () => {
  expect(debtTermError("apr", "nope")).toBe("APR must be a number");
  expect(debtTermError("apr", "21.99")).toBe("");
  expect(debtTermError("apr", "")).toBe("");
  expect(debtTermError("due", "0")).toBe("Due day must be 1–31");
  expect(debtTermError("due", "32")).toBe("Due day must be 1–31");
  expect(debtTermError("due", "99")).toBe("Due day must be 1–31");
  expect(debtTermError("due", "15")).toBe("");
  expect(debtTermError("min", "abc")).toBe("Minimum payment must be a number");
  expect(debtTermError("min", "95.00")).toBe("");
  expect(debtFormError({ name: "Garbage", current_balance: "nope", minimum_payment: "25", due_day: "15", apr: "" })).toBe(
    "Current balance must be a number",
  );
  expect(
    debtFormError({ name: "Chase", current_balance: "10", minimum_payment: "25", due_day: "15", apr: "" }),
  ).toBe("");
});

test("avalanche is the default focus order and snowball uses lowest balance", () => {
  expect(FOCUS_STRATEGIES.default).toBe("avalanche");
  const debts = [student, car, chase, capOne];
  expect(focusOrder(debts, "avalanche").map((row) => row.name)).toEqual([
    "Chase Sapphire",
    "Cap One Platinum",
    "Car loan",
    "Student loan",
  ]);
  expect(focusOrder(debts, "snowball").map((row) => row.name)).toEqual([
    "Cap One Platinum",
    "Chase Sapphire",
    "Student loan",
    "Car loan",
  ]);
  expect(focusOrder(debts).map((row) => row.name)[0]).toBe("Chase Sapphire");
});
