import { formatMoney, formatSignedMoney } from "./formatMoney.js";

test("format_money_is_dollar_grouped_cents", () => {
  expect(formatMoney("6574.54")).toBe("$6,574.54");
  expect(formatMoney("987.50")).toBe("$987.50");
  expect(formatMoney("1000.00")).toBe("$1,000.00");
  expect(formatMoney("0.00")).toBe("$0.00");
  expect(formatMoney("-20.00")).toBe("-$20.00");
});

test("format_money_returns_empty_for_non_numeric", () => {
  expect(formatMoney(undefined)).toBe("");
  expect(formatMoney("not-a-number")).toBe("not-a-number");
});

test("format_money_never_formats_negative_zero", () => {
  expect(formatMoney(-0)).toBe("$0.00");
  expect(formatMoney("-0.00")).toBe("$0.00");
  expect(formatMoney(-0.001)).toBe("$0.00");
});

test("format_signed_money_prefixes_plus_for_positive_net", () => {
  expect(formatSignedMoney("1294.00")).toBe("+$1,294.00");
  expect(formatSignedMoney("0.00")).toBe("$0.00");
  expect(formatSignedMoney("-20.00")).toBe("-$20.00");
});
