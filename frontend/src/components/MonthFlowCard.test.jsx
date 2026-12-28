import { render, screen } from "@testing-library/react";
import { monthFlowRows, monthFlowWalkCents } from "../monthFlow.js";
import MonthFlowCard from "./MonthFlowCard.jsx";

function amountCents(value) {
  const [whole, frac = ""] = String(value).replace("-", "").split(".");
  return Number(whole) * 100 + Number((frac + "00").slice(0, 2));
}

function renderedWalkCents() {
  const card = screen.getByTestId("month-flow");
  return [...card.querySelectorAll("[data-walk='true']")].reduce((sum, row) => {
    const cents = amountCents(row.getAttribute("data-amount"));
    return sum + (row.getAttribute("data-direction") === "out" ? -cents : cents);
  }, 0);
}

function ledgerRowIds() {
  const card = screen.getByTestId("month-flow");
  return [...card.children].map((child) => child.getAttribute("data-testid")).filter(Boolean);
}

test("option C compact ledger uses teal income coral glyph and ink spend", () => {
  render(
    <MonthFlowCard
      income="4820.00"
      expenses="3526.00"
      net="1294.00"
      incomeStatus="cleared"
      expenseStatus="planned"
    />,
  );

  const card = screen.getByTestId("month-flow");
  expect(card).toHaveClass("nmr-month-flow");
  expect(card).toHaveTextContent("Income & expenses");
  expect(screen.getByTestId("month-flow-income-amount")).toHaveTextContent("$4,820.00");
  expect(screen.getByTestId("month-flow-income-amount")).toHaveStyle({ color: "var(--nmr-spend-bar)" });
  expect(screen.getByTestId("month-flow-expenses-amount")).toHaveTextContent("$3,526.00");
  expect(screen.getByTestId("month-flow-expenses-amount")).toHaveStyle({ color: "var(--nmr-floor-card-text)" });
  expect(screen.getByTestId("month-flow-net-amount")).toHaveTextContent("+$1,294.00");
  expect(screen.getByTestId("month-flow-net-amount")).toHaveStyle({ color: "var(--nmr-spend-bar)" });
  expect(screen.queryByTestId("month-flow-expense-glyph")).not.toBeInTheDocument();
  expect(screen.queryByTestId("month-flow-from-last-month")).not.toBeInTheDocument();
  expect(ledgerRowIds()).toEqual(["month-flow-income", "month-flow-expenses", "month-flow-net"]);
  expect(card.querySelector(".MuiChip-root")).toBeNull();
  expect(card).not.toHaveStyle({ backgroundColor: "rgb(253, 47, 128)" });
});

test("blank cash carried in stays off the ledger", () => {
  render(
    <MonthFlowCard
      income="100.00"
      fromLastMonth=""
      expenses="40.00"
      net="60.00"
      incomeStatus="cleared"
      expenseStatus="cleared"
    />,
  );

  expect(screen.queryByTestId("month-flow-from-last-month")).not.toBeInTheDocument();
  expect(ledgerRowIds()).toEqual(["month-flow-income", "month-flow-expenses", "month-flow-net"]);
});

test("negative net uses coral not brand pink", () => {
  render(
    <MonthFlowCard
      income="100.00"
      expenses="140.00"
      net="-40.00"
      incomeStatus="cleared"
      expenseStatus="cleared"
    />,
  );

  expect(screen.getByTestId("month-flow-net-amount")).toHaveTextContent("-$40.00");
  expect(screen.getByTestId("month-flow-net-amount")).toHaveStyle({ color: "var(--nmr-flow-negative)" });
  expect(screen.getByTestId("month-flow-net-amount")).not.toHaveStyle({ color: "#FF4D9A" });
  expect(screen.getByTestId("month-flow-expense-chip")).toHaveTextContent("Cleared");
});

test("from last month is its own line and is not mixed into income", () => {
  render(
    <MonthFlowCard
      income="3000.00"
      fromLastMonth="400.00"
      expenses="0.00"
      net="3000.00"
      incomeStatus="cleared"
      expenseStatus="cleared"
    />,
  );

  expect(screen.getByTestId("month-flow-income")).toHaveTextContent("Income");
  expect(screen.getByTestId("month-flow-income-amount")).toHaveTextContent("$3,000.00");
  expect(screen.getByTestId("month-flow-from-last-month")).toHaveTextContent("Cash carried in");
  expect(screen.getByTestId("month-flow-from-last-month-chip")).toHaveTextContent(/ending cash/i);
  expect(screen.getByTestId("month-flow-from-last-month-chip")).not.toHaveTextContent("Leftover");
  expect(screen.getByTestId("month-flow-from-last-month-amount")).toHaveTextContent("$400.00");
  expect(screen.getByTestId("month-flow-income")).not.toHaveTextContent("$400.00");
  expect(screen.getByTestId("month-flow-net-chip")).toHaveTextContent("Not the amount left to assign");
  expect(ledgerRowIds()).toEqual([
    "month-flow-from-last-month",
    "month-flow-income",
    "month-flow-expenses",
    "month-flow-net",
  ]);
});

test("zero leftover ready to assign still shows from last month as 0", () => {
  render(
    <MonthFlowCard
      income="4650.00"
      fromLastMonth="0.00"
      expenses="0.00"
      net="4650.00"
      incomeStatus="planned"
      expenseStatus="cleared"
    />,
  );

  expect(screen.getByTestId("month-flow-from-last-month-amount")).toHaveTextContent("$0.00");
  expect(screen.getByTestId("month-flow-income-amount")).toHaveTextContent("$4,650.00");
});

test("to next month is cash after net and is not leftover ready to assign", () => {
  render(
    <MonthFlowCard
      income="8639.06"
      fromLastMonth="1432.84"
      expenses="7067.26"
      net="1571.80"
      toNextMonth="2500.00"
      incomeStatus="cleared"
      expenseStatus="planned"
    />,
  );

  const card = screen.getByTestId("month-flow");
  const row = screen.getByTestId("month-flow-to-next-month");
  expect(row).toHaveTextContent("Cash forecast at month end");
  expect(screen.getByTestId("month-flow-to-next-month-chip")).toHaveTextContent("Cash");
  expect(screen.getByTestId("month-flow-to-next-month-amount")).toHaveTextContent("$2,500.00");
  expect(screen.getByTestId("month-flow-net")).toHaveTextContent("+$1,571.80");
  expect(screen.getByTestId("month-flow-from-last-month-amount")).toHaveTextContent("$1,432.84");
  expect(row).not.toHaveTextContent("Ready to assign");
  expect(row).not.toHaveTextContent("Leftover");
  expect(card.innerHTML.indexOf("month-flow-net")).toBeLessThan(
    card.innerHTML.indexOf("month-flow-to-next-month"),
  );
  expect(ledgerRowIds()).toEqual([
    "month-flow-from-last-month",
    "month-flow-income",
    "month-flow-expenses",
    "month-flow-net",
    "month-flow-to-next-month",
  ]);
});

test("zero month-end cash still shows to next month as 0", () => {
  render(
    <MonthFlowCard
      income="100.00"
      fromLastMonth="0.00"
      expenses="100.00"
      net="0.00"
      toNextMonth="0.00"
      incomeStatus="cleared"
      expenseStatus="cleared"
    />,
  );

  expect(screen.getByTestId("month-flow-to-next-month-amount")).toHaveTextContent("$0.00");
});

test("closed month shows transfer and uncategorized rows that sum to cash", () => {
  const props = {
    income: "10157.70",
    incomeCleared: "10157.70",
    incomePlanned: "0.00",
    fromLastMonth: "1531.72",
    expenses: "9951.77",
    expenseCleared: "9951.77",
    expensePlanned: "0.00",
    net: "205.93",
    toNextMonth: "1432.84",
    incomeStatus: "cleared",
    expenseStatus: "cleared",
    adjustments: [
      { key: "transfers", label: "Transfers", amount: "287.58", direction: "out", chip: "Cleared" },
      { key: "uncategorized", label: "Uncategorized", amount: "17.23", direction: "out", chip: "Cleared" },
    ],
  };
  render(<MonthFlowCard {...props} />);

  expect(screen.getByTestId("month-flow-from-last-month-chip")).toHaveTextContent(/ending cash/i);
  expect(ledgerRowIds()).toEqual([
    "month-flow-from-last-month",
    "month-flow-income",
    "month-flow-expenses",
    "month-flow-net",
    "month-flow-adjustment-transfers",
    "month-flow-adjustment-uncategorized",
    "month-flow-to-next-month",
  ]);
  expect(screen.getByTestId("month-flow-adjustment-transfers")).toHaveTextContent("Transfers");
  expect(screen.getByTestId("month-flow-adjustment-transfers-amount")).toHaveTextContent("$287.58");
  expect(screen.getByTestId("month-flow-adjustment-transfers")).toHaveAttribute("data-direction", "out");
  expect(screen.getByTestId("month-flow-adjustment-uncategorized")).toHaveTextContent("Uncategorized");
  expect(screen.getByTestId("month-flow-adjustment-uncategorized-amount")).toHaveTextContent("$17.23");
  expect(screen.getByTestId("month-flow-net-chip")).toHaveTextContent("Not the amount left to assign");
  expect(screen.getByTestId("month-flow-to-next-month-amount")).toHaveTextContent("$1,432.84");
  expect(renderedWalkCents()).toBe(143284);
  expect(monthFlowWalkCents(monthFlowRows(props))).toBe(143284);
});

test("live month shows cleared and planned rows that still sum to cash", () => {
  const props = {
    income: "625.00",
    incomeCleared: "500.00",
    incomePlanned: "125.00",
    fromLastMonth: "1000.00",
    expenses: "110.00",
    expenseCleared: "80.00",
    expensePlanned: "30.00",
    net: "515.00",
    toNextMonth: "1393.00",
    incomeStatus: "mixed",
    expenseStatus: "mixed",
    adjustments: [
      { key: "transfers", label: "Transfers", amount: "60.00", direction: "out", chip: "Cleared" },
      {
        key: "uncategorized",
        label: "Uncategorized",
        amount: "17.00",
        direction: "out",
        chip: "Cleared and planned",
      },
      { key: "planned_debt", label: "Planned debt", amount: "45.00", direction: "out", chip: "Planned" },
      {
        key: "planned_not_cleared",
        label: "Planned, not cleared",
        amount: "0.00",
        direction: "in",
        chip: "Planned",
      },
    ],
  };
  render(<MonthFlowCard {...props} />);

  expect(screen.getByTestId("month-flow-income-amount")).toHaveTextContent("$625.00");
  expect(screen.getByTestId("month-flow-income-chip")).toHaveTextContent("$500.00 received");
  expect(screen.getByTestId("month-flow-income-chip")).toHaveTextContent("$125.00 expected");
  expect(screen.getByTestId("month-flow-expenses-amount")).toHaveTextContent("$110.00");
  expect(screen.getByTestId("month-flow-expense-chip")).toHaveTextContent("$80.00 posted");
  expect(screen.getByTestId("month-flow-expense-chip")).toHaveTextContent("$30.00 planned");
  expect(screen.getByTestId("month-flow-adjustment-planned_debt")).toHaveTextContent("Planned debt");
  expect(screen.getByTestId("month-flow-adjustment-planned_debt-chip")).toHaveTextContent("Planned");
  expect(screen.queryByTestId("month-flow-adjustment-planned_not_cleared")).not.toBeInTheDocument();
  expect(screen.getByTestId("month-flow-to-next-month-amount")).toHaveTextContent("$1,393.00");
  expect(ledgerRowIds()).toEqual([
    "month-flow-from-last-month",
    "month-flow-income",
    "month-flow-expenses",
    "month-flow-net",
    "month-flow-adjustment-transfers",
    "month-flow-adjustment-uncategorized",
    "month-flow-adjustment-planned_debt",
    "month-flow-to-next-month",
  ]);
  expect(renderedWalkCents()).toBe(139300);
});
