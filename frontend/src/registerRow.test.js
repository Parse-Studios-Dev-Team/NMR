import {
  categoryStatusText,
  formatRegisterAmount,
  registerAmountClass,
  registerDayNumber,
} from "./registerRow.js";

const MINUS = "\u2212";

test("the status line uses a middle dot with spaces on both sides", () => {
  const line = categoryStatusText("Vehicle", "Planned");
  expect(line).toBe("Vehicle \u00B7 Planned");
  expect(line).not.toBe("Vehicle-Planned");
  expect(line.charCodeAt("Vehicle".length + 1)).toBe(0x00b7);
});

test("expense amounts use a true minus and income amounts use a leading plus", () => {
  expect(formatRegisterAmount("-1650.00")).toBe(`${MINUS}$1,650.00`);
  expect(formatRegisterAmount("-12.50")).toBe(`${MINUS}$12.50`);
  expect(formatRegisterAmount("-250.00")).toBe(`${MINUS}$250.00`);
  expect(formatRegisterAmount("3200.00")).toBe("+$3,200.00");
  expect(formatRegisterAmount("1800.00")).toBe("+$1,800.00");
  expect(formatRegisterAmount("80.00")).toBe("+$80.00");
  expect(formatRegisterAmount("+12.99")).toBe("+$12.99");
  expect(formatRegisterAmount("-1650.00").charCodeAt(0)).toBe(0x2212);
  expect(formatRegisterAmount("1800.00").startsWith("+")).toBe(true);
  expect(formatRegisterAmount("-12.50").includes("-")).toBe(false);
});

test("zero and blank amounts render 0.00 with no sign", () => {
  for (const amount of ["0", "0.00", "0.0", "-0.00", "+0.00", "-0", "", "   ", null, undefined]) {
    expect(formatRegisterAmount(amount)).toBe("$0.00");
  }
});

test("register amount classes use the signed amount tokens", () => {
  expect(registerAmountClass("-12.50")).toBe("nmr-register-amount--expense");
  expect(registerAmountClass("-1650.00")).toBe("nmr-register-amount--expense");
  expect(registerAmountClass("1800.00")).toBe("nmr-register-amount--income");
  expect(registerAmountClass("+12.99")).toBe("nmr-register-amount--income");
  expect(registerAmountClass("0.00")).toBe("nmr-register-amount--zero");
  expect(registerAmountClass("-0.00")).toBe("nmr-register-amount--zero");
  expect(registerAmountClass("")).toBe("nmr-register-amount--zero");
  expect(registerAmountClass(null)).toBe("nmr-register-amount--zero");
  expect(registerAmountClass("   ")).toBe("nmr-register-amount--zero");
});

test("the desktop date cell is the day of the month", () => {
  expect(registerDayNumber("2026-11-09")).toBe("9");
  expect(registerDayNumber("2026-11-07")).toBe("7");
});
