import { COVER_EMPTY_HINT, COVER_THIN_HINT, coverPresentation } from "./coverHonesty.js";

test("cover_at_zero_rta_is_disabled_and_does_not_imply_spending_ready_to_assign", () => {
  expect(coverPresentation({ overage: 74.46, readyToAssign: "0.00" })).toEqual({
    kind: "empty",
    enabled: false,
    label: "Cover $74.46",
    hint: COVER_EMPTY_HINT,
  });
  expect(COVER_EMPTY_HINT).toMatch(/does not spend/i);
  expect(COVER_EMPTY_HINT).toMatch(/overspend/i);
  expect(COVER_EMPTY_HINT).not.toMatch(/pink/i);
  expect(COVER_EMPTY_HINT).not.toMatch(/from ready to assign/i);
});

test("cover_at_negative_rta_is_the_empty_path", () => {
  const cover = coverPresentation({ overage: 50, readyToAssign: "-12.00" });
  expect(cover.kind).toBe("empty");
  expect(cover.enabled).toBe(false);
  expect(cover.hint).toMatch(/over-assigned/i);
  expect(cover.hint).not.toMatch(/ready to assign is empty/i);
  expect(cover.hint).toMatch(/does not spend/i);
});

test("cover_at_thin_rta_stays_enabled_and_names_the_overspend_path", () => {
  expect(coverPresentation({ overage: "84.45", readyToAssign: "40.12" })).toEqual({
    kind: "thin",
    enabled: true,
    label: "Cover $84.45",
    hint: COVER_THIN_HINT,
  });
  expect(COVER_THIN_HINT).toMatch(/overspend path/i);
  expect(COVER_THIN_HINT).toMatch(/does not spend Ready to assign/i);
});

test("cover_when_rta_covers_the_overage_keeps_the_plain_cta", () => {
  expect(coverPresentation({ overage: 50, readyToAssign: "50.00" })).toEqual({
    kind: "funded",
    enabled: true,
    label: "Cover $50.00",
    hint: null,
  });
  expect(coverPresentation({ overage: 50, readyToAssign: "100.00" }).hint).toBeNull();
});

test("cover_without_rta_context_keeps_the_plain_enabled_cta", () => {
  expect(coverPresentation({ overage: 50 })).toEqual({
    kind: "funded",
    enabled: true,
    label: "Cover $50.00",
    hint: null,
  });
});

test("cover_names_the_ready_to_assign_slice_when_cleared_overspend_is_already_out", () => {
  const mixed = coverPresentation({
    overage: 58.43,
    readyToAssign: "263.33",
    readyToAssignUse: 22.22,
  });
  expect(mixed.enabled).toBe(true);
  expect(mixed.label).toBe("Cover $58.43 (uses $22.22 of Ready to assign)");
  expect(mixed.hint).toMatch(/22\.22/);
  expect(mixed.hint).toMatch(/already out/i);

  const unchanged = coverPresentation({
    overage: 74.46,
    readyToAssign: "299.54",
    readyToAssignUse: 0,
  });
  expect(unchanged.enabled).toBe(true);
  expect(unchanged.label).toBe("Cover $74.46 (Ready to assign unchanged)");
  expect(unchanged.hint).toMatch(/does not change/i);
  expect(unchanged.hint).not.toMatch(/spends Ready to assign/i);
});

test("cover_presentation_is_null_without_overage", () => {
  expect(coverPresentation({ overage: 0, readyToAssign: "0.00" })).toBeNull();
  expect(coverPresentation({ overage: -10, readyToAssign: "20.00" })).toBeNull();
  expect(coverPresentation({})).toBeNull();
});
