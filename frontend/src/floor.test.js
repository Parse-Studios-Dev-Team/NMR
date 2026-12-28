import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import {
  dayNumberFromRatio,
  emergencyFloorLabel,
  floorAroundStep,
  floorPercents,
  formatPolicyDollars,
  formatTransferWhen,
  isPersonalChecking,
  labelContradictsStep,
  openingRowCopy,
  projectedAxisVisibility,
  projectedFloorTitle,
  spendingRows,
  spendingTotals,
  floorStaysLine,
  datedFloorSteps,
  stepEffectLine,
  sweepLine,
  sweepThresholdCaption,
  timingCopy,
  trackDays,
  transferReason,
  transferTitle,
} from "./floor.js";

test("spending rows skip transfer and income and stay a green percent", () => {
  const rows = spendingRows([
    { category: "Groceries", assigned: "200.00", spent: "50.00", remaining: "150.00" },
    { category: "Transfer", assigned: "0.00", spent: "300.00", remaining: "-300.00" },
    { category: "Income", assigned: "0.00", spent: "0.00", remaining: "0.00" },
    { category: "Dining", assigned: "40.00", spent: "80.00", remaining: "-40.00" },
  ]);
  expect(rows.map((row) => row.category)).toEqual(["Groceries", "Dining"]);
  expect(rows[1].percent).toBe(100);
  expect(spendingTotals(rows)).toEqual({ left: 110, budget: 240 });
});

test("floor bar uses the checking threshold as the scale and marks the emergency floor", () => {
  expect(floorPercents("640.00", "1000.00", "1500.00")).toEqual({
    fill: (640 / 1500) * 100,
    marker: (1000 / 1500) * 100,
  });
  expect(floorPercents("2000.00", "1000.00", "1500.00").fill).toBe(100);
});

test("transfer title and late copy stay calm", () => {
  expect(formatTransferWhen("2026-10-16")).toBe("Fri Oct 16");
  expect(transferTitle("640.00", "2026-10-16")).toBe("+$640.00 to Floor · Fri Oct 16");
  expect(transferReason("after paycheck")).toBe("(after paycheck)");
  expect(transferReason("")).toBe("");
  expect(timingCopy("late")).toEqual({ pill: "Late", waiting: "Waiting For Bank Row" });
  expect(timingCopy("scheduled").pill).toBe("Scheduled");
  expect(timingCopy("done").waiting).toBeNull();
});

test("day track window is the transfer date minus 2 through plus 5", () => {
  const days = trackDays("2026-10", "2026-10-16");
  expect(days.map((day) => day.day)).toEqual([14, 15, 16, 17, 18, 19, 20, 21]);
  expect(days[2]).toMatchObject({ iso: "2026-10-16", weekday: "Fri" });
  expect(days[0].weekday).toBe("Wed");
  expect(trackDays("2026-10", "2026-10-02").map((day) => day.day)).toEqual([1, 2, 3, 4, 5, 6, 7]);
  expect(trackDays("2026-10", "2026-10-30").map((day) => day.day)).toEqual([28, 29, 30, 31]);
  expect(trackDays("2026-10", "2026-10-16", "2026-10-25").map((day) => day.day)[0]).toBe(14);
  expect(trackDays("2026-10", "2026-10-16", "2026-10-25").at(-1).day).toBe(25);
});

test("sweep and emergency labels use the live policy amounts", () => {
  expect(formatPolicyDollars("1500.00")).toBe("$1,500");
  expect(formatPolicyDollars("1000.50")).toBe("$1,000.50");
  expect(sweepLine("$500 could go to X Money", "1500.00")).toBe(
    "Checking is over $1,500 · $500 could go to X Money",
  );
  expect(sweepLine(null, "1500.00")).toBeNull();
  expect(emergencyFloorLabel("1000.00")).toBe("Emergency target $1,000");
  expect(sweepThresholdCaption("1500.00")).toBe("X Money sweep suggested at $1,500 checking");
});

test("day track maps a drag ratio onto a day in the month", () => {
  expect(dayNumberFromRatio(0, 31)).toBe(1);
  expect(dayNumberFromRatio(1, 31)).toBe(31);
  expect(dayNumberFromRatio(15 / 30, 31)).toBe(16);
});

test("opening row names the first month and later months use that month's projected opening", () => {
  expect(
    openingRowCopy({ amount: "50.00", effective_on: "2026-10-01", applies: true }, "2026-10", "50.00"),
  ).toEqual({
    title: "Opened Oct 1 at $50.00, from September",
    detail: "",
    tag: "Opening",
  });
  expect(
    openingRowCopy({ amount: "50.00", effective_on: "2026-10-01", applies: true }, "2026-11", "50.00"),
  ).toEqual({
    title: "November opens at $50.00",
    detail: "",
    tag: "Opening",
  });
  expect(
    openingRowCopy({ amount: "50.00", effective_on: "2026-10-01", applies: true }, "2026-12", "80.00"),
  ).toEqual({
    title: "December opens at $80.00",
    detail: "",
    tag: "Opening",
  });
  expect(openingRowCopy({ amount: "50.00", effective_on: "2026-10-01", applies: false }, "2026-09")).toBeNull();
  expect(openingRowCopy(null, "2026-10")).toBeNull();
});

test("a step leads with the projected floor and hides a label that names a different amount", () => {
  const flat = Array.from({ length: 31 }, (_, index) => ({
    date: `2026-10-${String(index + 1).padStart(2, "0")}`,
    floor: "50.00",
  }));
  expect(floorAroundStep(flat, "2026-10-30")).toEqual({ before: "50.00", after: "50.00" });
  expect(stepEffectLine("0.00", "50.00", "50.00", "2026-10-30")).toBe(
    "$0.00 step, floor stays $50.00 · Fri Oct 30",
  );
  expect(stepEffectLine("640.00", "50.00", "690.00", "2026-10-16")).toBe(
    "$640.00 step, floor rises to $690.00 · Fri Oct 16",
  );
  const capped = [
    { id: 1, amount: "450.00", scheduled_on: "2026-11-16" },
    { id: 2, amount: "500.00", scheduled_on: "2026-11-30" },
  ];
  const projection = [
    { date: "2026-11-15", floor: "1050.00" },
    { date: "2026-11-16", floor: "1500.00" },
    { date: "2026-11-30", floor: "1500.00" },
  ];
  expect(datedFloorSteps(capped, projection).map((row) => row.id)).toEqual([1]);
  expect(labelContradictsStep("Floor step $50 to $1,050 (plan)", "0.00", "50.00", "50.00")).toBe(true);
  expect(labelContradictsStep("after paycheck", "640.00", "50.00", "690.00")).toBe(false);
  expect(labelContradictsStep("Reserve $640", "640.00", "50.00", "690.00")).toBe(false);
  expect(floorStaysLine("50.00")).toBe("Floor stays at $50.00");
  expect(projectedFloorTitle("50.00")).toBe("Projected Floor · ends at $50.00");
});

test("the month-end axis label hides when the step date sits on it", () => {
  expect(projectedAxisVisibility({ pointCount: 31, stepIndex: 18 }).showEnd).toBe(true);
  expect(projectedAxisVisibility({ pointCount: 31, stepIndex: 29 }).showEnd).toBe(false);
  expect(projectedAxisVisibility({ pointCount: 31, stepIndex: 29 }).showStart).toBe(true);
  expect(projectedAxisVisibility({ pointCount: 31, stepIndex: -1 }).showEnd).toBe(true);
});

test("only personal checking hosts the floor", () => {
  expect(isPersonalChecking({ name: "Personal Checking" })).toBe(true);
  expect(isPersonalChecking({ name: "Ally Savings" })).toBe(false);
});

test("light spending bar is pos green and floor money has no glow", () => {
  const css = readFileSync(join(dirname(fileURLToPath(import.meta.url)), "./theme.css"), "utf8");
  expect(css).toMatch(/--nmr-pos:\s*#2F6B5E/i);
  expect(css).toMatch(/\.nmr-floor-money\s*\{[^}]*text-shadow:\s*none/);
  expect(css).toMatch(/\[data-theme="dark"\][\s\S]*--nmr-floor-shadow:\s*none/);
  expect(css).toMatch(/\.nmr-floor-panel\.is-changed\s*\{[^}]*outline:\s*1\.5px solid #FFD400/);
  expect(css).toMatch(/#FFF3B0/);
  expect(css).toMatch(/\.nmr-floor-chip\s*\{[^}]*position:\s*absolute/);
  expect(css).toMatch(/\[data-theme="dark"\][\s\S]*--nmr-floor-link:\s*#7DCFC0/i);
  expect(css).toMatch(/\.nmr-floor-adjust\s*\{[^}]*color:\s*var\(--nmr-floor-link\)/);
  expect(css).toMatch(/--nmr-over-text:\s*#9A3F1E/i);
  expect(css).toMatch(/--nmr-over-bar:\s*#A9482A/i);
  expect(css).not.toMatch(/--nmr-over-text:\s*#FF4D9A/i);
  expect(css).not.toMatch(/--nmr-over-bar:\s*#FF4D9A/i);
  expect(css).not.toMatch(/\.nmr-floor-panel\.is-changed\s*\{[^}]*background:\s*var\(--nmr-changed-tint\)/);
  expect(css).toMatch(/--nmr-flow-pill-text:\s*#4F566B/i);
  expect(css).toMatch(/--nmr-flow-pill-bg:\s*#E8E5DF/i);
  expect(css).toMatch(/\[data-theme="dark"\][\s\S]*--nmr-flow-pill-text:\s*#F8F1E1/i);
  expect(css).toMatch(/\[data-theme="dark"\][\s\S]*--nmr-flow-pill-bg:\s*#232944/i);
  expect(css).toMatch(/\[data-theme="dark"\][\s\S]*--nmr-flow-glyph-ink:\s*#B3B0AE/i);
  expect(css).toMatch(/\.nmr-rta-line\s*\{[^}]*flex-wrap:\s*nowrap/);
  expect(css).toMatch(/\.nmr-floor-empty\s*\{[^}]*margin:\s*12px 0/);
  expect(css).not.toMatch(/\[data-theme="dark"\] \.nmr-month-flow__row:not\(\[data-testid="month-flow-net"\]\)\s*\{[^}]*border-radius:\s*10px/);
  expect(css).toMatch(/\[data-theme="dark"\][\s\S]*--nmr-step-fill:\s*#232944/i);
  expect(css).toMatch(/\[data-theme="dark"\][\s\S]*--nmr-step-chevron:\s*#F8F1E1/i);
  expect(css).toMatch(/\[data-theme="dark"\][\s\S]*--nmr-step-chevron-muted:\s*#B3B0AE/i);
  expect(css).toMatch(
    /\[data-theme="dark"\] \.nmr-budget-stepper \.nmr-month-chevron\s*\{[^}]*background:\s*var\(--nmr-step-fill\)/,
  );
  expect(css).toMatch(
    /\[data-theme="dark"\] \.nmr-budget-stepper \.nmr-month-chevron:disabled\s*\{[^}]*color:\s*var\(--nmr-step-chevron-muted\)/,
  );
  expect(css).toMatch(
    /\[data-theme="dark"\] \.nmr-budget \.nmr-account-select \.MuiInputLabel-root[\s\S]*background(?:-color)?:\s*var\(--nmr-floor-card\)/,
  );
});
