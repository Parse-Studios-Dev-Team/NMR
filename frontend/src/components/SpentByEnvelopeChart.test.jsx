import { render, screen } from "@testing-library/react";
import SpentByEnvelopeChart from "./SpentByEnvelopeChart.jsx";

const sampleBudget = [
  { category: "Groceries", assigned: "400.00", remaining: "40.00", spent: "360.00", spent_cleared: "360.00" },
  { category: "Nicotine", assigned: "100.00", remaining: "60.00", spent: "40.00", spent_cleared: "40.00" },
  { category: "Personal", assigned: "500.00", remaining: "80.00", spent: "420.00", spent_cleared: "420.00" },
  { category: "Dining", assigned: "200.00", remaining: "150.00", spent: "50.00", spent_cleared: "50.00" },
  { category: "ATM", assigned: "400.00", remaining: "200.00", spent: "200.00", spent_cleared: "200.00" },
  { category: "Vehicle", assigned: "300.00", remaining: "250.00", spent: "50.00", spent_cleared: "50.00" },
  { category: "Housing", assigned: "2000.00", remaining: "0.00", spent: "2000.00", spent_cleared: "2000.00" },
  { category: "Healthcare", assigned: "200.00", remaining: "100.00", spent: "100.00", spent_cleared: "100.00" },
  { category: "Utilities", assigned: "600.00", remaining: "200.00", spent: "400.00", spent_cleared: "400.00" },
];

test("option A is left in envelopes remaining not where it went spend", () => {
  render(<SpentByEnvelopeChart envelopes={sampleBudget} />);
  const card = screen.getByTestId("left-in-envelopes");
  expect(card).toHaveTextContent(/left in envelopes/i);
  expect(card).not.toHaveTextContent(/where it went/i);
  expect(screen.getByTestId("left-in-envelopes-total")).toHaveTextContent("$1,080.00");
  expect(screen.getByTestId("left-in-envelopes-total")).toHaveTextContent("left");
  expect(screen.getByTestId("left-in-envelopes-total")).toHaveClass("nmr-hero-money");
  expect(screen.getByTestId("left-in-envelopes-caption")).toHaveTextContent(/tightest first/i);
  expect(screen.getByTestId("left-in-envelopes-caption")).toHaveTextContent(/cleared month/i);
  expect(screen.queryByRole("button", { name: /spent|left/i })).not.toBeInTheDocument();
  expect(screen.queryByRole("switch")).not.toBeInTheDocument();
  expect(screen.queryByText(/^spent$/i)).not.toBeInTheDocument();
  expect(screen.queryByText(/^low$/i)).not.toBeInTheDocument();
});

test("groceries is thin rem/assigned near the top not a 100% share-of-spend bar", () => {
  render(<SpentByEnvelopeChart envelopes={sampleBudget} />);
  const discretionary = screen.getByTestId("left-column-discretionary");
  const fixed = screen.getByTestId("left-column-fixed");
  expect(discretionary).toHaveTextContent(/discretionary/i);
  expect(fixed).toHaveTextContent(/fixed \/ scheduled/i);
  const discNames = discretionary.textContent;
  expect(discNames.indexOf("Groceries")).toBeLessThan(discNames.indexOf("Vehicle"));
  expect(screen.getByTestId("left-bar-Groceries")).toHaveTextContent("$40.00");
  expect(screen.getByTestId("left-bar-Groceries")).not.toHaveTextContent("360.00");
  expect(screen.getByTestId("left-bar-Groceries")).not.toHaveTextContent("400.00");
  expect(screen.getByTestId("left-fill-Groceries")).toHaveStyle({
    width: `${(40 / 400) * 100}%`,
    backgroundColor: "#0AA8A8",
  });
  expect(screen.getByTestId("left-fill-Vehicle")).toHaveStyle({
    width: `${(250 / 300) * 100}%`,
  });
  expect(screen.getByTestId("left-fill-Housing")).toHaveStyle({
    width: "0%",
    backgroundColor: "#6B7385",
  });
  expect(screen.getByTestId("left-bar-Housing")).toHaveTextContent(/fully assigned/i);
  expect(screen.getByTestId("left-bar-Housing")).toHaveTextContent("$0.00");
  expect(fixed.textContent.indexOf("Housing")).toBeLessThan(fixed.textContent.indexOf("Healthcare"));
  expect(screen.getByRole("img", { name: /left in envelopes/i })).toBeInTheDocument();
  const groceriesIcon = screen.getByTestId("category-icon-Groceries");
  expect(groceriesIcon).toHaveAttribute("width", "16");
  expect(groceriesIcon).toHaveAttribute("data-weight", "regular");
});

test("empty month is a quiet empty state without fake bars or a spent toggle", () => {
  render(<SpentByEnvelopeChart envelopes={[{ category: "Buffer", assigned: "0.00", remaining: "0.00" }]} />);
  expect(screen.getByTestId("left-in-envelopes-empty")).toHaveTextContent(/no envelopes this month/i);
  expect(screen.queryByRole("img", { name: /left in envelopes/i })).not.toBeInTheDocument();
  expect(screen.queryByTestId("left-in-envelopes-total")).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /spent/i })).not.toBeInTheDocument();
  expect(screen.getByTestId("empty-icon-tray")).toHaveAttribute("width", "48");
});

test("fully assigned planned envelope lists first with an empty track", () => {
  render(
    <SpentByEnvelopeChart
      envelopes={[
        {
          category: "Rent",
          assigned: "2100.00",
          remaining: "0.00",
          spent: "2100.00",
          spent_cleared: "0.00",
          spent_planned: "2100.00",
        },
        { category: "Dining", assigned: "80.00", remaining: "50.00" },
      ]}
    />,
  );
  expect(screen.getByTestId("left-in-envelopes-total")).toHaveTextContent("$50.00");
  expect(screen.getByTestId("left-in-envelopes-total")).toHaveTextContent("left");
  expect(screen.getByTestId("left-bar-Rent")).toHaveTextContent(/fully assigned/i);
  expect(screen.getByTestId("left-fill-Rent")).toHaveStyle({ width: "0%" });
  expect(screen.getByTestId("left-bar-Dining")).toHaveTextContent("$50.00");
  expect(screen.queryByTestId("left-in-envelopes-empty")).not.toBeInTheDocument();
});
