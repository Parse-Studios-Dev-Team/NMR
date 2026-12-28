import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import IssuesStrip from "./IssuesStrip.jsx";
import { COVER_EMPTY_HINT, COVER_THIN_HINT } from "../coverHonesty.js";
import { NMR } from "../theme.js";

const groceries = {
  id: "overspend:Groceries",
  kind: "overspend",
  category: "Groceries",
  overage: 600,
  overageLabel: "Over by $600",
  why: "Budget $800 → spent $1,400",
  accent: "coral",
  fill: 175,
};

const dining = {
  id: "overspend:Dining out",
  kind: "overspend",
  category: "Dining out",
  overage: 210,
  overageLabel: "Over by $210",
  why: "Budget $400 → spent $610",
  accent: "coral",
  fill: 152.5,
};

test("overspend card renders title, overage, why, and bar", () => {
  render(<IssuesStrip issues={[groceries, dining]} />);
  const strip = screen.getByTestId("this-month");
  expect(strip).toHaveTextContent("This month");
  expect(strip).toHaveTextContent("swipe →");
  const card = screen.getByTestId("issue-card-Groceries");
  expect(card).toHaveTextContent("Groceries");
  expect(card).toHaveTextContent("Over by $600");
  expect(card).toHaveTextContent("Budget $800 → spent $1,400");
  expect(card).not.toHaveTextContent("+$600");
  expect(screen.getByTestId("issue-overage-Groceries")).toHaveStyle({ color: "var(--nmr-expense-text)" });
  expect(screen.getByTestId("issue-bar-track-Groceries")).toHaveStyle({
    backgroundColor: "var(--nmr-raised)",
  });
  expect(screen.getByTestId("issue-bar-fill-Groceries")).toHaveStyle({
    backgroundColor: NMR.coral,
    width: "175%",
  });
  expect(screen.getByTestId("issue-card-Dining out")).toHaveTextContent("Over by $210");
});

test("overspent fill overflows the paper track instead of clamping to a hairline", () => {
  render(<IssuesStrip issues={[groceries]} />);
  const track = screen.getByTestId("issue-bar-track-Groceries");
  const fill = screen.getByTestId("issue-bar-fill-Groceries");
  expect(track).toHaveStyle({ backgroundColor: "var(--nmr-raised)", overflow: "visible" });
  expect(fill).toHaveStyle({ width: "175%" });
  expect(Number.parseFloat(getComputedStyle(fill).width)).toBeGreaterThan(100);
});

test("strip is hidden when the month has no issues", () => {
  const { container } = render(<IssuesStrip issues={[]} />);
  expect(container).toBeEmptyDOMElement();
  expect(screen.queryByText(/this month/i)).not.toBeInTheDocument();
});

test("cover at zero rta is disabled with paper overspend-path copy", () => {
  render(
    <IssuesStrip
      issues={[groceries]}
      readyToAssign="0.00"
      canWrite
      onCover={() => {}}
    />,
  );
  const cover = screen.getByRole("button", { name: /cover \$600.00/i });
  expect(cover).toBeDisabled();
  expect(screen.getByTestId("issue-cover-hint-Groceries")).toHaveTextContent(COVER_EMPTY_HINT);
  expect(screen.getByTestId("issue-cover-hint-Groceries")).toHaveStyle({ color: "var(--nmr-muted)" });
  expect(cover).not.toHaveStyle({ color: "var(--nmr-link)" });
  expect(screen.getByTestId("issue-cover-hint-Groceries")).not.toHaveStyle({ color: "var(--nmr-link)" });
});

test("cover at thin rta stays enabled and documents the overspend path", async () => {
  const user = userEvent.setup();
  const onCover = vi.fn();
  render(
    <IssuesStrip
      issues={[dining]}
      readyToAssign="40.00"
      canWrite
      onCover={onCover}
    />,
  );
  expect(screen.getByTestId("issue-cover-hint-Dining out")).toHaveTextContent(COVER_THIN_HINT);
  await user.click(screen.getByRole("button", { name: /cover \$210.00/i }));
  expect(onCover).toHaveBeenCalledWith(dining);
});

test("funded cover stays a plain enabled cta", async () => {
  const user = userEvent.setup();
  const onCover = vi.fn();
  render(
    <IssuesStrip
      issues={[groceries]}
      readyToAssign="1000.00"
      canWrite
      onCover={onCover}
    />,
  );
  expect(screen.queryByTestId("issue-cover-hint-Groceries")).not.toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: /cover \$600.00/i }));
  expect(onCover).toHaveBeenCalledWith(groceries);
});

test("cover is hidden without write access", () => {
  render(<IssuesStrip issues={[groceries]} readyToAssign="0.00" />);
  expect(screen.queryByRole("button", { name: /cover/i })).not.toBeInTheDocument();
  expect(screen.queryByTestId("issue-cover-hint-Groceries")).not.toBeInTheDocument();
});

test("strip heading is the selected month when it is not the open month", () => {
  render(<IssuesStrip issues={[groceries]} heading="October" />);
  const strip = screen.getByTestId("this-month");
  expect(strip).toHaveTextContent("October");
  expect(strip).not.toHaveTextContent("This month");
  expect(strip).toHaveTextContent("Groceries");
});
