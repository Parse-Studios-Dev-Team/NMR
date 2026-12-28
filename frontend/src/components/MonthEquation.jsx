import { useState } from "react";
import { CaretDown, CaretRight } from "@phosphor-icons/react";
import { Link, useInRouterContext } from "react-router-dom";
import useSWR from "swr";
import "../budgetEquation.css";
import { cashFloorLine } from "../cashFloorCopy.js";
import { formatMoney } from "../formatMoney.js";
import { formatPolicyDollars } from "../floor.js";
import { hasMonthFlow } from "../monthFlow.js";
import { formatRegisterAmount, registerAmountClass } from "../registerRow.js";
import {
  equationAmount,
  formatPlanDate,
  leftToAssignFromBudget,
} from "../leftToAssign.js";
import { formatCents, spendingGroups, toCents } from "../spendingBudget.js";
import { swrAuthFetcher } from "../utils/apiClient.js";
import FloorPair from "./FloorPair.jsx";
import MonthFlowCard from "./MonthFlowCard.jsx";
import Drawer from "./Drawer.jsx";

function BreakdownLine({ id, label, detail, amount, role, over = false }) {
  return (
    <div
      className={`nmr-equation-line${role === "total" ? " is-total" : ""}${over ? " is-over" : ""}`}
      data-testid={id}
      data-cents={toCents(amount)}
      data-role={role}
    >
      <span>
        {label}
        {detail ? <small>{detail}</small> : null}
      </span>
      <b>{equationAmount(amount, role)}</b>
    </div>
  );
}

function transferRows(envelopes) {
  return (envelopes || [])
    .filter((row) => String(row.category || "").trim().toLowerCase() === "transfer")
    .map((row) => {
      const budget = Number(row.assigned);
      const spent = Number(row.spent);
      const remaining = Number(row.remaining);
      const budgetAmount = Number.isFinite(budget) ? budget : 0;
      const spentAmount = Number.isFinite(spent) ? spent : 0;
      const left = Number.isFinite(remaining) ? remaining : budgetAmount - spentAmount;
      let percent = 0;
      if (budgetAmount > 0) {
        percent = Math.min(100, Math.max(0, (spentAmount / budgetAmount) * 100));
      } else if (spentAmount > 0) {
        percent = 100;
      }
      return {
        category: row.category,
        left,
        spent: spentAmount,
        budget: budgetAmount,
        percent,
        overspent: false,
        activity: Array.isArray(row.activity) ? row.activity : [],
      };
    });
}

function signedCategoryAmount(amount) {
  // Category activity stores an outflow magnitude. Register amounts are signed.
  const text = String(amount ?? "")
    .trim()
    .replaceAll("\u2212", "-");
  if (!text || text.startsWith("-") || text.startsWith("+")) {
    return text;
  }
  const numeric = Number(text.replace(/[$,]/g, ""));
  if (!Number.isFinite(numeric) || numeric === 0) {
    return text;
  }
  return `-${text}`;
}

function activityInMonth(activity, month) {
  const prefix = `${month}-`;
  return (activity || []).filter((row) => {
    const occurred = String(row.occurred_on || "");
    // Undated rows belong to this month's envelope payload.
    if (!occurred) {
      return true;
    }
    return occurred.startsWith(prefix);
  });
}

function EnvelopeTransactions({ category, rows }) {
  if (rows.length === 0) {
    return (
      <p className="nmr-envelope-tx__empty" data-testid={`envelope-transactions-${category}`}>
        No transactions this month.
      </p>
    );
  }
  return (
    <ul className="nmr-envelope-tx" data-testid={`envelope-transactions-${category}`}>
      {rows.map((row, index) => {
        const signed = signedCategoryAmount(row.amount);
        return (
          <li key={`${row.occurred_on}-${row.payee}-${index}`} className="nmr-envelope-tx__row">
            <span className="nmr-envelope-tx__date">{formatPlanDate(row.occurred_on)}</span>
            <span className="nmr-envelope-tx__payee">{row.payee || category}</span>
            <span
              className={`nmr-envelope-tx__amount ${registerAmountClass(signed)}`}
              data-testid="envelope-transaction-amount"
            >
              {formatRegisterAmount(signed)}
            </span>
          </li>
        );
      })}
    </ul>
  );
}

function EnvelopeRow({ row, month, onReview }) {
  const [open, setOpen] = useState(false);
  const listId = `envelope-tx-${row.category.replace(/\s+/g, "-")}`;
  const transactions = activityInMonth(row.activity, month);
  const nearLimit = !row.overspent && row.budget > 0 && row.left > 0 && row.percent >= 85;
  return (
    <div
      className={`nmr-envelope-row${row.overspent ? " is-over" : ""}`}
      data-testid={`spending-row-${row.category}`}
    >
      <div className="nmr-envelope-row__top">
        <div className="nmr-envelope-name-cluster">
          <button
            type="button"
            className="nmr-envelope-name"
            data-testid={`envelope-${row.category}`}
            aria-expanded={open}
            aria-controls={listId}
            onClick={() => setOpen((value) => !value)}
          >
            {row.category}
            {row.overspent ? " · over budget" : ""}
          </button>
          {row.overspent ? (
            <span className="nmr-envelope-pill nmr-envelope-pill--over">Over</span>
          ) : nearLimit ? (
            <span className="nmr-envelope-pill nmr-envelope-pill--near">Near limit</span>
          ) : null}
        </div>
        <div className="nmr-envelope-row__right">
          <span className="nmr-envelope-left" data-testid={`spending-left-${row.category}`}>
            <span data-testid={`envelope-remaining-${row.category}`}>{formatMoney(row.left)}</span>
            <small> left</small>
          </span>
          {onReview ? (
            <button
              type="button"
              className="nmr-envelope-review"
              aria-label={`Review ${row.category}`}
              title={`Review ${row.category}`}
              onClick={() => onReview(row.category)}
            >
              <CaretRight size={16} aria-hidden="true" />
            </button>
          ) : null}
        </div>
      </div>
      <div className="nmr-envelope-track" aria-hidden="true">
        <i data-testid={`spending-fill-${row.category}`} style={{ width: `${row.percent}%` }} />
      </div>
      <p className="nmr-envelope-meta">
        {formatMoney(row.spent)} spent or planned · {formatMoney(row.budget)} set aside
      </p>
      {open ? (
        <div id={listId}>
          <EnvelopeTransactions category={row.category} rows={transactions} />
        </div>
      ) : null}
    </div>
  );
}

function EnvelopeGroup({ id, title, rows, month, onReview }) {
  if (rows.length === 0) {
    return null;
  }
  const left = rows.reduce((sum, row) => sum + toCents(row.left), 0);
  return (
    <section data-testid={`spending-section-${id}`}>
      <div className="nmr-envelope-group">
        <span>{title}</span>
        <span data-testid={`spending-subtotal-${id}`}>{formatCents(left)} left</span>
      </div>
      {rows.map((row) => (
        <EnvelopeRow key={row.category} row={row} month={month} onReview={onReview} />
      ))}
    </section>
  );
}

function SafeToAssign({ figure }) {
  const [pinned, setPinned] = useState(false);
  const [hover, setHover] = useState(false);
  const open = pinned || hover;
  const breakdown = figure.breakdown || "";
  return (
    <div
      className="nmr-safe-assign"
      data-testid="safe-to-assign"
      onMouseEnter={() => setHover(true)}
      onMouseLeave={() => setHover(false)}
    >
      <button
        type="button"
        className="nmr-safe-assign__toggle"
        aria-expanded={open}
        aria-controls="safe-to-assign-breakdown"
        title={breakdown}
        onClick={() => setPinned((value) => !value)}
        onFocus={() => setHover(true)}
        onBlur={() => setHover(false)}
      >
        <span className="nmr-safe-assign__label" data-testid="safe-to-assign-label">
          {figure.label}
        </span>
        <span className="nmr-safe-assign__amount" data-testid="safe-to-assign-amount">
          {formatMoney(figure.amount)}
        </span>
      </button>
      <p
        id="safe-to-assign-breakdown"
        className="nmr-safe-assign__breakdown"
        data-testid="safe-to-assign-breakdown"
        hidden={!open}
      >
        {breakdown}
      </p>
    </div>
  );
}

function CashSafety({ accountId, month, canWrite, envelopes }) {
  const [open, setOpen] = useState(false);
  const { data, error } = useSWR(
    accountId && month ? `/api/floor?account_id=${accountId}&month=${month}` : null,
    swrAuthFetcher,
  );
  const cushion = data?.policy?.cash_floor ?? data?.opening?.amount;
  const cash = data?.checking_available;
  const floorLine = cushion != null && cash != null ? cashFloorLine(cash, cushion) : null;

  return (
    <section className="nmr-cash-safety" data-testid="cash-safety">
      <p className="nmr-equation-eyebrow">Cash safety floor</p>
      <h2>{cushion != null ? `Cash Floor ${formatPolicyDollars(cushion)}` : "Cash Floor"}</h2>
      {error ? <p className="nmr-cash-safety__note">Could not load cash safety.</p> : null}
      {cash != null ? (
        <div className="nmr-equation-line">
          <span>
            Cash today
            <small>Separate from the month forecast</small>
          </span>
          <b>{formatMoney(cash)}</b>
        </div>
      ) : null}
      {floorLine ? (
        <div className="nmr-equation-line">
          <span>{floorLine.label}</span>
          <b>{floorLine.amount}</b>
        </div>
      ) : null}
      <p className="nmr-cash-safety__note">
        {floorLine?.below
          ? "Cash below the cash floor is not covered just because envelopes still have money."
          : "Cash above the cash floor is not automatically free to spend."}
      </p>
      {canWrite ? (
        <button type="button" className="nmr-cash-safety__review" onClick={() => setOpen(true)}>
          Review cash safety
        </button>
      ) : null}
      <Drawer open={open} title="Cash safety floor" onClose={() => setOpen(false)}>
        <FloorPair
          accountId={accountId}
          month={month}
          envelopes={envelopes}
          canWrite={canWrite}
          showFloor
          showSpending={false}
        />
      </Drawer>
    </section>
  );
}

export default function MonthEquation({
  budget,
  month,
  accountId,
  envelopes,
  canWrite,
  canReviewCashSafety = canWrite,
  showFloor,
  showAssignToSavings,
  onAssignToSavings,
  onReviewEnvelope,
  monthClosed = false,
}) {
  const parts = leftToAssignFromBudget(budget);
  const groups = spendingGroups(envelopes);
  const transfers = transferRows(envelopes);
  const leftTotal = [...groups.discretionary, ...groups.fixed, ...transfers].reduce(
    (sum, row) => sum + toCents(row.left),
    0,
  );
  const setAside = groups.reconcile.budgetedCents;
  const overNames = (parts.overBudgetCategories || []).join(", ");
  const linkedCents = toCents(parts.linkedTransferInflow);
  const inRouter = useInRouterContext();

  return (
    <div className="nmr-month-equation" data-testid="month-equation">
      <section className="nmr-equation-card" data-testid="spending-box">
        <div className="nmr-equation-head">
          <div>
            <p className="nmr-equation-eyebrow">Spending budget</p>
            <h2>What&apos;s left in envelopes</h2>
          </div>
          <div className="nmr-equation-head__amount" data-testid="spending-left-total">
            {formatCents(leftTotal)} <small>left</small>
          </div>
        </div>
        <p className="nmr-equation-meta" data-testid="spending-budgeted">
          {formatCents(setAside)} set aside · tightest remaining first within each group
        </p>
        <EnvelopeGroup
          id="everyday"
          title="Everyday spending"
          rows={groups.discretionary}
          month={month}
          onReview={onReviewEnvelope}
        />
        <EnvelopeGroup
          id="bills"
          title="Bills & scheduled"
          rows={groups.fixed}
          month={month}
          onReview={onReviewEnvelope}
        />
        <EnvelopeGroup id="transfer" title="Transfers" rows={transfers} month={month} onReview={onReviewEnvelope} />
      </section>
      <div className="nmr-month-equation__rail">
        <section className="nmr-equation-hero" data-testid="rta">
          <div className="nmr-equation-hero__accent" />
          <p className="nmr-equation-eyebrow">Month forecast</p>
          <h2>Left to assign this month</h2>
          <p className="nmr-equation-hero__amount" data-testid="left-to-assign-amount">
            {formatMoney(parts.leftToAssign)}
          </p>
          <p className="nmr-equation-hero__helper" data-testid="left-to-assign-helper">
            Includes planned pay. This is your month&apos;s forecast, not cash you have today.
          </p>
          {budget?.safe_to_assign ? <SafeToAssign figure={budget.safe_to_assign} /> : null}
          {showAssignToSavings ? (
            <button type="button" className="nmr-assign-savings" onClick={onAssignToSavings}>
              Assign to Savings envelope
            </button>
          ) : null}
          <div className="nmr-scheduled-jump">
            {inRouter ? (
              <Link to="/scheduled" className="nmr-scheduled-jump__link">
                See upcoming bills on Scheduled ›
              </Link>
            ) : (
              <a href="/scheduled" className="nmr-scheduled-jump__link">
                See upcoming bills on Scheduled ›
              </a>
            )}
          </div>
          <details className="nmr-calc-disclosure" data-testid="assign-breakdown">
            <summary className="nmr-calc-disclosure__summary">
              <span>How this is calculated</span>
              <CaretDown size={16} aria-hidden="true" className="nmr-calc-disclosure__caret" />
            </summary>
            <div className="nmr-calc-disclosure__body">
              <BreakdownLine
                id="breakdown-cash-carried-in"
                label="Cash carried in"
                detail="Prior month's ending cash"
                amount={parts.cashCarriedIn}
                role="add"
              />
              <BreakdownLine
                id="breakdown-income-received"
                label="Income received"
                amount={parts.incomeReceived}
                role="add"
              />
              <BreakdownLine
                id="breakdown-pay-still-expected"
                label="Pay still expected"
                detail={toCents(parts.payStillExpected) !== 0 ? "Not yet received" : ""}
                amount={parts.payStillExpected}
                role="add"
              />
              <BreakdownLine
                id="breakdown-set-aside"
                label="Set aside in envelopes"
                amount={parts.setAside}
                role="subtract"
              />
              <BreakdownLine
                id="breakdown-over-budget"
                label="Over budget"
                detail={overNames}
                amount={parts.overBudget}
                role="subtract"
                over={toCents(parts.overBudget) > 0}
              />
              {toCents(parts.releasedUnused) !== 0 ? (
                <BreakdownLine
                  id="breakdown-returned-from-envelopes"
                  label="Returned from envelopes"
                  detail="Set-aside money you took back this month"
                  amount={parts.releasedUnused}
                  role="add"
                />
              ) : null}
              {budget?.safe_to_assign?.next_rent ? (
                <p className="nmr-equation-note" data-testid="next-rent-note">
                  Next rent {formatMoney(budget.safe_to_assign.next_rent)} is a bill still ahead. It is
                  not taken out of left to assign.
                </p>
              ) : null}
              <BreakdownLine
                id="breakdown-left-to-assign"
                label="Left to assign"
                detail="Month forecast"
                amount={parts.leftToAssign}
                role="total"
              />
              <p className="nmr-equation-note">Spending within an envelope doesn&apos;t change this number.</p>
              {linkedCents !== 0 ? (
                <p className="nmr-equation-note" data-testid="linked-transfer-note">
                  Transfers between accounts are in Income &amp; expenses, not in this forecast.
                </p>
              ) : null}
              {hasMonthFlow(budget) ? (
                <div className="nmr-calc-disclosure__flow">
                  <MonthFlowCard
                    income={budget.month_income}
                    incomeCleared={budget.income_cleared}
                    incomePlanned={budget.income_planned}
                    fromLastMonth={budget.from_last_month}
                    expenses={budget.month_expenses}
                    expenseCleared={budget.expense_cleared}
                    expensePlanned={budget.expense_planned}
                    net={budget.month_net}
                    toNextMonth={budget.to_next_month}
                    incomeStatus={budget.income_status}
                    expenseStatus={budget.expense_status}
                    adjustments={budget.flow_adjustments}
                    monthClosed={monthClosed}
                  />
                </div>
              ) : null}
            </div>
          </details>
        </section>
        {showFloor ? (
          <CashSafety
            accountId={accountId}
            month={month}
            canWrite={canReviewCashSafety}
            envelopes={envelopes}
          />
        ) : null}
      </div>
    </div>
  );
}
