import {
  cashFlowHonestyChip,
  cashFlowStoryChips,
  closedHousingExtraSubtitle,
  closedMonthLeftoverCaption,
  extraFromPriorMonth,
  formatAxisDate,
  formatCompactMoney,
  formatExactMoney,
  formatFriendlyDate,
  formatMonthEndBudgetCallout,
  formatNextDipHero,
  formatSignedCompactMoney,
  homeOverassignedHint,
  homeReadyToAssignHint,
  inWindowLowPoint,
  issuesStripHeading,
  leftoverDrawerSubtitle,
  leftoverStory,
  monthEndBudgetCallout,
  roomToSpend,
  SAFETY_FLOOR,
  unscheduledRemaining,
} from "./leftoverCaptions.js";

test("room_to_spend_is_next_dip_minus_fifty", () => {
  expect(SAFETY_FLOOR).toBe(50);
  expect(roomToSpend("2500.00")).toBe(2450);
  expect(roomToSpend("18.47")).toBe(0);
  expect(roomToSpend("-10.00")).toBe(0);
});

test("leftover_story_fits_when_leftover_is_at_or_under_room", () => {
  expect(leftoverStory("1871.00", "2500.00")).toEqual({
    leftover: "1,871.00",
    room: "2,450.00",
    kind: "fits",
    roomLabel: "Room to spend · $2,450.00",
    leftoverLabel: "Leftover envelopes · $1,871.00 — fits",
  });
});

test("leftover_story_breaches_when_leftover_exceeds_room", () => {
  expect(leftoverStory("1871.00", "820.00")).toEqual({
    leftover: "1,871.00",
    room: "770.00",
    kind: "breach",
    roomLabel: "Room to spend · $770.00",
    leftoverLabel: "Leftover would breach floor by $1,101.00",
  });
});

test("leftover_story_is_null_when_leftover_is_zero", () => {
  expect(leftoverStory("0.00", "2500.00")).toBeNull();
  expect(leftoverStory(undefined, "2500.00")).toBeNull();
});

test("leftover drawer subtitle is write-only return-to-assign copy", () => {
  expect(leftoverDrawerSubtitle(true)).toBe("Remaining you can return to Ready to assign");
  expect(leftoverDrawerSubtitle(false)).toBeUndefined();
});

test("leftover drawer subtitle names the open month when selected is not current", () => {
  expect(leftoverDrawerSubtitle(true, { openMonth: false })).toBe(
    "Leftover is for the open calendar month — not this one.",
  );
  expect(leftoverDrawerSubtitle(false, { openMonth: false })).toBe(
    "Leftover is for the open calendar month — not this one.",
  );
});

test("issues strip heading is this month only for the open calendar month", () => {
  const now = new Date(2026, 8, 13, 12, 0, 0);
  expect(issuesStripHeading("2026-09", now)).toBe("This month");
  expect(issuesStripHeading("2026-10", now)).toBe("October");
  expect(issuesStripHeading("2026-08", now)).toBe("August");
});

test("home ready to assign hint names the selected month when it is not open", () => {
  const now = new Date(2026, 8, 13, 12, 0, 0);
  expect(homeReadyToAssignHint("2026-09", now)).toBe(
    "Budget dollars not yet put into envelopes this month",
  );
  expect(homeReadyToAssignHint("2026-10", now)).toBe(
    "Budget dollars not yet put into envelopes in October",
  );
});

test("home overassigned hint names the selected month when it is not open", () => {
  const now = new Date(2026, 8, 13, 12, 0, 0);
  expect(homeOverassignedHint("2026-09", now)).toBe(
    "Over-assigned this month · covering overspend",
  );
  expect(homeOverassignedHint("2026-10", now)).toBe(
    "Over-assigned in October · covering overspend",
  );
});

test("next_dip_hero_is_money_and_friendly_date", () => {
  expect(formatNextDipHero("115.51", "2026-09-12")).toBe("$115.51 · Sat Sep 12");
  expect(formatNextDipHero("2500.00", "2026-10-01")).toBe("$2,500.00 · Thu Oct 1");
  expect(formatNextDipHero("6574.54", "2026-10-01")).toBe("$6,574.54 · Thu Oct 1");
  expect(formatNextDipHero(undefined, "2026-09-12")).toBe("—");
});

test("compact_money_uses_k_above_one_thousand", () => {
  expect(formatCompactMoney("4343.00")).toBe("$4.3k");
  expect(formatCompactMoney("2500.00")).toBe("$2.5k");
  expect(formatCompactMoney("10000.00")).toBe("$10k");
  expect(formatCompactMoney("115.51")).toBe("$115.51");
  expect(formatCompactMoney("50")).toBe("$50");
  expect(formatCompactMoney(undefined)).toBe("—");
});

test("exact_money_keeps_cents_only_when_needed", () => {
  expect(formatExactMoney("115.51")).toBe("$115.51");
  expect(formatExactMoney("65.51")).toBe("$65.51");
  expect(formatExactMoney(50)).toBe("$50");
  expect(formatExactMoney("2450.00")).toBe("$2,450");
  expect(formatExactMoney("1366.02")).toBe("$1,366.02");
  expect(formatExactMoney("1050")).toBe("$1,050");
});

test("friendly_date_is_weekday_month_and_day", () => {
  expect(formatFriendlyDate("2026-09-09")).toBe("Wed Sep 9");
  expect(formatFriendlyDate("2026-09-01")).toBe("Tue Sep 1");
  expect(formatFriendlyDate("2026-09-05")).toBe("Sat Sep 5");
});

test("axis_date_is_month_and_day", () => {
  expect(formatAxisDate("2026-09-05")).toBe("Sep 5");
  expect(formatAxisDate("2026-09-12")).toBe("Sep 12");
  expect(formatAxisDate("2026-10-05")).toBe("Oct 5");
});

test("story_chips_are_start_next_dip_room_floor", () => {
  expect(
    cashFlowStoryChips({
      start: { date: "2026-09-05", projected: "4343.00" },
      lowPoint: { date: "2026-09-12", projected: "115.51" },
      firstNegative: null,
    }),
  ).toEqual([
    { id: "start", label: "START", value: "$4.3k", detail: "Sat Sep 5", accent: "ink" },
    { id: "next-dip", label: "NEXT DIP", value: "Sat Sep 12", detail: "$115.51", accent: "coral" },
    { id: "room", label: "ROOM", value: "$65.51", detail: "Above floor", accent: "teal" },
    { id: "floor", label: "FLOOR", value: "$50", detail: "On Sep 12", accent: "yellow" },
  ]);
});

test("in_window_low_point_drops_a_forward_dip_before_the_curve", () => {
  const points = [
    { date: "2026-09-18", projected: "1843.83" },
    { date: "2026-09-20", projected: "1200.00" },
    { date: "2026-10-18", projected: "4000.00" },
  ];
  expect(
    inWindowLowPoint(points, { date: "2026-09-15", projected: "77.49" }),
  ).toEqual({ date: "2026-09-20", projected: "1200.00" });
  expect(
    inWindowLowPoint(points, { date: "2026-09-20", projected: "1200.00" }),
  ).toEqual({ date: "2026-09-20", projected: "1200.00" });
  expect(
    inWindowLowPoint(
      points,
      { date: "2026-09-15", projected: "77.49" },
      { lookingBack: true },
    ),
  ).toEqual({ date: "2026-09-15", projected: "77.49" });
});

test("axis dates include the year when asked", () => {
  expect(formatAxisDate("2026-10-01", { year: true })).toBe("Oct 1, 2026");
  expect(formatAxisDate("2027-10-01", { year: true })).toBe("Oct 1, 2027");
  expect(formatAxisDate("2026-10-01")).toBe("Oct 1");
});

test("in_window_low_point_uses_the_plotted_end_of_day_not_an_intraday_low", () => {
  const points = [
    { date: "2026-10-15", projected: "10251.02" },
    { date: "2026-10-20", projected: "9500.00" },
  ];
  expect(
    inWindowLowPoint(points, { date: "2026-10-15", projected: "7146.02" }, { notBefore: "2026-10-15" }),
  ).toEqual({ date: "2026-10-20", projected: "9500.00" });
});

test("backward room ignores a low from before today", () => {
  const chips = cashFlowStoryChips({
    start: { date: "2026-10-01", projected: "-757.98" },
    lowPoint: { date: "2026-10-01", projected: "-757.98" },
    roomPoint: { date: "2026-10-31", projected: "4584.02" },
    lookingBack: true,
  });
  expect(chips.find((chip) => chip.id === "room")).toMatchObject({
    detail: "Above floor",
  });
  expect(chips.find((chip) => chip.id === "room").detail).not.toBe("Below floor");
  expect(chips.find((chip) => chip.id === "next-dip").detail).toBe("-$757.98");
});

test("forward floor tile matches room when the dip is under the floor but still positive", () => {
  const chips = cashFlowStoryChips({
    start: { date: "2026-10-01", projected: "1435.00" },
    lowPoint: { date: "2026-10-20", projected: "18.47" },
    firstNegative: null,
  });
  expect(chips.find((chip) => chip.id === "room")).toMatchObject({
    value: "$0",
    detail: "Below floor",
  });
  expect(chips.find((chip) => chip.id === "floor")).toMatchObject({
    value: "$50",
    detail: "On Oct 20",
  });
});

test("story_chips_mark_room_below_floor_and_backward_low_point", () => {
  expect(
    cashFlowStoryChips({
      start: { date: "2026-09-05", projected: "80.00" },
      lowPoint: { date: "2026-09-12", projected: "18.47" },
      firstNegative: { date: "2026-09-12", projected: "-2.00" },
      lookingBack: true,
    }),
  ).toEqual([
    { id: "start", label: "START", value: "$80", detail: "Sat Sep 5", accent: "ink" },
    { id: "next-dip", label: "LOW POINT", value: "Sat Sep 12", detail: "$18.47", accent: "coral" },
    { id: "room", label: "ROOM", value: "$0", detail: "Below floor", accent: "teal" },
    { id: "floor", label: "FLOOR", value: "$50", detail: "On Sep 12", accent: "yellow" },
  ]);
});

test("month_end_budget_callout_subtracts_envelope_remaining_from_scheduled", () => {
  const callout = monthEndBudgetCallout({
    points: [
      { date: "2026-09-05", projected: "517.32" },
      { date: "2026-09-30", projected: "2636.35" },
      { date: "2026-10-05", projected: "3039.36" },
    ],
    envelopeRemaining: "1328.51",
    todayIso: "2026-09-05",
  });
  expect(callout).toEqual({
    dateLabel: "Wed Sep 30",
    scheduledLabel: "$2,636.35",
    fullBudgetLabel: "$1,307.84",
  });
  expect(formatMonthEndBudgetCallout(callout)).toBe(
    "Wed Sep 30 if everything hits: Scheduled $2,636.35 · With full budget ~$1,307.84",
  );
});

test("unscheduled_remaining_skips_scheduled_debt_and_keeps_unscheduled_utilities", () => {
  const result = unscheduledRemaining([
    { category: "Groceries", remaining: "350.00", spent_planned: "0.00" },
    { category: "Dining", remaining: "410.00", spent_planned: "0.00" },
    { category: "Utilities", remaining: "200.00", spent_planned: "0.00" },
    { category: "Insurance", remaining: "0.00", spent_planned: "480.00" },
    {
      category: "Debt",
      remaining: "2500.00",
      spent_planned: "0.00",
      activity: [{ status: "planned", payee: "Acme Loan" }],
    },
  ]);
  expect(result.leftover).toBe(960);
  expect(result.highlight).toEqual({ category: "Dining", remaining: 410 });
});

test("unscheduled_remaining_is_zero_for_empty_month", () => {
  expect(unscheduledRemaining([])).toEqual({ leftover: 0, highlight: null });
});

test("signed_compact_money_keeps_plus_for_climb", () => {
  expect(formatSignedCompactMoney(18000)).toBe("+$18k");
  expect(formatSignedCompactMoney("760.00")).toBe("+$760");
  expect(formatSignedCompactMoney(-740.01)).toBe("-$740.01");
  expect(formatSignedCompactMoney(0)).toBe("$0");
});

test("honesty_chip_copy_names_leftover_and_highlight", () => {
  expect(
    cashFlowHonestyChip({
      climb: 18000,
      leftover: 760,
      highlight: { category: "Groceries", remaining: 350 },
    }),
  ).toEqual({
    kind: "leftover",
    text: "+$18k climb ignores $760 leftover in envelopes this month ($350 Groceries).",
  });
});

test("honesty_chip_is_month_not_started_without_grocery_implication", () => {
  expect(
    cashFlowHonestyChip({
      unstarted: true,
      climb: 0,
      leftover: 0,
      highlight: { category: "Groceries", remaining: 0 },
    }),
  ).toEqual({ kind: "unstarted", text: "Month not started" });
});

test("honesty_chip_is_null_when_leftover_is_zero", () => {
  expect(cashFlowHonestyChip({ climb: 18000, leftover: 0 })).toBeNull();
});

test("extra_from_prior_month_uses_short_name", () => {
  expect(extraFromPriorMonth("2026-10")).toBe("Extra · from Sep");
  expect(extraFromPriorMonth("2026-01")).toBe("Extra · from Dec");
});

test("closed_month_leftover_caption_is_historical_for_imported_months", () => {
  expect(closedMonthLeftoverCaption(true)).toBe("Historical leftover · read-only");
  expect(closedMonthLeftoverCaption(false)).toBe("Carried after close · read-only");
});

test("closed_month_subtitle_names_housing_leftover_moved_as_ready_to_assign", () => {
  expect(
    closedHousingExtraSubtitle(
      "2026-09",
      [
        {
          category: "Housing",
          originally_budgeted: "4100.00",
          added_mid_month: "0.00",
          spent: "2500.00",
          remaining: "0.00",
        },
      ],
      { nextRolledIn: "1600.00" },
    ),
  ).toBe("Housing leftover went to Oct as Ready to assign");
  expect(
    closedHousingExtraSubtitle("2026-09", [
      {
        category: "Groceries",
        originally_budgeted: "200.00",
        added_mid_month: "0.00",
        spent: "150.00",
        remaining: "0.00",
      },
    ]),
  ).toBeUndefined();
  expect(
    closedHousingExtraSubtitle("2026-09", [
      {
        category: "Housing",
        originally_budgeted: "2500.00",
        added_mid_month: "0.00",
        spent: "2500.00",
        remaining: "0.00",
      },
    ]),
  ).toBeUndefined();
});

test("closed_month_subtitle_names_housing_leftover_stayed_as_leftover_ready_to_assign", () => {
  expect(
    closedHousingExtraSubtitle(
      "2026-09",
      [
        {
          category: "Housing",
          originally_budgeted: "1750.00",
          added_mid_month: "0.00",
          spent: "1457.42",
          remaining: "0.00",
        },
      ],
      { nextRolledIn: "0.00" },
    ),
  ).toBe("Housing leftover stayed in Sep as leftover Ready to assign");
  expect(
    closedHousingExtraSubtitle("2026-09", [
      {
        category: "Housing",
        originally_budgeted: "1750.00",
        added_mid_month: "0.00",
        spent: "1457.42",
        remaining: "0.00",
      },
    ]),
  ).toBeUndefined();
});

test("closed_month_subtitle_omits_housing_line_when_remaining_stayed_in_envelope", () => {
  expect(
    closedHousingExtraSubtitle(
      "2026-09",
      [
        {
          category: "Housing",
          originally_budgeted: "1750.00",
          added_mid_month: "0.00",
          spent: "1457.42",
          remaining: "292.58",
        },
      ],
      { nextRolledIn: "0.00" },
    ),
  ).toBeUndefined();
});

test("month_end_budget_callout_is_null_without_month_end_or_remaining", () => {
  expect(
    monthEndBudgetCallout({
      points: [{ date: "2026-10-05", projected: "3039.36" }],
      envelopeRemaining: "100.00",
      todayIso: "2026-09-05",
    }),
  ).toBeNull();
  expect(
    monthEndBudgetCallout({
      points: [{ date: "2026-09-30", projected: "2636.35" }],
      envelopeRemaining: "0.00",
      todayIso: "2026-09-05",
    }),
  ).toBeNull();
});

test("NMR-499: Room amounts carry a thousands separator", () => {
  const story = leftoverStory(400, 4584.02, 50);
  expect(story.roomLabel).toBe("Room to spend · $4,534.02");
  const chips = cashFlowStoryChips({
    start: { date: "2026-10-01", projected: 4784.02 },
    lowPoint: { date: "2026-10-12", projected: 7146.02 },
    floor: 50,
  });
  expect(chips.find((chip) => chip.id === "room").value).toBe("$7,096.02");
  expect(chips.find((chip) => chip.id === "next-dip").detail).toBe("$7,146.02");
});
