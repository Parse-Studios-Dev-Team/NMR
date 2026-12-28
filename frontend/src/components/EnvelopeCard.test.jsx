import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import EnvelopeCard, {
  activityByStatus,
  activityTotal,
  assignmentAction,
  moveOverReadyToAssign,
} from "./EnvelopeCard.jsx";
import { NMR } from "../theme.js";

const groceries = {
  category: "Groceries",
  assigned: "800.00",
  spent: "200.00",
  remaining: "600.00",
  spent_cleared: "200.00",
  spent_planned: "0.00",
  activity: [{ payee: "Costco", occurred_on: "2026-09-03", amount: "200.00", status: "cleared" }],
};

const diningOver = {
  category: "Dining",
  assigned: "200.00",
  spent: "250.00",
  remaining: "-50.00",
  spent_cleared: "200.00",
  spent_planned: "50.00",
  activity: [
    { payee: "Chipotle", occurred_on: "2026-09-01", amount: "200.00", status: "cleared" },
    { payee: "Azal Coffee", occurred_on: "2026-09-04", amount: "50.00", status: "planned" },
  ],
};

test("assignmentAction names the money move instead of assign category", () => {
  expect(
    assignmentAction({ assigned: "200.00", spent: "0.00", draft: "250.00" }),
  ).toEqual({ kind: "move", assigned: "250.00", label: "Move $50.00 here" });
  expect(
    assignmentAction({ assigned: "2100.00", spent: "0.00", draft: "2000.00" }),
  ).toEqual({ kind: "return", assigned: "2000.00", label: "Return $100.00" });
  expect(
    assignmentAction({ assigned: "0.00", spent: "84.45", draft: "0.00" }),
  ).toEqual({ kind: "cover", assigned: "84.45", label: "Cover $84.45" });
  expect(assignmentAction({ assigned: "200.00", spent: "0.00", draft: "200.00" })).toBeNull();
});

test("moveOverReadyToAssign flags a move larger than ready to assign", () => {
  expect(
    moveOverReadyToAssign({ assigned: "100.00", draft: "400.00", readyToAssign: "64.90" }),
  ).toEqual({
    move: "300.00",
    readyToAssign: "64.90",
    nextReadyToAssign: "-235.10",
  });
  expect(
    moveOverReadyToAssign({ assigned: "100.00", draft: "164.90", readyToAssign: "64.90" }),
  ).toBeNull();
  expect(
    moveOverReadyToAssign({ assigned: "100.00", draft: "150.00", readyToAssign: "64.90" }),
  ).toBeNull();
  expect(
    moveOverReadyToAssign({ assigned: "100.00", draft: "150.00", readyToAssign: "200.00" }),
  ).toBeNull();
  expect(
    moveOverReadyToAssign({ assigned: "400.00", draft: "100.00", readyToAssign: "0.00" }),
  ).toBeNull();
  expect(
    moveOverReadyToAssign({ assigned: "100.00", draft: "150.00", readyToAssign: "0.00" }),
  ).toEqual({
    move: "50.00",
    readyToAssign: "0.00",
    nextReadyToAssign: "-50.00",
  });
});

function expectStatusChrome(category, label, color) {
  expect(screen.getByText(label)).toBeInTheDocument();
  expect(screen.queryByText(label === "Allocated" ? "Low" : "Allocated")).not.toBeInTheDocument();
  expect(screen.getByTestId(`envelope-card-${category}`)).toHaveStyle({ borderLeftColor: color });
  expect(screen.getByTestId(`envelope-progress-${category}`).firstChild).toHaveStyle({
    backgroundColor: color,
  });
}

const allocatedPayback = {
  category: "Cash App Payback",
  originally_budgeted: "156.98",
  added_mid_month: "0.00",
  assigned: "156.98",
  spent: "156.98",
  remaining: "0.00",
  spent_cleared: "156.98",
  spent_planned: "0.00",
  activity: [],
};

function expectHeaderStacksPillClearOfStats(category, status) {
  const header = screen.getByTestId("envelope-header");
  const identity = within(header).getByTestId("envelope-header-identity");
  const lead = within(identity).getByTestId("envelope-header-lead");
  const stats = within(header).getByTestId("envelope-header-stats");
  const name = screen.getByTestId(`envelope-${category}`);
  const assigned = within(stats).getByTestId(`envelope-assigned-${category}`);
  const remaining = within(stats).getByTestId(`envelope-remaining-stat-${category}`);

  expect(header.compareDocumentPosition(screen.getByTestId(`envelope-progress-${category}`))).toBe(
    Node.DOCUMENT_POSITION_FOLLOWING,
  );
  expect(identity.compareDocumentPosition(stats)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
  expect(lead).toContainElement(screen.getByTestId(`category-icon-${category}`));
  expect(lead).toContainElement(name);
  expect(lead).toContainElement(screen.getByText(status));
  expect(identity).toContainElement(within(header).getByTestId("envelope-header-caret"));
  expect(lead).not.toContainElement(assigned);
  expect(lead).not.toContainElement(remaining);
  expect(within(assigned).getByText(/^assigned$/i).compareDocumentPosition(within(assigned).getByText(/\$/))).toBe(
    Node.DOCUMENT_POSITION_FOLLOWING,
  );
  expect(within(remaining).getByText(/^remaining$/i).compareDocumentPosition(within(remaining).getByText(/\$/))).toBe(
    Node.DOCUMENT_POSITION_FOLLOWING,
  );
  expect(lead).toHaveStyle({ display: "flex", flexWrap: "wrap", columnGap: "8px" });
  expect(name).toHaveStyle({ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" });
  expect(identity).toHaveStyle({ display: "grid" });
  expect(stats).toHaveStyle({ display: "grid", columnGap: "16px" });
  expect(within(stats).getByTestId("envelope-header-divider")).toBeInTheDocument();
}

test("allocated header keeps the pill with the name and stats on the next row", () => {
  render(
    <EnvelopeCard
      envelope={allocatedPayback}
      draft="156.98"
      onDraftChange={() => {}}
      onAssign={() => {}}
    />,
  );
  expectHeaderStacksPillClearOfStats("Cash App Payback", "Allocated");
  expect(screen.getByTestId("envelope-assigned-Cash App Payback")).toHaveTextContent("$156.98");
  expect(within(screen.getByTestId("envelope-remaining-stat-Cash App Payback")).getByTestId("envelope-remaining-Cash App Payback")).toHaveTextContent("$0.00");
});

test("assigned header uses the same rows when money is still remaining", () => {
  render(
    <EnvelopeCard envelope={groceries} draft="800.00" onDraftChange={() => {}} onAssign={() => {}} />,
  );
  expectHeaderStacksPillClearOfStats("Groceries", "On track");
  expect(screen.getByTestId("envelope-assigned-Groceries")).toHaveTextContent("$800.00");
  expect(within(screen.getByTestId("envelope-remaining-stat-Groceries")).getByTestId("envelope-remaining-Groceries")).toHaveTextContent("$600.00");
});

test("collapsed envelope is a list row with assigned and remaining", () => {
  render(
    <EnvelopeCard envelope={groceries} draft="800.00" onDraftChange={() => {}} onAssign={() => {}} />,
  );
  expect(screen.getByTestId("envelope-Groceries")).toHaveTextContent("Groceries");
  const categoryIcon = screen.getByTestId("category-icon-Groceries");
  expect(categoryIcon).toHaveAttribute("width", "20");
  expect(categoryIcon).toHaveAttribute("data-weight", "regular");
  expect(categoryIcon.closest(".nmr-icon")).toBeTruthy();
  expect(screen.getByTestId("envelope-remaining-Groceries")).toHaveTextContent("600.00");
  expect(screen.getByText("On track")).toBeInTheDocument();
  expect(screen.getByTestId("envelope-progress-Groceries")).toHaveAttribute("aria-valuenow", "25");
  expect(screen.queryByText(/spent \(cleared\)/i)).not.toBeInTheDocument();
  expect(screen.queryByText("Costco")).not.toBeInTheDocument();
  expect(screen.queryByLabelText(/groceries assigned/i)).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /cover/i })).not.toBeInTheDocument();
  expect(screen.queryByText("Assign Groceries")).not.toBeInTheDocument();
});

test("on track envelope uses teal pill bar and left rule", () => {
  render(
    <EnvelopeCard envelope={groceries} draft="800.00" onDraftChange={() => {}} onAssign={() => {}} />,
  );
  expectStatusChrome("Groceries", "On track", NMR.teal);
});

test("low envelope uses yellow attention pill bar and left rule", () => {
  render(
    <EnvelopeCard
      envelope={{
        category: "Dining",
        originally_budgeted: "100.00",
        added_mid_month: "0.00",
        assigned: "100.00",
        spent: "90.00",
        remaining: "10.00",
        spent_cleared: "90.00",
        spent_planned: "0.00",
        activity: [],
      }}
      draft="100.00"
      onDraftChange={() => {}}
      onAssign={() => {}}
    />,
  );
  expectStatusChrome("Dining", "Low", NMR.yellow);
});

test("allocated planned fill uses yellow attention not low", () => {
  render(
    <EnvelopeCard
      envelope={{
        category: "Cash App Payback",
        originally_budgeted: "368.32",
        added_mid_month: "0.00",
        assigned: "368.32",
        spent: "368.32",
        remaining: "0.00",
        spent_cleared: "0.00",
        spent_planned: "368.32",
        activity: [
          { payee: "Cash App", occurred_on: "2026-09-02", amount: "68.32", status: "planned" },
          { payee: "Cash App", occurred_on: "2026-09-10", amount: "300.00", status: "planned" },
        ],
      }}
      draft="368.32"
      onDraftChange={() => {}}
      onAssign={() => {}}
    />,
  );
  expectStatusChrome("Cash App Payback", "Allocated", NMR.yellow);
});

test("overspent envelope uses coral pill bar and left rule", () => {
  render(
    <EnvelopeCard envelope={diningOver} draft="200.00" onDraftChange={() => {}} onAssign={() => {}} />,
  );
  expect(screen.getByText("Overspent")).toBeInTheDocument();
  expect(screen.getByTestId("envelope-card-Dining")).toHaveStyle({ borderLeftColor: NMR.coral });
  expect(screen.getByTestId("envelope-remaining-Dining")).toHaveTextContent("$0.00");
  expect(screen.getByTestId("envelope-progress-Dining")).toHaveAttribute("aria-valuenow", "100");
});

test("overspent envelope keeps the shortfall next to a zero remaining", () => {
  render(
    <EnvelopeCard
      envelope={diningOver}
      draft="200.00"
      spendableRemaining="0.00"
      shortfall="1.00"
      onDraftChange={() => {}}
      onAssign={() => {}}
    />,
  );
  expect(screen.getByTestId("envelope-remaining-Dining")).toHaveTextContent("$0.00");
  expect(screen.getByTestId("envelope-shortfall-Dining")).toHaveTextContent("Short $1.00");
  expect(screen.getByText("Overspent")).toBeInTheDocument();
});

test("cover at zero rta is disabled and explains the overspend path", async () => {
  const user = userEvent.setup();
  const onAssign = vi.fn();
  render(
    <EnvelopeCard
      envelope={diningOver}
      draft="200.00"
      readyToAssign="0.00"
      onDraftChange={() => {}}
      onAssign={onAssign}
    />,
  );
  await user.click(screen.getByRole("button", { name: /dining/i }));
  const cover = screen.getByRole("button", { name: /cover \$50.00/i });
  expect(cover).toBeDisabled();
  expect(screen.getByTestId("envelope-cover-hint-Dining")).toHaveTextContent(
    /does not spend/i,
  );
  expect(screen.getByTestId("envelope-cover-hint-Dining")).toHaveTextContent(/overspend/i);
  expect(screen.getByTestId("envelope-cover-hint-Dining")).toHaveStyle({ color: "var(--nmr-muted)" });
  expect(cover).not.toHaveStyle({ color: "var(--nmr-link)" });
  expect(onAssign).not.toHaveBeenCalled();
});

test("cover at thin rta stays enabled and names the ready to assign it will use", async () => {
  const user = userEvent.setup();
  const onAssign = vi.fn();
  render(
    <EnvelopeCard
      envelope={diningOver}
      draft="200.00"
      readyToAssign="20.00"
      onDraftChange={() => {}}
      onAssign={onAssign}
    />,
  );
  await user.click(screen.getByRole("button", { name: /dining/i }));
  expect(screen.getByTestId("envelope-cover-hint-Dining")).toHaveTextContent(
    /uses \$50\.00 of ready to assign/i,
  );
  expect(screen.getByTestId("envelope-cover-hint-Dining")).not.toHaveTextContent(
    /does not spend Ready to assign/i,
  );
  await user.click(screen.getByRole("button", { name: /cover \$50.00/i }));
  expect(onAssign).toHaveBeenCalledWith("250.00");
});

test("expanding an overspent envelope shows cleared, pending, and cover", async () => {
  const user = userEvent.setup();
  const onAssign = vi.fn();
  render(
    <EnvelopeCard envelope={diningOver} draft="200.00" onDraftChange={() => {}} onAssign={onAssign} />,
  );
  expect(screen.getByText("Overspent")).toBeInTheDocument();
  expect(screen.getByTestId("envelope-remaining-Dining")).toHaveTextContent("$0.00");
  expect(screen.getByTestId("envelope-remaining-Dining")).not.toHaveTextContent("-50.00");
  await user.click(screen.getByRole("button", { name: /dining/i }));
  expect(screen.getByText(/spent \(cleared\)/i)).toBeInTheDocument();
  expect(screen.getByTestId("envelope-spent-cleared-Dining")).toHaveTextContent("200.00");
  expect(screen.getByText(/pending \(planned\)/i)).toBeInTheDocument();
  expect(screen.getByTestId("envelope-spent-planned-Dining")).toHaveTextContent("50.00");
  const cleared = screen.getByTestId("envelope-cleared-Dining");
  expect(cleared).toHaveTextContent("Chipotle");
  expect(cleared).toHaveTextContent("Sep 1");
  expect(cleared).not.toHaveTextContent("Azal Coffee");
  const pending = screen.getByTestId("envelope-pending-Dining");
  expect(pending).toHaveTextContent("Azal Coffee");
  expect(pending).toHaveTextContent("Sep 4");
  expect(pending).toHaveTextContent(/pending/i);
  expect(cleared.compareDocumentPosition(pending) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(screen.getByLabelText(/dining assigned/i)).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: /cover \$50.00/i }));
  expect(onAssign).toHaveBeenCalledWith("250.00");
});

test("non-numeric assigned amount shows the ledger decimal error", async () => {
  const user = userEvent.setup();
  const onDraftChange = vi.fn();
  render(
    <EnvelopeCard
      envelope={diningOver}
      draft="nope"
      readyToAssign="263.33"
      onDraftChange={onDraftChange}
      onAssign={() => {}}
    />,
  );
  await user.click(screen.getByRole("button", { name: /dining/i }));
  expect(screen.getByRole("alert")).toHaveTextContent("Enter an amount like 12.34.");
  expect(screen.queryByRole("button", { name: /move|cover|return/i })).not.toBeInTheDocument();
});

test("cover button states the ready to assign change for a mixed hole", async () => {
  const user = userEvent.setup();
  render(
    <EnvelopeCard
      envelope={{
        category: "Dining",
        assigned: "54.90",
        spent: "113.33",
        remaining: "-58.43",
        spent_cleared: "91.11",
        spent_planned: "22.22",
        activity: [],
      }}
      draft="54.90"
      readyToAssign="263.33"
      onDraftChange={() => {}}
      onAssign={() => {}}
    />,
  );
  await user.click(screen.getByRole("button", { name: /dining/i }));
  const cover = screen.getByRole("button", { name: /cover \$58\.43/i });
  expect(cover).toHaveTextContent("Cover $58.43 (uses $22.22 of Ready to assign)");
  expect(cover).toHaveAttribute("title", expect.stringMatching(/\$36\.21 is already out/i));
});

test("cover button says ready to assign is unchanged when the hole is already out", async () => {
  const user = userEvent.setup();
  render(
    <EnvelopeCard
      envelope={{
        category: "Groceries",
        assigned: "350.00",
        spent: "424.46",
        remaining: "-74.46",
        spent_cleared: "424.46",
        spent_planned: "0.00",
        activity: [],
      }}
      draft="350.00"
      readyToAssign="299.54"
      onDraftChange={() => {}}
      onAssign={() => {}}
    />,
  );
  await user.click(screen.getByRole("button", { name: /groceries/i }));
  expect(screen.getByRole("button", { name: /cover \$74\.46/i })).toHaveTextContent(
    "Cover $74.46 (Ready to assign unchanged)",
  );
  expect(screen.getByTestId("envelope-cover-hint-Groceries")).toHaveTextContent(/does not change/i);
});

test("negative ready to assign disables cover and says over-assigned", async () => {
  const user = userEvent.setup();
  render(
    <EnvelopeCard
      envelope={diningOver}
      draft="200.00"
      readyToAssign="-19.49"
      onDraftChange={() => {}}
      onAssign={() => {}}
    />,
  );
  await user.click(screen.getByRole("button", { name: /dining/i }));
  expect(screen.getByRole("button", { name: /cover \$50\.00/i })).toBeDisabled();
  expect(screen.getByTestId("envelope-cover-hint-Dining")).toHaveTextContent(/over-assigned/i);
  expect(screen.getByTestId("envelope-cover-hint-Dining")).not.toHaveTextContent(/is empty/i);
});

test("cover stays in a sticky paper cluster after expand", async () => {
  const user = userEvent.setup();
  render(
    <EnvelopeCard envelope={diningOver} draft="200.00" onDraftChange={() => {}} onAssign={() => {}} />,
  );
  await user.click(screen.getByRole("button", { name: /dining/i }));
  const cluster = screen.getByTestId("envelope-cta-Dining");
  const cover = screen.getByRole("button", { name: /cover \$50.00/i });
  expect(cluster).toHaveClass("nmr-sticky-cta");
  expect(cluster).toContainElement(cover);
  expect(cluster).toContainElement(screen.getByLabelText(/dining assigned/i));
});

test("expanding an overspent envelope scrolls cover into view", async () => {
  const user = userEvent.setup();
  const seen = [];
  const original = Element.prototype.scrollIntoView;
  Element.prototype.scrollIntoView = function scrollIntoViewMock(options) {
    seen.push({ node: this, options });
  };
  try {
    render(
      <EnvelopeCard envelope={diningOver} draft="200.00" onDraftChange={() => {}} onAssign={() => {}} />,
    );
    await user.click(screen.getByRole("button", { name: /dining/i }));
    const cluster = screen.getByTestId("envelope-cta-Dining");
    expect(seen.some((call) => call.node === cluster)).toBe(true);
    expect(seen.find((call) => call.node === cluster)?.options).toMatchObject({
      block: "nearest",
      inline: "nearest",
    });
  } finally {
    Element.prototype.scrollIntoView = original;
  }
});

test("envelope card move here commits the dirty draft after expand", async () => {
  const user = userEvent.setup();
  const onAssign = vi.fn();
  render(
    <EnvelopeCard
      envelope={{
        category: "Housing",
        assigned: "2100.00",
        spent: "0.00",
        remaining: "2100.00",
        spent_cleared: "0.00",
        spent_planned: "0.00",
        activity: [],
      }}
      draft="2000.00"
      onDraftChange={() => {}}
      onAssign={onAssign}
    />,
  );
  await user.click(screen.getByRole("button", { name: /housing/i }));
  await user.click(screen.getByRole("button", { name: /return \$100.00/i }));
  expect(onAssign).toHaveBeenCalledWith("2000.00");
});

test("future scheduled bill at zero remaining is not a cover hole", () => {
  expect(
    assignmentAction({
      assigned: "0.00",
      spent: "1650.00",
      draft: "0.00",
      remaining: "0.00",
    }),
  ).toBeNull();
});

test("assignmentAction does not cover when housing rolled-in fills the hold", () => {
  expect(
    assignmentAction({
      assigned: "900.00",
      spent: "2500.00",
      draft: "900.00",
      rolledIn: "1600.00",
    }),
  ).toBeNull();
  expect(
    assignmentAction({
      assigned: "900.00",
      spent: "2500.00",
      draft: "900.00",
    }),
  ).toEqual({ kind: "cover", assigned: "2500.00", label: "Cover $1600.00" });
});

test("open housing envelope shows rolled-in extra as its own number", async () => {
  const user = userEvent.setup();
  render(
    <EnvelopeCard
      month="2026-10"
      envelope={{
        category: "Housing",
        originally_budgeted: "900.00",
        added_mid_month: "0.00",
        assigned: "900.00",
        rolled_in: "1600.00",
        available: "2500.00",
        spent: "0.00",
        remaining: "2500.00",
        spent_cleared: "0.00",
        spent_planned: "0.00",
        activity: [],
      }}
      draft="900.00"
      onDraftChange={() => {}}
      onAssign={() => {}}
    />,
  );
  await user.click(screen.getByRole("button", { name: /housing/i }));
  const chip = screen.getByTestId("envelope-extra-chip-Housing");
  expect(chip).toHaveTextContent("Extra · from Sep");
  expect(chip).toHaveStyle({
    border: "1px solid #FCEA07",
    backgroundColor: "rgba(252, 234, 7, 0.16)",
  });
  expect(screen.queryByText("Rolled in (extra)")).not.toBeInTheDocument();
  expect(screen.getByTestId("envelope-rolled-in-Housing")).toHaveTextContent("1,600.00");
  expect(screen.getByTestId("envelope-remaining-Housing")).toHaveTextContent("2,500.00");
  const pendingTile = screen.getByTestId("envelope-spent-planned-Housing").parentElement;
  expect(pendingTile).toHaveStyle({ backgroundColor: "var(--nmr-raised)" });
  expect(chip).not.toHaveStyle({ backgroundColor: "rgb(247, 243, 234)" });
});

test("locked envelope shows originally budgeted, added, and spent", async () => {
  const user = userEvent.setup();
  render(
    <EnvelopeCard
      locked
      envelope={{
        category: "Groceries",
        originally_budgeted: "2000.00",
        added_mid_month: "500.00",
        assigned: "1500.00",
        spent: "1500.00",
        remaining: "0.00",
        spent_cleared: "1500.00",
        spent_planned: "0.00",
        activity: [],
      }}
      draft="1500.00"
      onDraftChange={() => {}}
      onAssign={() => {}}
    />,
  );
  await user.click(screen.getByRole("button", { name: /groceries/i }));
  expect(screen.getByTestId("envelope-originally-Groceries")).toHaveTextContent("2,000.00");
  expect(screen.getByTestId("envelope-added-Groceries")).toHaveTextContent("500.00");
  expect(screen.getByTestId("envelope-spent-cleared-Groceries")).toHaveTextContent("1,500.00");
  expect(screen.queryByLabelText(/groceries assigned/i)).not.toBeInTheDocument();
});

const groceriesMerchants = {
  category: "Groceries",
  assigned: "500.00",
  spent: "196.00",
  remaining: "304.00",
  spent_cleared: "106.00",
  spent_planned: "90.00",
  activity: [
    { payee: "ACME MARKET", occurred_on: "2026-09-04", amount: "40.00", status: "cleared" },
    { payee: "ACME MARKET", occurred_on: "2026-09-01", amount: "20.00", status: "cleared" },
    { payee: "CORNER GROCER", occurred_on: "2026-09-02", amount: "30.00", status: "cleared" },
    { payee: "CORNER GROCER", occurred_on: "2026-09-10", amount: "50.00", status: "planned" },
    { payee: "GREEN GROCER", occurred_on: "2026-09-03", amount: "10.00", status: "cleared" },
    { payee: "POS DEBIT 09/05 100", occurred_on: "2026-09-05", amount: "6.00", status: "cleared" },
    { payee: "CORNER GROCER", occurred_on: "2026-09-12", amount: "40.00", status: "planned" },
  ],
};

test("cleared ledger lines skip planned and sum to spent cleared", () => {
  const cleared = activityByStatus(groceriesMerchants.activity, "cleared");
  const pending = activityByStatus(groceriesMerchants.activity, "planned");
  expect(cleared.map((row) => row.payee)).toEqual([
    "ACME MARKET",
    "ACME MARKET",
    "CORNER GROCER",
    "GREEN GROCER",
    "POS DEBIT 09/05 100",
  ]);
  expect(pending.map((row) => row.amount)).toEqual(["50.00", "40.00"]);
  expect(activityTotal(cleared)).toBeCloseTo(106);
  expect(activityTotal(cleared)).toBeCloseTo(Number(groceriesMerchants.spent_cleared));
  expect(activityTotal(pending)).toBeCloseTo(90);
});

test("expanded envelope lists cleared bank-feed lines between cards and pending", async () => {
  const user = userEvent.setup();
  render(
    <EnvelopeCard
      envelope={groceriesMerchants}
      draft="500.00"
      onDraftChange={() => {}}
      onAssign={() => {}}
    />,
  );
  expect(screen.queryByText(/cleared this month/i)).not.toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: /groceries/i }));

  expect(screen.getByTestId("envelope-spent-cleared-Groceries")).toHaveTextContent("106.00");
  expect(screen.queryByText(/where purchases occurred/i)).not.toBeInTheDocument();
  expect(screen.queryByTestId("envelope-merchants-Groceries")).not.toBeInTheDocument();
  expect(screen.queryByTestId("merchant-bar-Costco")).not.toBeInTheDocument();
  expect(screen.queryByRole("img", { name: /where purchases occurred/i })).not.toBeInTheDocument();

  const cleared = screen.getByTestId("envelope-cleared-Groceries");
  expect(cleared).toHaveTextContent(/cleared this month/i);
  expect(cleared).toHaveTextContent("ACME MARKET");
  expect(cleared).toHaveTextContent("Sep 1");
  expect(cleared).toHaveTextContent("40.00");
  expect(cleared).toHaveTextContent("20.00");
  expect(cleared).toHaveTextContent("CORNER GROCER");
  expect(cleared).toHaveTextContent("Sep 2");
  expect(cleared).toHaveTextContent("30.00");
  expect(cleared).toHaveTextContent("GREEN GROCER");
  expect(cleared).toHaveTextContent("POS DEBIT 09/05 100");
  expect(cleared).not.toHaveTextContent("50.00");
  expect(cleared).not.toHaveTextContent("Whole Foods");
  expect(screen.queryByTestId("merchant-fill-Costco")).not.toBeInTheDocument();

  const caption = screen.getByTestId("envelope-cleared-caption-Groceries");
  expect(caption).toHaveTextContent(/bank feed lines · cleared only · sum/i);
  expect(caption).toHaveTextContent("106.00");

  const pending = screen.getByTestId("envelope-pending-Groceries");
  expect(pending).toHaveTextContent("CORNER GROCER");
  expect(pending).toHaveTextContent("Sep 10");
  expect(pending).toHaveTextContent(/pending/i);
  expect(pending).toHaveTextContent("50.00");
  expect(pending).toHaveTextContent("40.00");
  expect(cleared.compareDocumentPosition(pending) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  const spentCard = screen.getByTestId("envelope-spent-cleared-Groceries");
  expect(spentCard.compareDocumentPosition(cleared) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
});

test("planned-only envelope hides the cleared list", async () => {
  const user = userEvent.setup();
  render(
    <EnvelopeCard
      envelope={{
        category: "Cash App Payback",
        assigned: "368.32",
        spent: "368.32",
        remaining: "0.00",
        spent_cleared: "0.00",
        spent_planned: "368.32",
        activity: [
          { payee: "Cash App", occurred_on: "2026-09-02", amount: "68.32", status: "planned" },
          { payee: "Cash App", occurred_on: "2026-09-10", amount: "300.00", status: "planned" },
        ],
      }}
      draft="368.32"
      onDraftChange={() => {}}
      onAssign={() => {}}
    />,
  );
  await user.click(screen.getByRole("button", { name: /cash app payback/i }));
  expect(screen.queryByTestId("envelope-cleared-Cash App Payback")).not.toBeInTheDocument();
  expect(screen.queryByText(/cleared this month/i)).not.toBeInTheDocument();
  expect(screen.queryByText(/where purchases occurred/i)).not.toBeInTheDocument();
  expect(screen.queryByTestId("envelope-merchants-Cash App Payback")).not.toBeInTheDocument();
  const pending = screen.getByTestId("envelope-pending-Cash App Payback");
  expect(pending).toHaveTextContent("Cash App");
  expect(pending).toHaveTextContent("Sep 2");
  expect(pending).toHaveTextContent("68.32");
});

test("move within ready to assign commits without a confirm", async () => {
  const user = userEvent.setup();
  const onAssign = vi.fn();
  render(
    <EnvelopeCard
      envelope={{
        category: "Vehicle",
        assigned: "100.00",
        spent: "0.00",
        remaining: "100.00",
        spent_cleared: "0.00",
        spent_planned: "0.00",
        activity: [],
      }}
      draft="150.00"
      readyToAssign="64.90"
      onDraftChange={() => {}}
      onAssign={onAssign}
    />,
  );
  await user.click(screen.getByRole("button", { name: /vehicle/i }));
  await user.click(screen.getByRole("button", { name: /move \$50.00 here/i }));
  expect(onAssign).toHaveBeenCalledWith("150.00");
  expect(screen.queryByTestId("move-over-rta-confirm")).not.toBeInTheDocument();
});

test("move over ready to assign shows paper confirm and does not assign until confirmed", async () => {
  const user = userEvent.setup();
  const onAssign = vi.fn();
  render(
    <EnvelopeCard
      envelope={{
        category: "Vehicle",
        assigned: "100.00",
        spent: "0.00",
        remaining: "100.00",
        spent_cleared: "0.00",
        spent_planned: "0.00",
        activity: [],
      }}
      draft="400.00"
      readyToAssign="64.90"
      onDraftChange={() => {}}
      onAssign={onAssign}
    />,
  );
  await user.click(screen.getByRole("button", { name: /vehicle/i }));
  await user.click(screen.getByRole("button", { name: /move \$300.00 here/i }));
  expect(onAssign).not.toHaveBeenCalled();
  const confirm = screen.getByTestId("move-over-rta-confirm");
  expect(confirm).toHaveTextContent(/more than ready to assign/i);
  expect(confirm).toHaveTextContent("$64.90");
  expect(confirm).toHaveTextContent("$300.00");
  expect(confirm).toHaveTextContent("-$235.10");
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(confirm).not.toHaveClass("MuiDialog-paper");
  expect(screen.queryByRole("button", { name: /move \$300.00 here/i })).not.toBeInTheDocument();

  await user.click(screen.getByRole("button", { name: /cancel/i }));
  expect(onAssign).not.toHaveBeenCalled();
  expect(screen.queryByTestId("move-over-rta-confirm")).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: /move \$300.00 here/i })).toBeInTheDocument();

  await user.click(screen.getByRole("button", { name: /move \$300.00 here/i }));
  await user.click(screen.getByRole("button", { name: /move anyway/i }));
  expect(onAssign).toHaveBeenCalledWith("400.00");
});

test("envelope card enter commits a dirty assigned draft after expand", async () => {
  const user = userEvent.setup();
  const onAssign = vi.fn();
  render(
    <EnvelopeCard
      envelope={{
        category: "Housing",
        assigned: "2100.00",
        spent: "0.00",
        remaining: "2100.00",
        spent_cleared: "0.00",
        spent_planned: "0.00",
        activity: [],
      }}
      draft="2600.00"
      onDraftChange={() => {}}
      onAssign={onAssign}
    />,
  );
  await user.click(screen.getByRole("button", { name: /housing/i }));
  await user.type(screen.getByLabelText(/housing assigned/i), "{Enter}");
  expect(onAssign).toHaveBeenCalledWith("2600.00");
});
