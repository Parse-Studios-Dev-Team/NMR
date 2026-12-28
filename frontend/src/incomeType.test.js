import { suggestIncomeType } from "./incomeType.js";

test("a paycheck inflow suggests payroll, and a bonus payee suggests bonus", () => {
  expect(suggestIncomeType({ amount: "2000.00", payee: "Paycheck", category: "" })).toBe("payroll");
  expect(suggestIncomeType({ amount: "2000.00", payee: "Acme Corp", category: "Income" })).toBe("payroll");
  expect(suggestIncomeType({ amount: "850", payee: "Housemate Rent Split", category: "Income" })).toBe("other");
  expect(suggestIncomeType({ amount: "1200", payee: "Roommate share", category: "Income" })).toBe("other");
  expect(suggestIncomeType({ amount: "250", payee: "Expense Reimbursement", category: "Income" })).toBe("other");
  expect(suggestIncomeType({ amount: "95", payee: "Store Refund", category: "Income" })).toBe("other");
  expect(suggestIncomeType({ amount: "400", payee: "Savings Transfer", category: "Income" })).toBe("transfer");
  expect(suggestIncomeType({ amount: "500", payee: "Year-end bonus", category: "" })).toBe("bonus");
  expect(suggestIncomeType({ amount: "40", payee: "Sweep", category: "Transfer" })).toBe("transfer");
  expect(suggestIncomeType({ amount: "40", payee: "Sweep", transferAccountId: "2" })).toBe("transfer");
  expect(suggestIncomeType({ amount: "2000.00", payee: "Salary", category: "" })).toBe("payroll");
  expect(suggestIncomeType({ amount: "2000.00", payee: "Acme", category: "Salary" })).toBe("payroll");
  expect(suggestIncomeType({ amount: "2000.00", payee: "Direct deposit", category: "" })).toBe("payroll");
  expect(suggestIncomeType({ amount: "2000.00", payee: "Acme", category: "Direct deposit" })).toBe("payroll");
  expect(suggestIncomeType({ amount: "15", payee: "Side gig", category: "" })).toBe("other");
  expect(suggestIncomeType({ amount: "-40", payee: "Paycheck" })).toBeNull();
});
