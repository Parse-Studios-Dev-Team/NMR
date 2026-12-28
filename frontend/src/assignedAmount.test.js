import { assignedAmountError } from "./assignedAmount.js";

test("non-numeric envelope assignment matches the ledger decimal message", () => {
  expect(assignedAmountError("nope")).toBe("Enter an amount like 12.34.");
  expect(assignedAmountError("abc")).toBe("Enter an amount like 12.34.");
  expect(assignedAmountError("12.2.2")).toBe("Enter an amount like 12.34.");
  expect(assignedAmountError("1.239")).toBe("Use at most 2 decimal places.");
  expect(assignedAmountError("1000000.01")).toBe("Amount must be at most 1,000,000.00.");
  expect(assignedAmountError("1000000.00")).toBe("");
});

test("a real assigned amount and zero are not decimal errors", () => {
  expect(assignedAmountError("")).toBe("");
  expect(assignedAmountError("0")).toBe("");
  expect(assignedAmountError("80.00")).toBe("");
  expect(assignedAmountError(" 50 ")).toBe("");
});
