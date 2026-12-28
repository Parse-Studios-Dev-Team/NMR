import { useMemo, useState } from "react";
import useSWR from "swr";
import { plainApiDetail } from "../apiDetail.js";
import { assignedAmountError } from "../assignedAmount.js";
import { canWriteLedger } from "../auth/roles.js";
import { formatMoney } from "../formatMoney.js";
import { useSelectedAccount } from "../hooks/useSelectedAccount.js";
import { useSelectedMonth } from "../hooks/useSelectedMonth.js";
import { useConnection } from "../offline/ConnectionContext.jsx";
import { formatIsoShort, formatWholeMoney } from "../runwayMath.js";
import {
  budgetMonthKind,
  budgetPlanAction,
  currentMonthKey,
  formatMonthLabel,
  formatMonthName,
  monthRelation,
  shiftMonthKey,
} from "../selectedMonth.js";
import api, { swrAuthFetcher } from "../utils/apiClient.js";
import { EnsureRunwayProvider, useRunway } from "../zeroChrome/RunwayContext.jsx";
import SideDrawer from "../zeroChrome/SideDrawer.jsx";

const emptyEnvelope = { category: "", newName: "", assigned: "" };
const emptyMerge = { source: "", target: "" };
const emptyRule = {
  match_text: "",
  match_type: "contains",
  category: "",
  direction: "any",
  priority: "0",
};

function citationLabel(row, evidence) {
  const cited = (evidence || []).find((item) => row.citation_ids?.includes(item.id));
  if (cited?.kind === "envelope") {
    return `Envelope ${row.citation_ids.join(", ")}`;
  }
  return `History ${(row.citation_ids || []).join(", ")}`;
}

function BudgetScreenInner() {
  const runway = useRunway();
  const { accounts, account, setAccountId, isLoading, error } = useSelectedAccount();
  const [month, setMonth] = useSelectedMonth({
    persistSearch: true,
    minMonth: account?.first_ledger_month,
  });
  const [drawer, setDrawer] = useState(null);
  const [reviewCategory, setReviewCategory] = useState(null);
  const [editAssigned, setEditAssigned] = useState("");
  const [assignError, setAssignError] = useState("");
  const [confirmOverRta, setConfirmOverRta] = useState(null);
  const [savingAssign, setSavingAssign] = useState(false);
  const [confirmRemove, setConfirmRemove] = useState(false);
  const [removingEnvelope, setRemovingEnvelope] = useState(false);
  const [removeError, setRemoveError] = useState("");
  const [moveTarget, setMoveTarget] = useState("");
  const [moveAmount, setMoveAmount] = useState(0);
  const [movingCushion, setMovingCushion] = useState(false);
  const [confirmMerge, setConfirmMerge] = useState(false);
  const [confirmSavings, setConfirmSavings] = useState(false);
  const [newEnvelope, setNewEnvelope] = useState(emptyEnvelope);
  const [newEnvelopeError, setNewEnvelopeError] = useState("");
  const [mergeForm, setMergeForm] = useState(emptyMerge);
  const [ruleForm, setRuleForm] = useState(emptyRule);
  const [monthSuggestion, setMonthSuggestion] = useState(null);
  const [suggestingMonth, setSuggestingMonth] = useState(false);
  const [confirmingMonth, setConfirmingMonth] = useState(false);
  const [startMonthStep, setStartMonthStep] = useState("choice");

  const { data: me } = useSWR("/api/auth/me", swrAuthFetcher);
  const { readOnly } = useConnection();
  const canWrite = canWriteLedger(me?.role) && !readOnly;
  const query = account ? `/api/envelopes?account_id=${account.id}&month=${month}` : null;
  const { data: budget, mutate: mutateBudget } = useSWR(query, swrAuthFetcher);
  const { data: categoriesData, mutate: mutateCategories } = useSWR("/api/categories", swrAuthFetcher);
  const { data: rulesData, mutate: mutateRules } = useSWR("/api/category-rules", swrAuthFetcher);

  const categories = categoriesData?.categories || [];
  const rules = rulesData?.rules || [];
  const envelopes = useMemo(() => budget?.envelopes || [], [budget?.envelopes]);
  const monthKind = budgetMonthKind(month, budget);
  const monthLocked = Boolean(budget?.locked) || monthKind === "past";
  const planAction = budgetPlanAction(month, budget);
  const planActionLabel = planAction === "budget-set" ? "Budget set" : "Start the month";
  const rtaAmount = Number(budget?.ready_to_assign ?? 0);
  const savingsAccount = accounts.find((item) => item.type === "savings");
  const showSendToSavings =
    canWrite
    && monthRelation(month) === "current"
    && account?.type === "checking"
    && Boolean(savingsAccount)
    && rtaAmount > 0;

  const totals = useMemo(() => {
    let budgeted = 0;
    let spent = 0;
    let left = 0;
    for (const row of envelopes) {
      if (String(row.category || "").toLowerCase() === "income") {
        continue;
      }
      budgeted += Number(row.assigned) || 0;
      spent += Number(row.spent) || 0;
      left += Number(row.remaining) || 0;
    }
    return { budgeted, spent, left };
  }, [envelopes]);

  const visibleEnvelopes = useMemo(
    () =>
      envelopes
        .filter((row) => String(row.category || "").toLowerCase() !== "income")
        .sort((a, b) => Number(a.remaining) - Number(b.remaining)),
    [envelopes],
  );

  const reviewed = visibleEnvelopes.find((row) => row.category === reviewCategory) || null;
  const canEditEnvelopes = canWrite && !monthLocked;
  const reviewedHasActivity = Boolean(
    reviewed && (Number(reviewed.spent) > 0 || (reviewed.activity || []).length > 0),
  );
  const moveTargets = useMemo(
    () => visibleEnvelopes.filter((row) => row.category !== reviewCategory),
    [visibleEnvelopes, reviewCategory],
  );

  function openReview(env) {
    setReviewCategory(env.category);
    setEditAssigned(String(env.assigned ?? "0.00"));
    setAssignError("");
    setConfirmOverRta(null);
    setConfirmRemove(false);
    setRemoveError("");
    const firstTarget = visibleEnvelopes.find((item) => item.category !== env.category);
    setMoveTarget(firstTarget?.category || "");
    const maxMove = Math.max(0, Math.floor(Number(env.remaining) || 0));
    setMoveAmount(Math.min(20, maxMove));
  }

  function closeReview() {
    setReviewCategory(null);
    setAssignError("");
    setConfirmOverRta(null);
    setConfirmRemove(false);
    setRemoveError("");
  }

  function closeToolDrawer() {
    setDrawer(null);
    setNewEnvelope(emptyEnvelope);
    setNewEnvelopeError("");
    setMergeForm(emptyMerge);
    setConfirmMerge(false);
    setRuleForm(emptyRule);
    setSuggestingMonth(false);
    setConfirmingMonth(false);
  }

  async function saveAssigned(category, nextAssigned, { force = false } = {}) {
    const err = assignedAmountError(nextAssigned);
    if (err) {
      setAssignError(err);
      return;
    }
    const currentRow = visibleEnvelopes.find((row) => row.category === category);
    const delta = Number(nextAssigned) - (Number(currentRow?.assigned) || 0);
    if (!force && delta > 0 && delta > rtaAmount) {
      setConfirmOverRta({
        category,
        nextAssigned,
        move: delta,
        nextRta: rtaAmount - delta,
      });
      return;
    }
    setConfirmOverRta(null);
    setSavingAssign(true);
    setAssignError("");
    try {
      const response = await api.put("/api/envelopes", {
        account_id: account.id,
        month,
        category,
        assigned: Number(nextAssigned).toFixed(2),
      });
      await mutateBudget(response.data, { revalidate: false });
      runway?.showToast(`Updated ${category} budget to ${formatMoney(nextAssigned)}`);
    } catch (errResponse) {
      setAssignError(plainApiDetail(errResponse?.response?.data?.detail, "Could not update this assignment."));
    } finally {
      setSavingAssign(false);
    }
  }

  async function removeEnvelopeForMonth() {
    if (!reviewed || !account || removingEnvelope) {
      return;
    }
    setRemovingEnvelope(true);
    setRemoveError("");
    const removedName = reviewed.category;
    const returnedAmount = Number(reviewed.assigned) || 0;
    try {
      const response = await api.delete("/api/envelopes", {
        params: {
          account_id: account.id,
          month,
          category: removedName,
        },
      });
      await mutateBudget(response.data, { revalidate: false });
      closeReview();
      runway?.showToast(
        returnedAmount > 0
          ? `Removed ${removedName} from ${formatMonthName(month)} · ${formatMoney(returnedAmount)} returned to Ready to Assign`
          : `Removed ${removedName} from ${formatMonthName(month)}`,
      );
    } catch (errResponse) {
      setRemoveError(
        plainApiDetail(
          errResponse?.response?.data?.detail,
          "Could not remove this envelope for this month.",
        ),
      );
    } finally {
      setRemovingEnvelope(false);
    }
  }

  async function applyCushionMove() {
    if (!reviewed || !moveTarget || moveAmount <= 0 || movingCushion) {
      return;
    }
    const targetRow = visibleEnvelopes.find((item) => item.category === moveTarget);
    if (!targetRow) {
      return;
    }
    setMovingCushion(true);
    setAssignError("");
    try {
      const fromNext = Math.max(0, (Number(reviewed.assigned) || 0) - moveAmount).toFixed(2);
      const toNext = ((Number(targetRow.assigned) || 0) + moveAmount).toFixed(2);
      await api.put("/api/envelopes", {
        account_id: account.id,
        month,
        category: reviewed.category,
        assigned: fromNext,
      });
      const latest = await api.put("/api/envelopes", {
        account_id: account.id,
        month,
        category: targetRow.category,
        assigned: toNext,
      });
      await mutateBudget(latest.data, { revalidate: false });
      runway?.showToast(`Moved ${formatWholeMoney(moveAmount)} from ${reviewed.category} to ${targetRow.category}`);
      closeReview();
    } catch (errResponse) {
      setAssignError(plainApiDetail(errResponse?.response?.data?.detail, "Could not move cushion."));
    } finally {
      setMovingCushion(false);
    }
  }

  async function openStartMonth() {
    setDrawer("start-month");
    setMonthSuggestion(null);
    setStartMonthStep("choice");
    if (planAction === "budget-set") {
      setSuggestingMonth(false);
      return;
    }
    setSuggestingMonth(true);
    try {
      const response = await api.post("/api/rag/suggest-month", {
        account_id: account.id,
        month,
      });
      setMonthSuggestion(response.data);
    } catch {
      setMonthSuggestion({ ok: false });
    } finally {
      setSuggestingMonth(false);
    }
  }

  async function confirmMonthPlan(event) {
    event.preventDefault();
    if (!monthSuggestion?.ok || confirmingMonth) {
      return;
    }
    setConfirmingMonth(true);
    try {
      let latest = null;
      for (const row of monthSuggestion.plan) {
        const response = await api.put("/api/envelopes", {
          account_id: account.id,
          month,
          category: row.category,
          assigned: row.assigned,
        });
        latest = response.data;
      }
      if (latest) {
        await mutateBudget(latest, { revalidate: false });
      }
      closeToolDrawer();
      runway?.showToast(`Applied ${formatMonthName(month)} budget plan`);
    } finally {
      setConfirmingMonth(false);
    }
  }

  async function sendToSavings() {
    if (!budget || !account) {
      return;
    }
    const savingsEnvelope = envelopes.find((row) => row.category === "Savings");
    const currentAssigned = Number(savingsEnvelope?.assigned ?? 0);
    const newAssigned = (currentAssigned + Number(budget.ready_to_assign)).toFixed(2);
    const response = await api.put("/api/envelopes", {
      account_id: account.id,
      month,
      category: "Savings",
      assigned: newAssigned,
    });
    await mutateBudget(response.data, { revalidate: false });
    setConfirmSavings(false);
    runway?.showToast(`Assigned ${formatMoney(budget.ready_to_assign)} to Savings`);
  }

  const beginningPlan = envelopes.filter((row) => Number(row.originally_budgeted) > 0);
  const canStepBack = !account?.first_ledger_month || month > account.first_ledger_month;

  return (
    <section className="zc-screen" id="s-envelopes" data-testid="envelopes-page">
      <div className="zc-head-row">
        <div>
          <p className="zc-eyebrow">Envelopes · {formatMonthName(month)}</p>
          <h2 className="zc-title">Where this month&apos;s money lives</h2>
        </div>
        <div className="zc-month-bar" data-testid="budget-month-stepper">
          <button
            type="button"
            aria-label="Previous month"
            disabled={!canStepBack}
            onClick={() => setMonth(shiftMonthKey(month, -1))}
          >
            ‹
          </button>
          <span className="zc-month-lbl" data-testid="budget-month">
            {formatMonthLabel(month)}
          </span>
          <button
            type="button"
            aria-label="Next month"
            onClick={() => setMonth(shiftMonthKey(month, 1))}
          >
            ›
          </button>
          {month !== currentMonthKey() ? (
            <button type="button" onClick={() => setMonth(currentMonthKey())}>
              Today
            </button>
          ) : null}
        </div>
      </div>

      <p className="zc-lead">
        Sunlit lanes, no boxes. Tap any envelope to inspect its recent activity, adjust its budget, or move cushion between envelopes.
      </p>

      {isLoading ? (
        <p className="zc-note">Loading accounts…</p>
      ) : error ? (
        <p className="zc-note zc-hib">Could not load accounts.</p>
      ) : !account ? (
        <p className="zc-note">No accounts yet.</p>
      ) : (
        <>
          <div className="zc-hud">
            <div className="zc-m">
              <div className="zc-k">Budgeted</div>
              <div className="zc-v zc-num" data-testid="env-budget-total">
                {formatWholeMoney(totals.budgeted)}
              </div>
            </div>
            <div className="zc-m">
              <div className="zc-k">Spent</div>
              <div className="zc-v zc-num" data-testid="env-spent-total">
                {formatWholeMoney(totals.spent)}
              </div>
            </div>
            <div className="zc-m">
              <div className="zc-k">Cushion left</div>
              <div
                className={`zc-v zc-num ${totals.left < 0 ? "zc-hib" : "zc-teal"}`}
                data-testid="env-left-total"
              >
                {formatWholeMoney(totals.left)}
              </div>
            </div>
            <div className="zc-m">
              <div className="zc-k">Left to assign</div>
              <div
                className={`zc-v zc-num${rtaAmount < 0 ? " zc-hib" : ""}`}
                data-testid="left-to-assign-amount"
              >
                {formatMoney(rtaAmount)}
              </div>
              <div className="zc-s" data-testid="rta-status-label">
                {monthLocked
                  ? "Closed month"
                  : rtaAmount < 0
                    ? "Overassigned"
                    : "Month forecast"}
              </div>
            </div>
          </div>

          <div className="zc-tools">
            {accounts.length > 1 ? (
              <select
                className="zc-sel"
                aria-label="Envelope account"
                style={{ width: "auto", marginTop: 0, padding: "8px 14px" }}
                value={String(account.id)}
                onChange={(e) => setAccountId(e.target.value)}
              >
                {accounts.map((item) => (
                  <option key={item.id} value={String(item.id)}>
                    {item.name}
                  </option>
                ))}
              </select>
            ) : null}
            {canWrite ? (
              <>
                <button
                  type="button"
                  className="zc-tact primary"
                  disabled={monthLocked}
                  onClick={() => setDrawer("envelope")}
                >
                  New envelope
                </button>
                {planAction ? (
                  <button
                    type="button"
                    className="zc-tact"
                    disabled={monthLocked}
                    onClick={openStartMonth}
                  >
                    {planActionLabel}
                  </button>
                ) : null}
                <button
                  type="button"
                  className="zc-tact"
                  onClick={() => setDrawer("rules")}
                >
                  Category rules
                </button>
                <button
                  type="button"
                  className="zc-tact"
                  onClick={() => {
                    setConfirmMerge(false);
                    setDrawer("merge");
                  }}
                >
                  Merge categories
                </button>
                {showSendToSavings ? (
                  confirmSavings ? (
                    <>
                      <button type="button" className="zc-tact primary" onClick={sendToSavings}>
                        Confirm assign {formatMoney(rtaAmount)} to Savings
                      </button>
                      <button type="button" className="zc-tact" onClick={() => setConfirmSavings(false)}>
                        Cancel
                      </button>
                    </>
                  ) : (
                    <button type="button" className="zc-tact" onClick={() => setConfirmSavings(true)}>
                      Assign to Savings
                    </button>
                  )
                ) : null}
              </>
            ) : null}
          </div>

          {budget?.history_imported ? (
            <p className="zc-note" data-testid="history-imported-note">
              history imported; mid-month changes not tracked
            </p>
          ) : null}

          {visibleEnvelopes.length === 0 ? (
            <div className="zc-glass-panel" data-testid="budget-empty-month">
              <p className="zc-lead" style={{ marginTop: 0 }}>
                {formatMonthName(month)} has no envelopes yet.
              </p>
              {canWrite && !monthLocked ? (
                <div className="zc-tools">
                  <button type="button" className="zc-tact primary" onClick={openStartMonth}>
                    Start assigning
                  </button>
                </div>
              ) : null}
            </div>
          ) : (
            <div className="zc-lanes" id="envLanes" data-testid="envelope-lanes">
              {visibleEnvelopes.map((env) => {
                const assigned = Number(env.assigned) || 0;
                const spent = Number(env.spent) || 0;
                const remaining = Number(env.remaining) || 0;
                const rawPct = assigned > 0 ? (spent / assigned) * 100 : spent > 0 ? 100 : 0;
                const pct = Math.min(100, Math.max(0, rawPct));
                const cls = remaining < 0 || rawPct > 100 ? "over" : rawPct > 75 ? "warn" : "";
                const laneBody = (
                  <>
                    <div className="zc-lane-info">
                      <div className="zc-nm">{env.category}</div>
                      <div className="zc-sub">
                        {formatWholeMoney(spent, 2)} of {formatWholeMoney(assigned)} · {Math.round(rawPct)}% used
                      </div>
                    </div>
                    <div className={`zc-meter ${cls}`}>
                      <i style={{ width: `${pct}%` }} />
                    </div>
                    <div className="zc-rt">
                      <b className={`zc-num ${remaining < 0 ? "zc-hib" : remaining < 40 ? "zc-cit" : ""}`}>
                        {formatWholeMoney(remaining)}
                      </b>
                      <span>{remaining < 0 ? "over budget" : "cushion left"}</span>
                    </div>
                  </>
                );
                if (canEditEnvelopes) {
                  return (
                    <div
                      key={env.category}
                      className="zc-lane is-editable"
                      data-testid={`envelope-lane-${env.category}`}
                      onClick={() => openReview(env)}
                    >
                      {laneBody}
                      <button
                        type="button"
                        className="zc-lane-edit"
                        aria-label={`Edit ${env.category}`}
                        data-testid={`edit-envelope-${env.category}`}
                        onClick={(event) => {
                          event.stopPropagation();
                          openReview(env);
                        }}
                      >
                        <svg
                          viewBox="0 0 24 24"
                          width="13"
                          height="13"
                          fill="none"
                          stroke="currentColor"
                          strokeWidth="2"
                          strokeLinecap="round"
                          strokeLinejoin="round"
                          aria-hidden="true"
                        >
                          <path d="M12 20h9" />
                          <path d="M16.5 3.5a2.121 2.121 0 0 1 3 3L7 19l-4 1 1-4L16.5 3.5z" />
                        </svg>
                        <span>Edit</span>
                      </button>
                    </div>
                  );
                }
                return (
                  <button
                    key={env.category}
                    type="button"
                    className="zc-lane"
                    data-testid={`envelope-lane-${env.category}`}
                    onClick={() => openReview(env)}
                  >
                    {laneBody}
                  </button>
                );
              })}
            </div>
          )}
        </>
      )}

      {/* Envelope Review & Edit Side Drawer (independent scroll, NMR-UI-030) */}
      <SideDrawer
        open={Boolean(reviewed)}
        eyebrow="Envelope"
        title={reviewed?.category || "Envelope"}
        onClose={closeReview}
        testId="envelope-review-drawer"
      >
        {reviewed ? (
          <>
            <div className="zc-kv">
              <span>Budget</span>
              <b className="zc-num">{formatMoney(reviewed.assigned)}</b>
            </div>
            <div className="zc-kv">
              <span>Spent</span>
              <b className="zc-num">{formatMoney(reviewed.spent)}</b>
            </div>
            <div className="zc-kv">
              <span>Cushion left</span>
              <b className={`zc-num ${Number(reviewed.remaining) < 0 ? "zc-hib" : "zc-teal"}`}>
                {formatMoney(reviewed.remaining)}
              </b>
            </div>
            <div
              className={`zc-meter ${
                Number(reviewed.remaining) < 0
                  ? "over"
                  : Number(reviewed.assigned) > 0 && Number(reviewed.spent) / Number(reviewed.assigned) > 0.75
                    ? "warn"
                    : ""
              }`}
              style={{ marginTop: 16 }}
            >
              <i
                style={{
                  width: `${Math.min(
                    100,
                    Number(reviewed.assigned) > 0
                      ? (Number(reviewed.spent) / Number(reviewed.assigned)) * 100
                      : 0,
                  )}%`,
                }}
              />
            </div>

            {canWrite && !monthLocked ? (
              <>
                <div className="zc-dsec">Adjust monthly budget</div>
                <form
                  onSubmit={(event) => {
                    event.preventDefault();
                    saveAssigned(reviewed.category, editAssigned);
                  }}
                >
                  <div className="zc-field" style={{ marginTop: 6 }}>
                    <label htmlFor="zc-env-assigned">Assigned amount</label>
                    <input
                      id="zc-env-assigned"
                      aria-label={`${reviewed.category} assigned`}
                      className="zc-input"
                      inputMode="decimal"
                      value={editAssigned}
                      onChange={(e) => {
                        setEditAssigned(e.target.value);
                        setAssignError("");
                        setConfirmOverRta(null);
                      }}
                    />
                  </div>
                  {assignError ? (
                    <p role="alert" className="zc-note zc-hib">
                      {assignError}
                    </p>
                  ) : null}
                  {confirmOverRta ? (
                    <div data-testid="move-over-rta-confirm" style={{ marginTop: 12 }}>
                      <p className="zc-note zc-cit" style={{ margin: "0 0 8px" }}>
                        Moving {formatMoney(confirmOverRta.move)} is more than Left to assign (
                        {formatMoney(rtaAmount)}). Left to assign will become{" "}
                        {formatMoney(confirmOverRta.nextRta)}.
                      </p>
                      <div className="zc-tools" style={{ marginTop: 0 }}>
                        <button
                          type="button"
                          className="zc-tact primary"
                          disabled={savingAssign}
                          onClick={() =>
                            saveAssigned(confirmOverRta.category, confirmOverRta.nextAssigned, { force: true })
                          }
                        >
                          Move anyway
                        </button>
                        <button
                          type="button"
                          className="zc-tact"
                          onClick={() => setConfirmOverRta(null)}
                        >
                          Cancel
                        </button>
                      </div>
                    </div>
                  ) : (
                    <div className="zc-tools">
                      <button type="submit" className="zc-tact primary" disabled={savingAssign}>
                        {savingAssign ? "Saving…" : "Save budget"}
                      </button>
                      {Number(reviewed.remaining) < 0 ? (
                        <button
                          type="button"
                          className="zc-tact"
                          disabled={savingAssign || rtaAmount <= 0}
                          title={rtaAmount <= 0 ? "No Left to assign available to cover this overspend" : undefined}
                          onClick={() => {
                            const coverAmt = Math.min(rtaAmount, Math.abs(Number(reviewed.remaining) || 0));
                            const target = ((Number(reviewed.assigned) || 0) + coverAmt).toFixed(2);
                            setEditAssigned(target);
                            saveAssigned(reviewed.category, target, { force: true });
                          }}
                        >
                          Cover {formatMoney(Math.abs(Number(reviewed.remaining)))}
                        </button>
                      ) : null}
                    </div>
                  )}
                </form>

                {Number(reviewed.remaining) > 0 && moveTargets.length > 0 ? (
                  <>
                    <div className="zc-dsec">Move cushion</div>
                    <label htmlFor="mvTo" style={{ fontSize: 13.5, color: "var(--muted)" }}>
                      Move to
                    </label>
                    <select
                      id="mvTo"
                      className="zc-sel"
                      value={moveTarget}
                      onChange={(e) => setMoveTarget(e.target.value)}
                    >
                      {moveTargets.map((item) => (
                        <option key={item.category} value={item.category}>
                          {item.category}
                        </option>
                      ))}
                    </select>
                    <div className="zc-fader" style={{ marginTop: 14 }}>
                      <div className="zc-row">
                        <span>Amount</span>
                        <b className="zc-num">{formatWholeMoney(moveAmount)}</b>
                      </div>
                      <input
                        type="range"
                        min="0"
                        max={Math.max(0, Math.floor(Number(reviewed.remaining)))}
                        step="5"
                        value={moveAmount}
                        style={{
                          "--p": `${
                            Math.floor(Number(reviewed.remaining)) > 0
                              ? (moveAmount / Math.floor(Number(reviewed.remaining))) * 100
                              : 0
                          }%`,
                        }}
                        aria-label="Cushion amount to move"
                        onChange={(e) => setMoveAmount(Number(e.target.value))}
                      />
                    </div>
                    {(() => {
                      const targetEnv = moveTargets.find((item) => item.category === moveTarget);
                      if (!targetEnv) return null;
                      return (
                        <>
                          <div className="zc-kv">
                            <span>{reviewed.category} after move</span>
                            <b className="zc-num">
                              {formatMoney((Number(reviewed.remaining) || 0) - moveAmount)}
                            </b>
                          </div>
                          <div className="zc-kv">
                            <span>{targetEnv.category} after move</span>
                            <b className="zc-num">
                              {formatMoney((Number(targetEnv.remaining) || 0) + moveAmount)}
                            </b>
                          </div>
                        </>
                      );
                    })()}
                    <div className="zc-tools">
                      <button
                        type="button"
                        className="zc-tact primary"
                        disabled={moveAmount <= 0 || movingCushion}
                        onClick={applyCushionMove}
                      >
                        {movingCushion ? "Moving…" : "Apply move"}
                      </button>
                    </div>
                  </>
                ) : null}
              </>
            ) : null}

            <div className="zc-dsec">Recent activity</div>
            {(reviewed.activity || []).length > 0 ? (
              reviewed.activity.map((tx, idx) => (
                <div key={`${tx.occurred_on}-${tx.payee}-${idx}`} className="zc-txmini">
                  <div>
                    {tx.payee || reviewed.category}
                    <span>
                      {formatIsoShort(tx.occurred_on)}
                      {tx.status === "planned" ? " · pending" : ""}
                    </span>
                  </div>
                  <b className="zc-num">{formatMoney(tx.amount)}</b>
                </div>
              ))
            ) : (
              <p className="zc-note">No activity recorded in this envelope this month.</p>
            )}

            {canEditEnvelopes ? (
              <div className="zc-drawer-danger" data-testid="remove-envelope-section">
                {reviewedHasActivity ? (
                  <>
                    <button
                      type="button"
                      className="zc-tact zc-danger-btn"
                      data-testid="remove-envelope-btn"
                      disabled
                    >
                      Remove from {formatMonthName(month)}
                    </button>
                    <p className="zc-note" data-testid="remove-envelope-guard">
                      {Number(reviewed.spent) > 0
                        ? `This envelope has ${formatMoney(reviewed.spent)} in ${formatMonthName(month)} activity. Set Assigned to $0 or move those transactions in Register before removing it for ${formatMonthName(month)}.`
                        : `This envelope has ${formatMonthName(month)} activity. Move those transactions in Register before removing it for ${formatMonthName(month)}.`}
                    </p>
                    <p className="zc-drawer-danger-help">
                      Removes this month&apos;s budget lane only — transactions stay untouched.
                    </p>
                  </>
                ) : confirmRemove ? (
                  <div data-testid="remove-envelope-confirm">
                    <p className="zc-drawer-danger-prompt">
                      {Number(reviewed.assigned) > 0
                        ? `Remove ${reviewed.category} from ${formatMonthLabel(month)}? ${formatMoney(reviewed.assigned)} assigned will return to Ready to Assign.`
                        : `Remove ${reviewed.category} from ${formatMonthLabel(month)}? This removes the empty budget lane for ${formatMonthName(month)}.`}
                    </p>
                    {removeError ? (
                      <p role="alert" className="zc-note zc-hib">
                        {removeError}
                      </p>
                    ) : null}
                    <div className="zc-tools" style={{ marginTop: 10 }}>
                      <button
                        type="button"
                        className="zc-tact hibiscus"
                        disabled={removingEnvelope}
                        onClick={removeEnvelopeForMonth}
                      >
                        {removingEnvelope ? "Removing…" : "Confirm remove"}
                      </button>
                      <button
                        type="button"
                        className="zc-tact"
                        disabled={removingEnvelope}
                        onClick={() => {
                          setConfirmRemove(false);
                          setRemoveError("");
                        }}
                      >
                        Cancel
                      </button>
                    </div>
                    <p className="zc-drawer-danger-help">
                      Removes this month&apos;s budget lane only — transactions stay untouched.
                    </p>
                  </div>
                ) : (
                  <>
                    <button
                      type="button"
                      className="zc-tact zc-danger-btn"
                      data-testid="remove-envelope-btn"
                      onClick={() => {
                        setConfirmRemove(true);
                        setRemoveError("");
                      }}
                    >
                      Remove from {formatMonthName(month)}
                    </button>
                    <p className="zc-drawer-danger-help">
                      Removes this month&apos;s budget lane only — transactions stay untouched.
                    </p>
                  </>
                )}
              </div>
            ) : null}
          </>
        ) : null}
      </SideDrawer>

      {/* New Envelope Drawer */}
      <SideDrawer
        open={drawer === "envelope"}
        eyebrow="Envelopes"
        title="New envelope"
        onClose={closeToolDrawer}
        testId="new-envelope-drawer"
      >
        <form
          onSubmit={async (event) => {
            event.preventDefault();
            const amountError = assignedAmountError(newEnvelope.assigned);
            if (amountError) {
              setNewEnvelopeError(amountError);
              return;
            }
            const category = newEnvelope.newName.trim() || newEnvelope.category;
            if (!category) {
              setNewEnvelopeError("Pick or enter a category name.");
              return;
            }
            const response = await api.put("/api/envelopes", {
              account_id: account.id,
              month,
              category,
              assigned: Number(newEnvelope.assigned).toFixed(2),
            });
            closeToolDrawer();
            await mutateBudget(response.data, { revalidate: false });
            await mutateCategories();
            runway?.showToast(`Added ${category} envelope`);
          }}
        >
          <div className="zc-field">
            <label htmlFor="ne-cat">Category</label>
            <select
              id="ne-cat"
              className="zc-sel"
              value={newEnvelope.category}
              onChange={(e) => setNewEnvelope({ ...newEnvelope, category: e.target.value })}
            >
              <option value="">Select…</option>
              {categories.map((item) => (
                <option key={item.id} value={item.name}>
                  {item.name}
                </option>
              ))}
            </select>
          </div>
          <div className="zc-field">
            <label htmlFor="ne-name">Or new name</label>
            <input
              id="ne-name"
              className="zc-input"
              value={newEnvelope.newName}
              onChange={(e) => setNewEnvelope({ ...newEnvelope, newName: e.target.value })}
            />
          </div>
          <div className="zc-field">
            <label htmlFor="ne-assigned">Assigned</label>
            <input
              id="ne-assigned"
              className="zc-input"
              inputMode="decimal"
              required
              value={newEnvelope.assigned}
              onChange={(e) => {
                setNewEnvelope({ ...newEnvelope, assigned: e.target.value });
                setNewEnvelopeError(assignedAmountError(e.target.value));
              }}
            />
          </div>
          {newEnvelopeError ? (
            <p role="alert" className="zc-note zc-hib">
              {newEnvelopeError}
            </p>
          ) : null}
          <div className="zc-tools">
            <button type="submit" className="zc-tact primary" disabled={!account || Boolean(newEnvelopeError)}>
              Add envelope
            </button>
          </div>
        </form>
      </SideDrawer>

      {/* Merge Categories Drawer (inline confirm, zero window.confirm) */}
      <SideDrawer
        open={drawer === "merge"}
        eyebrow="Categories"
        title="Merge categories"
        onClose={closeToolDrawer}
        testId="merge-categories-drawer"
      >
        <form
          onSubmit={async (event) => {
            event.preventDefault();
            if (!mergeForm.source || !mergeForm.target) return;
            if (!confirmMerge) {
              setConfirmMerge(true);
              return;
            }
            await api.post("/api/categories/merge", {
              source: mergeForm.source,
              target: mergeForm.target,
            });
            closeToolDrawer();
            await mutateBudget();
            await mutateCategories();
            runway?.showToast(`Merged ${mergeForm.source} into ${mergeForm.target}`);
          }}
        >
          <div className="zc-field">
            <label htmlFor="mc-src">Source</label>
            <select
              id="mc-src"
              className="zc-sel"
              value={mergeForm.source}
              onChange={(e) => {
                setMergeForm({ ...mergeForm, source: e.target.value });
                setConfirmMerge(false);
              }}
            >
              <option value="">Select…</option>
              {categories.map((item) => (
                <option key={`src-${item.id}`} value={item.name}>
                  {item.name}
                </option>
              ))}
            </select>
          </div>
          <div className="zc-field">
            <label htmlFor="mc-tgt">Target</label>
            <select
              id="mc-tgt"
              className="zc-sel"
              value={mergeForm.target}
              onChange={(e) => {
                setMergeForm({ ...mergeForm, target: e.target.value });
                setConfirmMerge(false);
              }}
            >
              <option value="">Select…</option>
              {categories.map((item) => (
                <option key={`tgt-${item.id}`} value={item.name}>
                  {item.name}
                </option>
              ))}
            </select>
          </div>
          {confirmMerge ? (
            <p className="zc-note zc-hib">
              This moves all rows from <b>{mergeForm.source}</b> into <b>{mergeForm.target}</b>. Click again to confirm.
            </p>
          ) : null}
          <div className="zc-tools">
            <button type="submit" className="zc-tact primary" disabled={!mergeForm.source || !mergeForm.target}>
              {confirmMerge ? "Confirm merge" : "Merge categories"}
            </button>
          </div>
        </form>
      </SideDrawer>

      {/* Category Rules Drawer */}
      <SideDrawer
        open={drawer === "rules" || drawer === "rule"}
        eyebrow="Automation"
        title="Category rules"
        onClose={closeToolDrawer}
        testId="category-rules-drawer"
      >
        {drawer === "rule" ? (
          <form
            onSubmit={async (event) => {
              event.preventDefault();
              await api.post("/api/category-rules", {
                match_text: ruleForm.match_text,
                match_type: ruleForm.match_type,
                category: ruleForm.category,
                direction: ruleForm.direction,
                priority: Number(ruleForm.priority) || 0,
              });
              setRuleForm(emptyRule);
              setDrawer("rules");
              await mutateRules();
              await mutateCategories();
            }}
          >
            <div className="zc-field">
              <label htmlFor="cr-text">Match text</label>
              <input
                id="cr-text"
                className="zc-input"
                required
                value={ruleForm.match_text}
                onChange={(e) => setRuleForm({ ...ruleForm, match_text: e.target.value })}
              />
            </div>
            <div className="zc-field">
              <label htmlFor="cr-type">Match type</label>
              <select
                id="cr-type"
                className="zc-sel"
                value={ruleForm.match_type}
                onChange={(e) => setRuleForm({ ...ruleForm, match_type: e.target.value })}
              >
                <option value="contains">contains</option>
                <option value="equals">equals</option>
                <option value="starts_with">starts with</option>
              </select>
            </div>
            <div className="zc-field">
              <label htmlFor="cr-cat">Category</label>
              <select
                id="cr-cat"
                className="zc-sel"
                required
                value={ruleForm.category}
                onChange={(e) => setRuleForm({ ...ruleForm, category: e.target.value })}
              >
                <option value="">Select…</option>
                {categories.map((item) => (
                  <option key={`rc-${item.id}`} value={item.name}>
                    {item.name}
                  </option>
                ))}
              </select>
            </div>
            <div className="zc-field">
              <label htmlFor="cr-dir">Direction</label>
              <select
                id="cr-dir"
                className="zc-sel"
                value={ruleForm.direction}
                onChange={(e) => setRuleForm({ ...ruleForm, direction: e.target.value })}
              >
                <option value="any">any</option>
                <option value="debit">debit</option>
                <option value="credit">credit</option>
              </select>
            </div>
            <div className="zc-tools">
              <button type="submit" className="zc-tact primary">
                Save rule
              </button>
              <button type="button" className="zc-tact" onClick={() => setDrawer("rules")}>
                Back
              </button>
            </div>
          </form>
        ) : (
          <>
            {rules.length === 0 ? (
              <p className="zc-note">No rules yet.</p>
            ) : (
              rules.map((rule) => (
                <div key={rule.id} className="zc-kv">
                  <div>
                    <b>
                      {rule.match_text}
                      {rule.enabled ? "" : " (paused)"}
                    </b>
                    <div className="zc-note" style={{ margin: "2px 0 0" }}>
                      → {rule.category}
                    </div>
                  </div>
                  <button
                    type="button"
                    className="zc-pill"
                    onClick={async () => {
                      await api.patch(`/api/category-rules/${rule.id}`, { enabled: !rule.enabled });
                      await mutateRules();
                    }}
                  >
                    {rule.enabled ? "Pause" : "Resume"}
                  </button>
                </div>
              ))
            )}
            <div className="zc-tools">
              <button type="button" className="zc-tact primary" onClick={() => setDrawer("rule")}>
                New rule
              </button>
            </div>
          </>
        )}
      </SideDrawer>

      {/* Start Month Drawer */}
      <SideDrawer
        open={drawer === "start-month"}
        eyebrow="Month Plan"
        title={planActionLabel}
        onClose={closeToolDrawer}
        testId="start-month-drawer"
      >
        {planAction === "budget-set" ? (
          <>
            <p className="zc-note" style={{ marginTop: 0, fontSize: 14 }}>
              This month&apos;s beginning budget is already set. At month end we review originally budgeted versus spent.
            </p>
            {beginningPlan.map((row) => (
              <div key={row.category} className="zc-kv">
                <span>{row.category}</span>
                <b className="zc-num">{formatMoney(row.originally_budgeted)}</b>
              </div>
            ))}
            <div className="zc-tools">
              <button type="button" className="zc-tact primary" onClick={closeToolDrawer}>
                Done
              </button>
            </div>
          </>
        ) : suggestingMonth ? (
          <p className="zc-note">Looking at last month…</p>
        ) : !monthSuggestion?.ok ? (
          <>
            <p className="zc-note" style={{ marginTop: 0, fontSize: 14 }}>
              This is your first month in NMR. Enter your original budget using New envelope or by editing any lane.
            </p>
            <div className="zc-tools">
              <button type="button" className="zc-tact primary" onClick={closeToolDrawer}>
                Got it
              </button>
            </div>
          </>
        ) : startMonthStep !== "review" ? (
          <>
            <p className="zc-note" style={{ marginTop: 0, fontSize: 14 }}>
              Copy last month&apos;s plan into {formatMonthName(month)}, or enter amounts directly on Envelopes.
            </p>
            <div className="zc-tools">
              <button type="button" className="zc-tact primary" onClick={() => setStartMonthStep("review")}>
                Copy last month
              </button>
              <button type="button" className="zc-tact" onClick={closeToolDrawer}>
                Enter manually
              </button>
            </div>
          </>
        ) : (
          <form onSubmit={confirmMonthPlan}>
            {monthSuggestion.reason ? <p className="zc-note">{monthSuggestion.reason}</p> : null}
            {monthSuggestion.plan.map((row) => (
              <div key={row.category} className="zc-kv">
                <div>
                  <b>{row.category}</b>
                  <div className="zc-note" style={{ margin: "2px 0 0" }}>
                    {citationLabel(row, monthSuggestion.evidence)}
                  </div>
                </div>
                <b className="zc-num">{formatMoney(row.assigned)}</b>
              </div>
            ))}
            <div className="zc-tools">
              <button type="submit" className="zc-tact primary" disabled={confirmingMonth}>
                {confirmingMonth ? "Confirming…" : "Confirm plan"}
              </button>
            </div>
          </form>
        )}
      </SideDrawer>
    </section>
  );
}

export default function BudgetPage() {
  return (
    <EnsureRunwayProvider>
      <BudgetScreenInner />
    </EnsureRunwayProvider>
  );
}
