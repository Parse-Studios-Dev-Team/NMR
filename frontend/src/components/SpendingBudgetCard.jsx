import { useLayoutEffect, useRef, useState } from "react";
import { CheckIcon, WarningIcon } from "../icons.jsx";
import { formatMoney } from "../formatMoney.js";
import { coverLine, coverOverspendFromReadyToAssign, centsToAmount } from "../overspendCover.js";
import {
  captionSharesLine,
  formatCents,
  readyToAssignCopy,
  spendingGroups,
} from "../spendingBudget.js";

function rowRemainingCents(row, cover) {
  return cover.categories[row.category]?.remainingCents ?? 0;
}

function SpendSection({ id, title, rows, cover }) {
  const subtotalCents = rows.reduce((sum, row) => sum + rowRemainingCents(row, cover), 0);
  if (rows.length === 0) {
    return null;
  }
  return (
    <section className="nmr-spend-section" data-testid={`spending-section-${id}`}>
      <div className="nmr-spend-section-head">
        <h3>{title}</h3>
        <span data-testid={`spending-subtotal-${id}`}>{formatCents(subtotalCents)} left</span>
      </div>
      <ul className="nmr-floor-rows">
        {rows.map((row) => (
          <li
            key={row.category}
            className={`nmr-floor-row${row.overspent ? " is-over" : ""}`}
            data-testid={`spending-row-${row.category}`}
          >
            <div className="nmr-floor-row-top">
              <span className="nmr-floor-cat">
                {row.category}
                {row.overspent ? (
                  <span className="nmr-over-chip" data-testid={`spending-over-${row.category}`}>
                    <WarningIcon size={14} />
                    Over {formatMoney(Math.abs(row.left))}
                  </span>
                ) : null}
              </span>
              <span
                className={`nmr-floor-left${row.overspent ? " is-over" : ""}`}
                data-testid={`spending-left-${row.category}`}
              >
                {formatMoney(centsToAmount(rowRemainingCents(row, cover)))}
                <span>left</span>
                {(cover.categories[row.category]?.shortfallCents ?? 0) > 0 ? (
                  <span data-testid={`spending-shortfall-${row.category}`}>
                    {` Short ${formatCents(cover.categories[row.category].shortfallCents)}`}
                  </span>
                ) : null}
              </span>
            </div>
            <div className="nmr-spend-track" aria-hidden="true">
              <i
                className={`nmr-spend-fill${row.overspent ? " is-over" : ""}`}
                data-testid={`spending-fill-${row.category}`}
                style={{ width: `${row.percent}%` }}
              />
            </div>
            <p className="nmr-floor-meta">
              <span
                className={row.overspent ? "nmr-over-spent is-over" : undefined}
                data-testid={`spending-spent-${row.category}`}
              >
                {formatMoney(row.spent)} spent
              </span>
              {` of ${formatMoney(row.budget)}`}
            </p>
          </li>
        ))}
      </ul>
    </section>
  );
}

function ReadyToAssignLine({ ready, showSendToSavings, onSendToSavings }) {
  const copyRef = useRef(null);
  const dotWidthRef = useRef(16);
  const [sameLine, setSameLine] = useState(true);

  useLayoutEffect(() => {
    const root = copyRef.current;
    if (!root || typeof ResizeObserver === "undefined") {
      return undefined;
    }
    const measure = () => {
      const amount = root.querySelector("[data-testid='rta-amount']");
      const hint = root.querySelector("[data-testid='rta-hint']");
      const dot = root.querySelector("[data-testid='rta-dot']");
      if (!amount || !hint) {
        return;
      }
      if (dot && dot.offsetWidth > 0) {
        dotWidthRef.current = dot.offsetWidth;
      }
      const gap = Number.parseFloat(getComputedStyle(root).columnGap) || 0;
      setSameLine(
        captionSharesLine({
          amountWidth: amount.scrollWidth,
          hintWidth: hint.scrollWidth,
          dotWidth: dotWidthRef.current,
          gap,
          containerWidth: root.clientWidth,
        }),
      );
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(root);
    return () => observer.disconnect();
  }, [ready.text, ready.hint]);

  return (
    <div className="nmr-rta-line" data-testid="rta">
      <p
        ref={copyRef}
        className={`nmr-rta-copy${ready.tone === "over" ? " is-over" : ""}${sameLine ? "" : " is-wrapped"}`}
        data-testid="rta-copy"
      >
        <span data-testid="rta-amount">{ready.text}</span>
        <span className="nmr-rta-hint nmr-rta-dot" data-testid="rta-dot" aria-hidden="true">
          {" · "}
        </span>
        <span className="nmr-rta-hint nmr-rta-caption" data-testid="rta-hint">
          {ready.hint}
        </span>
      </p>
      {showSendToSavings ? (
        <button type="button" className="nmr-rta-send" onClick={onSendToSavings}>
          Assign to Savings envelope
        </button>
      ) : null}
    </div>
  );
}

export default function SpendingBudgetCard({
  envelopes,
  readyToAssign = null,
  showSendToSavings = false,
  onSendToSavings,
  changed = false,
}) {
  const groups = spendingGroups(envelopes);
  const cover = coverOverspendFromReadyToAssign({ envelopes, readyToAssign });
  const line = coverLine(cover);
  const shownReady =
    readyToAssign == null || readyToAssign === ""
      ? readyToAssign
      : centsToAmount(cover.readyToAssignCents);
  const ready = readyToAssignCopy(shownReady);
  const spendableCents = [...groups.discretionary, ...groups.fixed].reduce(
    (sum, row) => sum + rowRemainingCents(row, cover),
    0,
  );

  return (
    <article className="nmr-floor-card" data-testid="spending-box">
      {changed ? (
        <div className="nmr-floor-chip" data-testid="spending-budget-unaffected">
          <CheckIcon />
          Spending Budget Unaffected
        </div>
      ) : null}
      {ready ? (
        <ReadyToAssignLine
          ready={ready}
          showSendToSavings={showSendToSavings}
          onSendToSavings={onSendToSavings}
        />
      ) : null}
      <p className="nmr-floor-eyebrow">Spending Budget</p>
      <h2 className="nmr-floor-money" data-testid="spending-left-total">
        {formatCents(spendableCents)} <span>left</span>
      </h2>
      <p className="nmr-floor-sub" data-testid="spending-budgeted">
        of {formatCents(groups.reconcile.budgetedCents)} budgeted this month
      </p>
      {line ? (
        <p className="nmr-reconcile" data-testid="spending-reconcile">
          {line}
        </p>
      ) : null}
      {cover.shortfallCents > 0 ? (
        <p data-testid="spending-shortfall">Short {formatCents(cover.shortfallCents)}</p>
      ) : null}
      <SpendSection id="discretionary" title="Discretionary" rows={groups.discretionary} cover={cover} />
      <SpendSection id="fixed" title="Fixed / Scheduled" rows={groups.fixed} cover={cover} />
    </article>
  );
}
