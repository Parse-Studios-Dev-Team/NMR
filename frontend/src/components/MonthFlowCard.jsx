import { Box, Typography } from "@mui/material";
import { formatMoney, formatSignedMoney } from "../formatMoney.js";
import { toCents } from "../spendingBudget.js";

function detailLine(cleared, planned, clearedWord, plannedWord, status, kind) {
  const hasSplit = cleared != null && cleared !== "" && planned != null && planned !== "";
  if (hasSplit) {
    const clearedCents = toCents(cleared);
    const plannedCents = toCents(planned);
    if (clearedCents !== 0 && plannedCents !== 0) {
      return `${formatMoney(cleared)} ${clearedWord} · ${formatMoney(planned)} ${plannedWord}`;
    }
    if (plannedCents !== 0) {
      return plannedWord === "expected" ? "Not yet received" : "Planned";
    }
    if (clearedCents !== 0) {
      return clearedWord === "received" ? "Received" : "Posted";
    }
  }
  if (!status) {
    return "";
  }
  if (kind === "income") {
    return status === "planned" ? "Planned" : "Cleared";
  }
  if (kind === "expense") {
    return status === "cleared" ? "Cleared" : "Planned";
  }
  return "";
}

function signedOut(amount) {
  return `−${formatMoney(amount)}`;
}

function LedgerLine({ testId, amountTestId, chipTestId, label, detail, amount, direction, walk, emphasize, amountColor }) {
  return (
    <Box
      className={`nmr-compact-ledger__row${emphasize ? " is-total" : ""}`}
      data-testid={testId}
      data-amount={amount}
      data-direction={direction}
      data-walk={walk ? "true" : "false"}
    >
      <span>
        {label}
        {detail ? (
          <small data-testid={chipTestId}>{detail}</small>
        ) : chipTestId ? (
          <small data-testid={chipTestId} />
        ) : null}
      </span>
      <b data-testid={amountTestId} style={{ color: amountColor }}>
        {direction === "out" && !emphasize ? signedOut(amount) : emphasize ? formatSignedMoney(amount) : formatMoney(amount)}
      </b>
    </Box>
  );
}

export default function MonthFlowCard({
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
  monthClosed = false,
}) {
  const incomeDetail = detailLine(incomeCleared, incomePlanned, "received", "expected", incomeStatus, "income");
  const expenseDetail = detailLine(expenseCleared, expensePlanned, "posted", "planned", expenseStatus, "expense");
  const showFromLast = fromLastMonth != null && fromLastMonth !== "";
  const showEnding = toNextMonth != null && toNextMonth !== "";
  const endingLabel = monthClosed ? "Cash at month end" : "Cash forecast at month end";

  return (
    <Box className="nmr-month-flow nmr-compact-ledger" data-testid="month-flow">
      <div className="nmr-compact-ledger__head">
        <div>
          <p className="nmr-equation-eyebrow">Income & expenses</p>
          <h2>This month</h2>
        </div>
      </div>
      {showFromLast ? (
        <LedgerLine
          testId="month-flow-from-last-month"
          amountTestId="month-flow-from-last-month-amount"
          chipTestId="month-flow-from-last-month-chip"
          label="Cash carried in"
          detail="Prior month's ending cash"
          amount={fromLastMonth}
          direction="in"
          walk
          amountColor="var(--nmr-spend-bar)"
        />
      ) : null}
      <LedgerLine
        testId="month-flow-income"
        amountTestId="month-flow-income-amount"
        chipTestId="month-flow-income-chip"
        label="Income"
        detail={incomeDetail}
        amount={income}
        direction="in"
        walk
        amountColor="var(--nmr-spend-bar)"
      />
      <LedgerLine
        testId="month-flow-expenses"
        amountTestId="month-flow-expenses-amount"
        chipTestId="month-flow-expense-chip"
        label="Expenses"
        detail={expenseDetail}
        amount={expenses}
        direction="out"
        walk
        amountColor="var(--nmr-floor-card-text)"
      />
      <LedgerLine
        testId="month-flow-net"
        amountTestId="month-flow-net-amount"
        chipTestId="month-flow-net-chip"
        label="Income minus expenses"
        detail="Not the amount left to assign"
        amount={net}
        direction={toCents(net) < 0 ? "out" : "in"}
        walk={false}
        emphasize
        amountColor={toCents(net) < 0 ? "var(--nmr-flow-negative)" : "var(--nmr-spend-bar)"}
      />
      {(adjustments || []).map((adjustment) => {
        if (adjustment == null || toCents(adjustment.amount) === 0) {
          return null;
        }
        const direction = adjustment.direction === "out" ? "out" : "in";
        return (
          <LedgerLine
            key={adjustment.key}
            testId={`month-flow-adjustment-${adjustment.key}`}
            amountTestId={`month-flow-adjustment-${adjustment.key}-amount`}
            chipTestId={`month-flow-adjustment-${adjustment.key}-chip`}
            label={adjustment.label}
            detail={adjustment.chip}
            amount={adjustment.amount}
            direction={direction}
            walk
            amountColor={direction === "out" ? "var(--nmr-floor-card-text)" : "var(--nmr-spend-bar)"}
          />
        );
      })}
      {showEnding ? (
        <LedgerLine
          testId="month-flow-to-next-month"
          amountTestId="month-flow-to-next-month-amount"
          chipTestId="month-flow-to-next-month-chip"
          label={endingLabel}
          detail="Cash"
          amount={toNextMonth}
          direction="out"
          walk={false}
          emphasize
          amountColor="var(--nmr-floor-card-text)"
        />
      ) : null}
    </Box>
  );
}
