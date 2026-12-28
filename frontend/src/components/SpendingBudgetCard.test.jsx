import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import SpendingBudgetCard from "./SpendingBudgetCard.jsx";

const envelopes = [
  { category: "Groceries", assigned: "200.00", spent: "50.00", remaining: "150.00" },
  { category: "Medication", assigned: "100.00", spent: "106.39", remaining: "-6.39" },
  { category: "Housing", assigned: "1000.00", spent: "400.00", remaining: "600.00" },
  { category: "Transfer", assigned: "0.00", spent: "300.00", remaining: "-300.00" },
];

test("spending card reconciles envelopes minus overspend and keeps every spending category", async () => {
  const user = userEvent.setup();
  const onSend = vi.fn();
  render(
    <SpendingBudgetCard
      envelopes={envelopes}
      readyToAssign="3047.42"
      showSendToSavings
      onSendToSavings={onSend}
    />,
  );

  expect(screen.getByTestId("rta")).toHaveTextContent(
    "Ready to Assign $3,047.42 · Unassigned · not in any envelope",
  );
  expect(screen.getByTestId("rta-dot")).toBeInTheDocument();
  expect(screen.getByTestId("rta")).not.toHaveClass("nmr-hero-money");
  expect(screen.getByTestId("rta-copy")).toHaveClass("nmr-rta-copy");
  expect(screen.getByTestId("spending-left-total")).toHaveTextContent("$750.00");
  expect(screen.getByTestId("spending-left-total")).toHaveTextContent("left");
  expect(screen.getByTestId("spending-left-total")).toHaveClass("nmr-floor-money");
  expect(screen.getByTestId("spending-budgeted")).toHaveTextContent("of $1,300.00 budgeted this month");
  expect(screen.getByTestId("spending-reconcile")).toHaveTextContent(
    "$6.39 over in Medication · already in Ready to Assign",
  );

  const discretionary = screen.getByTestId("spending-section-discretionary");
  const fixed = screen.getByTestId("spending-section-fixed");
  expect(discretionary).toHaveTextContent("Discretionary");
  expect(fixed).toHaveTextContent("Fixed / Scheduled");
  expect(discretionary.textContent.indexOf("Medication")).toBeLessThan(
    discretionary.textContent.indexOf("Groceries"),
  );
  expect(screen.getByTestId("spending-row-Medication")).toBeInTheDocument();
  expect(screen.getByTestId("spending-over-Medication")).toHaveTextContent("Over $6.39");
  expect(screen.getByTestId("spending-row-Medication").querySelector(".nmr-floor-cat")).toContainElement(
    screen.getByTestId("spending-over-Medication"),
  );
  expect(screen.getByTestId("warning-icon")).toBeInTheDocument();
  expect(screen.getByTestId("spending-left-Medication")).toHaveTextContent("$0.00");
  expect(screen.getByTestId("spending-left-Medication")).toHaveClass("is-over");
  expect(screen.getByTestId("spending-spent-Medication")).toHaveClass("is-over");
  expect(screen.getByTestId("spending-fill-Medication")).toHaveClass("is-over");
  expect(screen.getByTestId("spending-fill-Medication")).toHaveStyle({ width: "100%" });
  expect(screen.queryByTestId("category-icon-Medication")).not.toBeInTheDocument();
  expect(screen.queryByTestId("category-icon-Groceries")).not.toBeInTheDocument();
  expect(screen.queryByTestId("spending-row-Transfer")).not.toBeInTheDocument();
  expect(screen.getByTestId("spending-subtotal-discretionary")).toHaveTextContent("$150.00 left");
  expect(screen.getByTestId("spending-subtotal-fixed")).toHaveTextContent("$600.00 left");

  await user.click(screen.getByRole("button", { name: /^assign to savings envelope$/i }));
  expect(onSend).toHaveBeenCalledTimes(1);
});

test("hides a category only when budgeted, spent, and available are all zero", () => {
  render(
    <SpendingBudgetCard
      envelopes={[
        { category: "Groceries", assigned: "200.00", spent: "50.00", remaining: "150.00" },
        { category: "Pet", assigned: "0.00", spent: "0.00", remaining: "0.00" },
        { category: "Insurance", assigned: "0.00", spent: "0.00", remaining: "0.00" },
        { category: "Housing", assigned: "1000.00", spent: "400.00", remaining: "600.00" },
      ]}
      readyToAssign="3047.42"
    />,
  );

  expect(screen.queryByTestId("spending-row-Pet")).not.toBeInTheDocument();
  expect(screen.queryByText(/^Pet$/)).not.toBeInTheDocument();
  expect(screen.queryByTestId("spending-row-Insurance")).not.toBeInTheDocument();
  expect(screen.getByTestId("spending-row-Groceries")).toHaveTextContent("$50.00 spent of $200.00");
  expect(screen.getByTestId("spending-row-Housing")).toBeInTheDocument();
  expect(screen.getByTestId("spending-section-discretionary")).toBeInTheDocument();
  expect(screen.getByTestId("spending-section-fixed")).toBeInTheDocument();
  expect(screen.getByTestId("spending-left-total")).toHaveTextContent("$750.00");
  expect(screen.getByTestId("spending-budgeted")).toHaveTextContent("of $1,200.00 budgeted this month");
  expect(screen.getByTestId("spending-subtotal-discretionary")).toHaveTextContent("$150.00 left");
  expect(screen.getByTestId("spending-subtotal-fixed")).toHaveTextContent("$600.00 left");
  expect(screen.getByTestId("rta")).toHaveTextContent(
    "Ready to Assign $3,047.42 · Unassigned · not in any envelope",
  );
});

test("a zero-budget overspend or nonzero balance still renders", () => {
  render(
    <SpendingBudgetCard
      envelopes={[
        { category: "Pet", assigned: "0.00", spent: "12.00", remaining: "-12.00" },
        { category: "Gifts", assigned: "0.00", spent: "0.00", remaining: "8.00" },
        { category: "Fun", assigned: "0.00", spent: "4.00", remaining: "0.00" },
      ]}
      readyToAssign="0.00"
    />,
  );

  expect(screen.getByTestId("spending-row-Pet")).toHaveTextContent("$12.00 spent of $0.00");
  expect(screen.getByTestId("spending-over-Pet")).toHaveTextContent("Over $12.00");
  expect(screen.getByTestId("spending-left-Pet")).toHaveTextContent("$0.00");
  expect(screen.getByTestId("spending-row-Gifts")).toHaveTextContent("$0.00 spent of $0.00");
  expect(screen.getByTestId("spending-left-Gifts")).toHaveTextContent("$8.00");
  expect(screen.getByTestId("spending-row-Fun")).toHaveTextContent("$4.00 spent of $0.00");
  expect(screen.getByTestId("spending-left-total")).toHaveTextContent("$8.00");
  expect(screen.getByTestId("spending-budgeted")).toHaveTextContent("of $0.00 budgeted this month");
  expect(screen.getByTestId("rta")).toHaveTextContent("Ready to Assign $0.00");
});

test("an empty group drops its header and the spacer above it", () => {
  render(
    <SpendingBudgetCard
      envelopes={[
        { category: "Pet", assigned: "0.00", spent: "0.00", remaining: "0.00" },
        { category: "Gifts", assigned: "0.00", spent: "0.00", remaining: "0.00" },
        { category: "Housing", assigned: "1000.00", spent: "0.00", remaining: "1000.00" },
      ]}
      readyToAssign="40.00"
    />,
  );

  expect(screen.queryByTestId("spending-section-discretionary")).not.toBeInTheDocument();
  expect(screen.queryByRole("heading", { name: "Discretionary" })).not.toBeInTheDocument();
  expect(screen.queryByTestId("spending-row-Pet")).not.toBeInTheDocument();
  expect(screen.getByTestId("spending-section-fixed")).toBeInTheDocument();
  expect(screen.getByTestId("spending-row-Housing")).toHaveTextContent("$0.00 spent of $1,000.00");
  expect(screen.getByTestId("spending-left-total")).toHaveTextContent("$1,000.00");
  expect(screen.getByTestId("spending-budgeted")).toHaveTextContent("of $1,000.00 budgeted this month");
  expect(screen.getByTestId("rta")).toHaveTextContent("Ready to Assign $40.00");

  const card = screen.getByTestId("spending-box");
  const fixed = screen.getByTestId("spending-section-fixed");
  expect(card.querySelector("hr")).not.toBeInTheDocument();
  expect(card.querySelectorAll(".nmr-spend-section")).toHaveLength(1);
  expect(screen.getByTestId("spending-budgeted").nextElementSibling).toBe(fixed);
  expect(fixed.previousElementSibling).toBe(screen.getByTestId("spending-budgeted"));

  cleanup();
  render(
    <SpendingBudgetCard
      envelopes={[
        { category: "Groceries", assigned: "40.00", spent: "10.00", remaining: "30.00" },
        { category: "Insurance", assigned: "0.00", spent: "0.00", remaining: "0.00" },
      ]}
      readyToAssign="40.00"
    />,
  );
  const discretionary = screen.getByTestId("spending-section-discretionary");
  const budgeted = screen.getByTestId("spending-budgeted");
  expect(screen.queryByTestId("spending-section-fixed")).not.toBeInTheDocument();
  expect(screen.queryByRole("heading", { name: "Fixed / Scheduled" })).not.toBeInTheDocument();
  expect(screen.getByTestId("spending-box").querySelector("hr")).not.toBeInTheDocument();
  expect(screen.getByTestId("spending-box").querySelectorAll(".nmr-spend-section")).toHaveLength(1);
  expect(budgeted.nextElementSibling).toBe(discretionary);
  expect(discretionary.nextElementSibling).toBeNull();
});

test("reconcile line is hidden when no category is overspent", () => {
  render(
    <SpendingBudgetCard
      envelopes={[{ category: "Groceries", assigned: "200.00", spent: "50.00", remaining: "150.00" }]}
      readyToAssign="0.00"
    />,
  );
  expect(screen.queryByTestId("spending-reconcile")).not.toBeInTheDocument();
  expect(screen.getByTestId("rta")).toHaveTextContent("Ready to Assign $0.00");
  expect(screen.getByText("All assigned")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /assign to savings envelope/i })).not.toBeInTheDocument();
});

test("two dollars over covers from ready to assign once and floors the row", () => {
  render(
    <SpendingBudgetCard
      envelopes={[
        {
          category: "Dining",
          assigned: "10.00",
          spent: "12.00",
          remaining: "-2.00",
          spent_cleared: "10.00",
          spent_planned: "2.00",
        },
        { category: "Groceries", assigned: "300.00", spent: "50.00", remaining: "250.00", spent_cleared: "50.00" },
      ]}
      readyToAssign="5.00"
    />,
  );
  expect(screen.getByTestId("spending-left-Dining")).toHaveTextContent("$0.00");
  expect(screen.getByTestId("spending-over-Dining")).toHaveTextContent("Over $2.00");
  expect(screen.getByTestId("spending-spent-Dining")).toHaveTextContent("$12.00 spent");
  expect(screen.getByTestId("spending-fill-Dining")).toHaveStyle({ width: "100%" });
  expect(screen.getByTestId("spending-left-Groceries")).toHaveTextContent("$250.00");
  expect(screen.getByTestId("spending-left-total")).toHaveTextContent("$250.00");
  expect(screen.getByTestId("rta")).toHaveTextContent("Ready to Assign $3.00");
  expect(screen.getByTestId("spending-reconcile")).toHaveTextContent(
    "$2.00 over in Dining · covered from Ready to Assign",
  );
  expect(screen.queryByTestId("spending-shortfall")).not.toBeInTheDocument();
});

test("cash overspend already in ready to assign is not subtracted twice", () => {
  render(
    <SpendingBudgetCard
      envelopes={[
        {
          category: "Dining",
          assigned: "10.00",
          spent: "12.00",
          remaining: "-2.00",
          spent_cleared: "12.00",
          spent_planned: "0.00",
        },
      ]}
      readyToAssign="8.00"
    />,
  );
  expect(screen.getByTestId("spending-left-Dining")).toHaveTextContent("$0.00");
  expect(screen.getByTestId("spending-over-Dining")).toHaveTextContent("Over $2.00");
  expect(screen.getByTestId("spending-spent-Dining")).toHaveTextContent("$12.00 spent");
  expect(screen.getByTestId("rta")).toHaveTextContent("Ready to Assign $8.00");
  expect(screen.getByTestId("rta")).not.toHaveTextContent("$6.00");
  expect(screen.getByTestId("spending-reconcile")).toHaveTextContent("already in Ready to Assign");
});

test("ready to assign smaller than the overage shows the shortfall", () => {
  render(
    <SpendingBudgetCard
      envelopes={[
        {
          category: "Dining",
          assigned: "10.00",
          spent: "12.00",
          remaining: "-2.00",
          spent_cleared: "10.00",
          spent_planned: "2.00",
        },
        {
          category: "Snacks",
          assigned: "4.00",
          spent: "7.00",
          remaining: "-3.00",
          spent_cleared: "4.00",
          spent_planned: "3.00",
        },
      ]}
      readyToAssign="4.00"
    />,
  );
  expect(screen.getByTestId("spending-left-Dining")).toHaveTextContent("$0.00");
  expect(screen.getByTestId("spending-left-Snacks")).toHaveTextContent("$0.00");
  expect(screen.getByTestId("spending-over-Dining")).toHaveTextContent("Over $2.00");
  expect(screen.getByTestId("spending-over-Snacks")).toHaveTextContent("Over $3.00");
  expect(screen.getByTestId("spending-spent-Dining")).toHaveTextContent("$12.00 spent");
  expect(screen.getByTestId("spending-spent-Snacks")).toHaveTextContent("$7.00 spent");
  expect(screen.getByTestId("rta")).toHaveTextContent("Ready to Assign $0.00");
  expect(screen.getByTestId("spending-shortfall")).toHaveTextContent("Short $1.00");
  expect(screen.getByTestId("spending-shortfall-Snacks")).toHaveTextContent("Short $1.00");
  expect(screen.queryByTestId("spending-shortfall-Dining")).not.toBeInTheDocument();
});
