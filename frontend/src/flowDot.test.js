import { FLOW_DOTS, flowDotForAmount } from "./flowDot.js";

test("a positive amount is Income", () => {
  expect(flowDotForAmount("1800.00")).toEqual({
    kind: "income",
    label: "Income",
    name: "Income",
  });
  expect(flowDotForAmount(42)).toEqual({
    kind: "income",
    label: "Income",
    name: "Income",
  });
  expect(flowDotForAmount("+12.50").name).toBe("Income");
});

test("a negative amount is Expense", () => {
  expect(flowDotForAmount("-42.10")).toEqual({
    kind: "expense",
    label: "Expense",
    name: "Expense",
  });
  expect(flowDotForAmount(-1).name).toBe("Expense");
});

test("zero and blank amounts have no corner dot, and negative zero counts as zero", () => {
  for (const amount of ["0", "0.00", "0.0", "-0.00", "-0", "+0.00", "+0", "", "   ", null, undefined]) {
    expect(flowDotForAmount(amount)).toBeNull();
  }
});

test("the legend lists Income then Expense", () => {
  expect(FLOW_DOTS.map((dot) => dot.label)).toEqual(["Income", "Expense"]);
  expect(FLOW_DOTS.map((dot) => dot.kind)).toEqual(["income", "expense"]);
});
