import {
  monthFromSearch,
  pickLedgerJumpEntry,
  scheduleDrawerJump,
  shouldOpenScheduledList,
} from "./scheduleJump.js";

test("scheduleDrawerJump prefers this month planned ledger row", () => {
  expect(
    scheduleDrawerJump({
      accountId: 1,
      monthKey: "2026-09",
      templates: [
        {
          id: 4,
          payee: "Rent",
          occurrences: [
            { id: 88, occurred_on: "2026-09-03", status: "planned" },
            { id: 91, occurred_on: "2026-10-03", status: "planned" },
          ],
        },
      ],
    }),
  ).toEqual({
    to: "/ledger?account_id=1&month=2026-09&entry=88",
    label: "View planned row",
  });
});

test("scheduleDrawerJump falls back to scheduled list when no planned row", () => {
  expect(
    scheduleDrawerJump({
      accountId: 1,
      monthKey: "2026-09",
      templates: [{ id: 4, payee: "Rent", occurrences: [] }],
    }),
  ).toEqual({
    to: "/?scheduled=1",
    label: "View scheduled list",
  });
});

test("debt schedule jump uses funding account and debt id for the planned min", () => {
  expect(
    scheduleDrawerJump({
      monthKey: "2026-09",
      debt: { id: 1, scheduled_id: 9, funding_account_id: 4 },
    }),
  ).toEqual({
    to: "/ledger?account_id=4&month=2026-09&debt_id=1",
    label: "View planned minimum",
  });
});

test("debt schedule jump without a min opens the scheduled list", () => {
  expect(
    scheduleDrawerJump({
      monthKey: "2026-09",
      debt: { id: 1, scheduled_id: null, funding_account_id: null },
    }),
  ).toEqual({
    to: "/?scheduled=1",
    label: "View scheduled list",
  });
});

test("pickLedgerJumpEntry selects entry then planned debt row", () => {
  const entries = [
    { id: 10, status: "cleared", debt_id: 1 },
    { id: 88, status: "planned", debt_id: 1 },
    { id: 90, status: "planned", debt_id: 2 },
  ];
  expect(pickLedgerJumpEntry(entries, { entry: "88" })).toBe(88);
  expect(pickLedgerJumpEntry(entries, { debt_id: "1" })).toBe(88);
  expect(pickLedgerJumpEntry(entries, { debt_id: "9" })).toBeUndefined();
});

test("shouldOpenScheduledList is only the scheduled query flag", () => {
  expect(shouldOpenScheduledList(new URLSearchParams("scheduled=1"))).toBe(true);
  expect(shouldOpenScheduledList(new URLSearchParams("scheduled=0"))).toBe(false);
  expect(shouldOpenScheduledList(new URLSearchParams(""))).toBe(false);
});

test("monthFromSearch keeps a valid month and otherwise uses fallback", () => {
  expect(monthFromSearch(new URLSearchParams("month=2026-08"), "2026-09")).toBe("2026-08");
  expect(monthFromSearch(new URLSearchParams("month=nope"), "2026-09")).toBe("2026-09");
});
