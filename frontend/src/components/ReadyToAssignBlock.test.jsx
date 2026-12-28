import { render, screen } from "@testing-library/react";
import ReadyToAssignBlock from "./ReadyToAssignBlock.jsx";
import { NMR } from "../theme.js";

test("balanced rta is all assigned not a leftover figure", () => {
  render(
    <ReadyToAssignBlock
      readyToAssign="0.00"
      unassignedHint="Unassigned budget dollars · not yet in an envelope"
    />,
  );

  expect(screen.getByTestId("rta")).toHaveTextContent("All assigned");
  expect(screen.getByTestId("rta-hint")).toHaveTextContent("Nothing left to place this month.");
  expect(screen.getByTestId("rta-balanced-chip")).toHaveTextContent("Balanced · $0 to assign");
  expect(screen.queryByText(/unassigned/i)).not.toBeInTheDocument();
  expect(screen.queryByText(/over-assigned/i)).not.toBeInTheDocument();
});

test("positive rta still uses unassigned leftover copy", () => {
  render(
    <ReadyToAssignBlock
      readyToAssign="75.00"
      unassignedHint="Unassigned budget dollars · not yet in an envelope"
    />,
  );

  expect(screen.getByTestId("rta")).toHaveTextContent("$75.00");
  expect(screen.getByTestId("rta-hint")).toHaveTextContent(
    "Unassigned budget dollars · not yet in an envelope",
  );
  expect(screen.queryByText("All assigned")).not.toBeInTheDocument();
  expect(screen.queryByText(/over-assigned/i)).not.toBeInTheDocument();
});

test("negative rta uses overassigned copy not unassigned", () => {
  render(
    <ReadyToAssignBlock
      readyToAssign="-90.00"
      unassignedHint="Unassigned budget dollars · not yet in an envelope"
    />,
  );

  expect(screen.getByTestId("rta")).toHaveTextContent("-$90.00");
  expect(screen.getByTestId("rta")).toHaveStyle({ color: "var(--nmr-expense-text)" });
  expect(screen.getByTestId("rta-hint")).toHaveTextContent("Over-assigned · covering overspend");
  expect(screen.queryByText(/unassigned/i)).not.toBeInTheDocument();
  expect(screen.queryByText(/not yet/i)).not.toBeInTheDocument();
  expect(screen.queryByText("All assigned")).not.toBeInTheDocument();
  expect(screen.queryByTestId("rta-balanced-chip")).not.toBeInTheDocument();
});

test("negative rta prefers a page-specific overassigned hint", () => {
  render(
    <ReadyToAssignBlock
      readyToAssign="-200.00"
      unassignedHint="Budget dollars not yet put into envelopes this month"
      overassignedHint="Over-assigned this month · covering overspend"
    />,
  );

  expect(screen.getByTestId("rta-hint")).toHaveTextContent(
    "Over-assigned this month · covering overspend",
  );
  expect(screen.queryByText(/not yet put into envelopes/i)).not.toBeInTheDocument();
});
