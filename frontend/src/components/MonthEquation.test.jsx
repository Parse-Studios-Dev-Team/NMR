import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import MonthEquation from "./MonthEquation.jsx";

const MINUS = "\u2212";

const envelopes = [
  {
    category: "Groceries",
    assigned: "200.00",
    spent: "80.00",
    remaining: "120.00",
    activity: [
      { payee: "ACME MARKET", occurred_on: "2026-11-04", amount: "80.00", status: "cleared" },
      { payee: "CORNER GROCER", occurred_on: "2026-11-02", amount: "40.00", status: "cleared" },
      { payee: "ACME MARKET REFUND", occurred_on: "2026-11-09", amount: "+5.00", status: "cleared" },
      { payee: "OLD MARKET", occurred_on: "2026-10-30", amount: "9.00", status: "cleared" },
    ],
  },
  {
    category: "Dining",
    assigned: "80.00",
    spent: "12.50",
    remaining: "67.50",
    activity: [{ payee: "CHIPOTLE", occurred_on: "2026-11-08", amount: "12.50", status: "cleared" }],
  },
  {
    category: "Buffer",
    assigned: "25.00",
    spent: "0.00",
    remaining: "25.00",
    activity: [{ payee: "Adjustment", occurred_on: "2026-11-01", amount: "0.00", status: "cleared" }],
  },
  {
    category: "Personal",
    assigned: "10.00",
    spent: "0.00",
    remaining: "10.00",
    activity: [],
  },
  {
    category: "Transfer",
    assigned: "0.00",
    spent: "200.00",
    remaining: "-200.00",
    activity: [
      { payee: "Transfer to Ally Savings", amount: "200.00", status: "cleared" },
    ],
  },
];

function renderEquation({ month = "2026-11", onReviewEnvelope = () => {} } = {}) {
  return render(
    <MonthEquation
      budget={{ ready_to_assign: "100.00" }}
      month={month}
      accountId={1}
      envelopes={envelopes}
      canWrite={false}
      showFloor={false}
      showAssignToSavings={false}
      onAssignToSavings={() => {}}
      onReviewEnvelope={onReviewEnvelope}
    />,
  );
}

test("an envelope starts collapsed and toggles its own month transactions", async () => {
  const user = userEvent.setup();
  const onReviewEnvelope = vi.fn();
  renderEquation({ onReviewEnvelope });

  expect(screen.queryByText("ACME MARKET")).not.toBeInTheDocument();
  expect(screen.queryByText("CHIPOTLE")).not.toBeInTheDocument();
  const groceries = screen.getByTestId("envelope-Groceries");
  expect(groceries).toHaveAttribute("aria-expanded", "false");

  await user.click(groceries);

  expect(onReviewEnvelope).not.toHaveBeenCalled();
  expect(groceries).toHaveAttribute("aria-expanded", "true");
  const list = screen.getByTestId("envelope-transactions-Groceries");
  expect(list).toHaveTextContent("Nov 4");
  expect(list).toHaveTextContent("ACME MARKET");
  expect(list).toHaveTextContent("Nov 2");
  expect(list).toHaveTextContent("CORNER GROCER");
  expect(list).not.toHaveTextContent("OLD MARKET");
  expect(list).not.toHaveTextContent("CHIPOTLE");
  expect(screen.queryByTestId("envelope-transactions-Dining")).not.toBeInTheDocument();

  const costco = within(list).getByText("ACME MARKET").closest("li");
  const costcoAmount = within(costco).getByTestId("envelope-transaction-amount");
  expect(costcoAmount).toHaveTextContent(`${MINUS}$80.00`);
  expect(costcoAmount).toHaveClass("nmr-register-amount--expense");

  const publix = within(list).getByText("CORNER GROCER").closest("li");
  expect(within(publix).getByTestId("envelope-transaction-amount")).toHaveTextContent(`${MINUS}$40.00`);

  const refund = within(list).getByText("ACME MARKET REFUND").closest("li");
  const refundAmount = within(refund).getByTestId("envelope-transaction-amount");
  expect(refundAmount).toHaveTextContent("+$5.00");
  expect(refundAmount).toHaveClass("nmr-register-amount--income");

  await user.click(groceries);

  expect(groceries).toHaveAttribute("aria-expanded", "false");
  expect(screen.queryByTestId("envelope-transactions-Groceries")).not.toBeInTheDocument();
  expect(screen.queryByText("ACME MARKET")).not.toBeInTheDocument();
});

test("a second envelope lists only that category for the selected month", async () => {
  const user = userEvent.setup();
  renderEquation();

  await user.click(screen.getByTestId("envelope-Dining"));
  const dining = screen.getByTestId("envelope-transactions-Dining");
  expect(dining).toHaveTextContent("Nov 8");
  expect(dining).toHaveTextContent("CHIPOTLE");
  const amount = within(dining).getByTestId("envelope-transaction-amount");
  expect(amount).toHaveTextContent(`${MINUS}$12.50`);
  expect(amount).toHaveClass("nmr-register-amount--expense");
  expect(dining).not.toHaveTextContent("ACME MARKET");

  expect(screen.getByTestId("envelope-Transfer")).not.toHaveTextContent(/over budget/i);
  expect(screen.getByTestId("spending-row-Transfer")).not.toHaveClass("is-over");
  await user.click(screen.getByTestId("envelope-Transfer"));
  const transfer = screen.getByTestId("envelope-transactions-Transfer");
  expect(transfer).toHaveTextContent("Transfer to Ally Savings");
  expect(within(transfer).getByTestId("envelope-transaction-amount")).toHaveTextContent(`${MINUS}$200.00`);
  expect(screen.getByTestId("envelope-transactions-Dining")).toBeInTheDocument();
});

test("changing the selected month swaps the expanded category transactions", async () => {
  const user = userEvent.setup();
  const { rerender } = renderEquation({ month: "2026-11" });
  await user.click(screen.getByTestId("envelope-Groceries"));
  expect(screen.getByTestId("envelope-transactions-Groceries")).toHaveTextContent("ACME MARKET");
  expect(screen.getByTestId("envelope-transactions-Groceries")).not.toHaveTextContent("OLD MARKET");

  rerender(
    <MonthEquation
      budget={{ ready_to_assign: "100.00" }}
      month="2026-10"
      accountId={1}
      envelopes={envelopes}
      canWrite={false}
      showFloor={false}
      showAssignToSavings={false}
      onAssignToSavings={() => {}}
      onReviewEnvelope={() => {}}
    />,
  );

  const list = screen.getByTestId("envelope-transactions-Groceries");
  expect(list).toHaveTextContent("Oct 30");
  expect(list).toHaveTextContent("OLD MARKET");
  expect(list).not.toHaveTextContent("ACME MARKET");
  expect(list).not.toHaveTextContent("CORNER GROCER");
});

test("an envelope with no transactions this month says so", async () => {
  const user = userEvent.setup();
  renderEquation();
  await user.click(screen.getByTestId("envelope-Personal"));
  expect(screen.getByTestId("envelope-transactions-Personal")).toHaveTextContent(/no transactions this month/i);

  await user.click(screen.getByTestId("envelope-Buffer"));
  const amount = within(screen.getByTestId("envelope-transactions-Buffer")).getByTestId(
    "envelope-transaction-amount",
  );
  expect(amount).toHaveTextContent("$0.00");
  expect(amount).not.toHaveTextContent("+");
  expect(amount).not.toHaveTextContent(MINUS);
  expect(amount).toHaveClass("nmr-register-amount--zero");
});

test("review stays a separate control from expanding the envelope", async () => {
  const user = userEvent.setup();
  const onReviewEnvelope = vi.fn();
  renderEquation({ onReviewEnvelope });

  await user.click(screen.getByRole("button", { name: "Review Groceries" }));
  expect(onReviewEnvelope).toHaveBeenCalledTimes(1);
  expect(onReviewEnvelope).toHaveBeenCalledWith("Groceries");
  expect(screen.queryByTestId("envelope-transactions-Groceries")).not.toBeInTheDocument();
});
