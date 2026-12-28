export function hasMonthFlow(budget) {
  return budget != null && budget.month_income != null && budget.month_income !== "";
}

export function monthFlowChipLabel(kind, status) {
  switch (kind) {
    case "income":
      return status === "planned" ? "Planned" : "Cleared";
    case "expense":
      return status === "cleared" ? "Cleared" : "Planned";
    default: {
      const unexpected = kind;
      throw new Error(`Unknown month flow chip kind: ${unexpected}`);
    }
  }
}

function toCents(value) {
  const text = String(value ?? "0").trim();
  const negative = text.startsWith("-");
  const [whole, frac = ""] = text.replace("-", "").split(".");
  const cents = Number(whole || 0) * 100 + Number((frac + "00").slice(0, 2));
  return negative ? -cents : cents;
}

function hasBothSides(cleared, planned) {
  if (cleared == null || cleared === "" || planned == null || planned === "") {
    return false;
  }
  return toCents(cleared) !== 0 && toCents(planned) !== 0;
}

function activityRows({
  id,
  plannedId,
  label,
  total,
  cleared,
  planned,
  status,
  direction,
  kind,
  chipKind,
  testId,
  plannedTestId,
  amountTestId,
  plannedAmountTestId,
  chipTestId,
  plannedChipTestId,
  directionTestId,
  plannedDirectionTestId,
  glyphTestId,
  plannedGlyphTestId,
}) {
  const directionChip = direction === "in" ? "In" : "Out";
  if (hasBothSides(cleared, planned)) {
    const shared = { label, direction, directionChip, kind, walk: true };
    return [
      {
        ...shared,
        id,
        amount: cleared,
        chip: "Cleared",
        testId,
        amountTestId,
        chipTestId,
        directionTestId,
        glyphTestId,
      },
      {
        ...shared,
        id: plannedId,
        amount: planned,
        chip: "Planned",
        testId: plannedTestId,
        amountTestId: plannedAmountTestId,
        chipTestId: plannedChipTestId,
        directionTestId: plannedDirectionTestId,
        glyphTestId: plannedGlyphTestId,
      },
    ];
  }
  return [
    {
      id,
      label,
      amount: total,
      direction,
      chip: monthFlowChipLabel(chipKind, status),
      directionChip,
      kind,
      testId,
      amountTestId,
      chipTestId,
      directionTestId,
      glyphTestId,
      walk: true,
    },
  ];
}

export function monthFlowRows({
  income,
  incomeCleared,
  incomePlanned,
  fromLastMonth,
  expenses,
  expenseCleared,
  expensePlanned,
  net,
  toNextMonth,
  incomeStatus,
  expenseStatus,
  adjustments,
}) {
  const rows = activityRows({
    id: "income",
    plannedId: "income-planned",
    label: "Income",
    total: income,
    cleared: incomeCleared,
    planned: incomePlanned,
    status: incomeStatus,
    direction: "in",
    kind: "income",
    chipKind: "income",
    testId: "month-flow-income",
    plannedTestId: "month-flow-income-planned",
    amountTestId: "month-flow-income-amount",
    plannedAmountTestId: "month-flow-income-planned-amount",
    chipTestId: "month-flow-income-chip",
    plannedChipTestId: "month-flow-income-planned-chip",
    directionTestId: "month-flow-income-direction",
    plannedDirectionTestId: "month-flow-income-planned-direction",
    glyphTestId: "month-flow-income-glyph",
    plannedGlyphTestId: "month-flow-income-planned-glyph",
  });

  if (fromLastMonth != null && fromLastMonth !== "") {
    rows.push({
      id: "from-last-month",
      label: "From last month",
      amount: fromLastMonth,
      direction: "in",
      chip: "Cash",
      directionChip: "In",
      kind: "fromLastMonth",
      testId: "month-flow-from-last-month",
      amountTestId: "month-flow-from-last-month-amount",
      chipTestId: "month-flow-from-last-month-chip",
      directionTestId: "month-flow-from-last-month-direction",
      glyphTestId: "month-flow-from-last-month-glyph",
      walk: true,
    });
  }

  rows.push(
    ...activityRows({
      id: "expenses",
      plannedId: "expenses-planned",
      label: "Expenses",
      total: expenses,
      cleared: expenseCleared,
      planned: expensePlanned,
      status: expenseStatus,
      direction: "out",
      kind: "expense",
      chipKind: "expense",
      testId: "month-flow-expenses",
      plannedTestId: "month-flow-expenses-planned",
      amountTestId: "month-flow-expenses-amount",
      plannedAmountTestId: "month-flow-expenses-planned-amount",
      chipTestId: "month-flow-expense-chip",
      plannedChipTestId: "month-flow-expenses-planned-chip",
      directionTestId: "month-flow-expense-direction",
      plannedDirectionTestId: "month-flow-expenses-planned-direction",
      glyphTestId: "month-flow-expense-glyph",
      plannedGlyphTestId: "month-flow-expenses-planned-glyph",
    }),
  );

  rows.push({
    id: "net",
    label: "Net",
    amount: net,
    direction: toCents(net) < 0 ? "out" : "in",
    chip: "Income - expenses",
    directionChip: null,
    kind: "net",
    testId: "month-flow-net",
    amountTestId: "month-flow-net-amount",
    chipTestId: "month-flow-net-chip",
    directionTestId: null,
    glyphTestId: "month-flow-net-glyph",
    walk: false,
  });

  for (const adjustment of adjustments || []) {
    if (adjustment == null || toCents(adjustment.amount) === 0) {
      continue;
    }
    const direction = adjustment.direction === "out" ? "out" : "in";
    rows.push({
      id: `adjustment-${adjustment.key}`,
      label: adjustment.label,
      amount: adjustment.amount,
      direction,
      chip: adjustment.chip,
      directionChip: direction === "out" ? "Out" : "In",
      kind: "adjustment",
      testId: `month-flow-adjustment-${adjustment.key}`,
      amountTestId: `month-flow-adjustment-${adjustment.key}-amount`,
      chipTestId: `month-flow-adjustment-${adjustment.key}-chip`,
      directionTestId: `month-flow-adjustment-${adjustment.key}-direction`,
      glyphTestId: `month-flow-adjustment-${adjustment.key}-glyph`,
      walk: true,
    });
  }

  if (toNextMonth != null && toNextMonth !== "") {
    rows.push({
      id: "to-next-month",
      label: "To next month",
      amount: toNextMonth,
      direction: "out",
      chip: "Cash",
      directionChip: null,
      kind: "toNextMonth",
      testId: "month-flow-to-next-month",
      amountTestId: "month-flow-to-next-month-amount",
      chipTestId: "month-flow-to-next-month-chip",
      directionTestId: null,
      glyphTestId: "month-flow-to-next-month-glyph",
      walk: false,
    });
  }

  return rows;
}

export function monthFlowWalkCents(rows) {
  return rows.reduce((sum, row) => {
    if (!row.walk) {
      return sum;
    }
    const cents = Math.abs(toCents(row.amount));
    return sum + (row.direction === "out" ? -cents : cents);
  }, 0);
}
