import { useMemo, useState } from "react";
import useSWR from "swr";
import { plainApiDetail } from "../apiDetail.js";
import { canWriteLedger } from "../auth/roles.js";
import { suggestIncomeType } from "../incomeType.js";
import { useConnection } from "../offline/ConnectionContext.jsx";
import {
  dayOffset,
  formatIsoShort,
  formatIsoWeekday,
  formatWholeMoney,
} from "../runwayMath.js";
import api, { swrAuthFetcher } from "../utils/apiClient.js";
import { EnsureRunwayProvider, useRunway } from "../zeroChrome/RunwayContext.jsx";
import SideDrawer from "../zeroChrome/SideDrawer.jsx";

const EMPTY_SCHED = {
  payee: "",
  amount: "",
  direction: "out",
  cadence: "monthly",
  next_date: "",
  category: "",
  income_type: "",
};

export const TIMELINE_MIN_STOP_PX = 120;

export function formatTimelineDaySummary(items) {
  const sorted = [...items].sort(
    (a, b) => b.amt - a.amt || String(a.name).localeCompare(String(b.name)),
  );
  const primaryBill = sorted[0] || null;
  const primaryName = primaryBill?.name || "";
  const moreCount = Math.max(0, sorted.length - 1);
  const label = moreCount > 0 ? `${primaryName} + ${moreCount} more` : primaryName;
  const total = sorted.reduce((sum, bill) => sum + bill.amt, 0);
  const tooltip = sorted
    .map((bill) => `${bill.name} (${formatWholeMoney(bill.amt)})`)
    .join(" · ");
  return {
    items: sorted,
    primaryBill,
    primaryName,
    moreCount,
    label,
    total,
    tooltip,
  };
}

export function buildBillTimelineStops({
  bills = [],
  nextPayday = null,
  paydayDayIndex = null,
  previewPaidIds = new Set(),
}) {
  const byDay = new Map();
  for (const bill of bills) {
    const list = byDay.get(bill.day) || [];
    list.push(bill);
    byDay.set(bill.day, list);
  }
  const hasPayday = Boolean(
    nextPayday && paydayDayIndex != null && paydayDayIndex >= 0 && paydayDayIndex <= 30,
  );
  const sortedDays = [...byDay.keys()].sort((a, b) => a - b);
  const stops = sortedDays.map((day) => {
    const summary = formatTimelineDaySummary(byDay.get(day));
    const allPaid = summary.items.every((bill) => previewPaidIds.has(bill.id));
    return {
      kind: "bill",
      day,
      date: summary.items[0].date,
      ...summary,
      allPaid,
      isPayday: hasPayday && day === paydayDayIndex,
    };
  });

  if (hasPayday && !byDay.has(paydayDayIndex)) {
    stops.push({
      kind: "payday",
      day: paydayDayIndex,
      date: nextPayday,
      isPayday: true,
    });
    stops.sort((a, b) => a.day - b.day);
  }

  return { stops, hasPayday };
}

function BillsScreenInner() {
  const {
    account,
    today,
    runwayModel,
    projection,
    scheduled,
    previewPaidIds,
    togglePreviewPaid,
    showToast,
    refreshAll,
  } = useRunway();
  const { data: me } = useSWR("/api/auth/me", swrAuthFetcher);
  const { data: categoriesData } = useSWR("/api/categories", swrAuthFetcher);
  const { readOnly } = useConnection();
  const canWrite = canWriteLedger(me?.role) && !readOnly;
  const categories = categoriesData?.categories || [];

  const [inspectedBill, setInspectedBill] = useState(null);
  const [schedDrawer, setSchedDrawer] = useState(null); // "add" | template object
  const [schedForm, setSchedForm] = useState(EMPTY_SCHED);
  const [schedError, setSchedError] = useState("");
  const [savingSched, setSavingSched] = useState(false);
  const [confirmArchiveId, setConfirmArchiveId] = useState(null);

  const { nextPayday, paydayDayIndex, nextPaydayAmount, bills, prePaydayLow, floor, series } =
    runwayModel;

  // Bills inside next 30 days (BOTH recurring scheduled AND non-recurring planned outflows, NMR-UI-032)
  const bills30 = useMemo(
    () => bills.filter((b) => b.day != null && b.day >= 0 && b.day <= 30),
    [bills],
  );

  const preBills = useMemo(
    () =>
      bills.filter((b) => {
        if (b.date < today) return false;
        if (nextPayday) return b.date < nextPayday;
        return b.day <= 30;
      }),
    [bills, today, nextPayday],
  );

  const postBills = useMemo(
    () =>
      bills30.filter((b) => {
        if (!nextPayday) return false;
        return b.date >= nextPayday;
      }),
    [bills30, nextPayday],
  );

  const overdueRows = useMemo(
    () =>
      (projection?.overdue || []).filter(
        (row) => row && Number(row.amount) < 0 && row.status !== "cleared" && !row.posted_on,
      ),
    [projection?.overdue],
  );

  const sumUnpaid = (list) =>
    list.filter((b) => !previewPaidIds.has(b.id)).reduce((sum, b) => sum + b.amt, 0);

  // Chronological timeline stops (minimum-spaced, single horizontal baseline, lifted Payday)
  const { stops: timelineStops, hasPayday: hasPaydayInWindow } = useMemo(
    () =>
      buildBillTimelineStops({
        bills: bills30,
        nextPayday,
        paydayDayIndex,
        previewPaidIds,
      }),
    [bills30, nextPayday, paydayDayIndex, previewPaidIds],
  );

  const activeTemplates = useMemo(
    () => (scheduled || []).filter((t) => !t.archived_at),
    [scheduled],
  );

  function openAddSchedule() {
    setSchedForm({
      ...EMPTY_SCHED,
      next_date: today,
    });
    setSchedError("");
    setConfirmArchiveId(null);
    setSchedDrawer("add");
  }

  function openEditSchedule(template) {
    const amt = Number(template.amount);
    setSchedForm({
      payee: template.payee || "",
      amount: String(Math.abs(amt || 0)),
      direction: amt > 0 ? "in" : "out",
      cadence: template.cadence || "monthly",
      next_date: template.next_date || today,
      category: template.category || "",
      income_type: template.income_type || "",
    });
    setSchedError("");
    setConfirmArchiveId(null);
    setSchedDrawer(template);
  }

  async function saveSchedule(event) {
    event.preventDefault();
    if (!account || savingSched) return;
    const raw = Math.abs(Number(String(schedForm.amount).replace(/[$,\s]/g, "")));
    if (!Number.isFinite(raw) || raw <= 0) {
      setSchedError("Enter an amount greater than $0.");
      return;
    }
    const signed = schedForm.direction === "in" ? raw.toFixed(2) : (-raw).toFixed(2);
    setSavingSched(true);
    setSchedError("");
    try {
      const payload = {
        account_id: account.id,
        payee: schedForm.payee.trim(),
        amount: signed,
        cadence: schedForm.cadence,
        next_date: schedForm.next_date || today,
        category: schedForm.category || null,
      };
      if (schedForm.direction === "in" && schedForm.income_type) {
        payload.income_type = schedForm.income_type;
      }
      if (schedDrawer === "add") {
        await api.post("/api/scheduled", payload);
        showToast(`Added ${payload.payee} schedule`);
      } else {
        await api.patch(`/api/scheduled/${schedDrawer.id}`, payload);
        showToast(`Updated ${payload.payee} schedule`);
      }
      setSchedDrawer(null);
      await refreshAll();
    } catch (err) {
      setSchedError(plainApiDetail(err?.response?.data?.detail, "Could not save this schedule."));
    } finally {
      setSavingSched(false);
    }
  }

  async function toggleTemplateActive(template) {
    await api.patch(`/api/scheduled/${template.id}`, { active: !template.active });
    showToast(`${template.active ? "Paused" : "Resumed"} ${template.payee}`);
    await refreshAll();
  }

  async function archiveTemplate(template) {
    if (confirmArchiveId !== template.id) {
      setConfirmArchiveId(template.id);
      return;
    }
    await api.delete(`/api/scheduled/${template.id}`, { params: { confirm: true } });
    setConfirmArchiveId(null);
    setSchedDrawer(null);
    showToast(`Archived ${template.payee}`);
    await refreshAll();
  }

  async function skipBillOccurrence(bill) {
    if (!bill?.entryId) return;
    await api.post("/api/scheduled/occurrences/skip", { entry_id: bill.entryId });
    setInspectedBill(null);
    showToast(`Skipped ${bill.name} on ${formatIsoShort(bill.date)}`);
    await refreshAll();
  }

  const inspectedOnDay = inspectedBill
    ? series.find((p) => p.date === inspectedBill.date)
    : null;

  const inspectedSameDayBills = useMemo(() => {
    if (!inspectedBill) return [];
    return bills
      .filter((b) => b.date === inspectedBill.date)
      .sort((a, b) => b.amt - a.amt || String(a.name).localeCompare(String(b.name)));
  }, [bills, inspectedBill]);

  return (
    <section className="zc-screen" id="s-bills" data-testid="bills-page">
      <div className="zc-head-row">
        <div>
          <p className="zc-eyebrow">Scheduled Bills</p>
          <h2 className="zc-title">What&apos;s coming before payday</h2>
        </div>
        {canWrite && account ? (
          <button type="button" className="zc-tact primary" onClick={openAddSchedule}>
            + Add schedule
          </button>
        ) : null}
      </div>

      <p className="zc-lead">
        Bills laid out along the days ahead. Tap any bill to inspect it, preview marking it paid, or edit its schedule — the runway updates live.
      </p>

      <div className="zc-hud">
        <div className="zc-m">
          <div className="zc-k">Due before payday</div>
          <div className="zc-v zc-num" data-testid="bills-pre-total">
            {formatWholeMoney(sumUnpaid(preBills))}
          </div>
          <div className="zc-s">
            {preBills.filter((b) => !previewPaidIds.has(b.id)).length} bills
            {nextPayday ? ` before ${formatIsoShort(nextPayday)}` : ""}
          </div>
        </div>
        <div className="zc-m">
          <div className="zc-k">Due after payday</div>
          <div className="zc-v zc-num" data-testid="bills-post-total">
            {formatWholeMoney(sumUnpaid(postBills))}
          </div>
          <div className="zc-s">
            {postBills.filter((b) => !previewPaidIds.has(b.id)).length} bills through 30d
          </div>
        </div>
        <div className="zc-m">
          <div className="zc-k">Previewed as paid</div>
          <div className="zc-v zc-num zc-teal">{previewPaidIds.size}</div>
          <div className="zc-s">Preview only · nothing saved</div>
        </div>
      </div>

      {/* 30-day horizontal timeline */}
      {bills30.length > 0 && timelineStops.length > 0 ? (
        <div
          className={`zc-tl${hasPaydayInWindow ? " has-payday" : ""}`}
          id="billTimeline"
          data-testid="bills-timeline"
        >
          <div
            className="zc-tl-track"
            id="billNodes"
            data-testid="bills-timeline-track"
            style={{ minWidth: `${timelineStops.length * TIMELINE_MIN_STOP_PX}px` }}
          >
            <div className="zc-line" aria-hidden="true" />
            {timelineStops.map((stop) =>
              stop.kind === "payday" ? (
                <div
                  key={`payday-${stop.date}`}
                  className="zc-tl-stop zc-pay-stop"
                  data-testid="bills-timeline-payday"
                  data-stop-date={stop.date}
                >
                  <div className="zc-pay-lane">
                    <span className="zc-pay-badge">Payday {formatIsoShort(stop.date)}</span>
                  </div>
                  <span className="zc-pay-stem" aria-hidden="true" />
                  <span className="zc-dt" aria-hidden="true" />
                  <div className="zc-nd-row">
                    <span className="zc-pay-dot" aria-hidden="true" />
                  </div>
                  <span className="zc-bn zc-pay-sub zc-num">
                    {nextPaydayAmount > 0 ? `+${formatWholeMoney(nextPaydayAmount)}` : ""}
                  </span>
                  <span className="zc-ba" aria-hidden="true" />
                </div>
              ) : (
                <button
                  key={stop.date}
                  type="button"
                  className={`zc-tl-stop zc-billnode${stop.allPaid ? " paid" : ""}${stop.isPayday ? " is-payday" : ""}`}
                  data-testid={`timeline-node-${stop.date}`}
                  data-stop-date={stop.date}
                  title={stop.tooltip}
                  onClick={() => setInspectedBill(stop.primaryBill)}
                >
                  <div className="zc-pay-lane">
                    {stop.isPayday ? (
                      <span className="zc-pay-badge" data-testid="bills-timeline-payday">
                        Payday {formatIsoShort(stop.date)}
                      </span>
                    ) : null}
                  </div>
                  {stop.isPayday ? <span className="zc-pay-tick-top" aria-hidden="true" /> : null}
                  <span className="zc-dt" data-testid="timeline-node-date">
                    {formatIsoShort(stop.date)}
                  </span>
                  {stop.isPayday ? <span className="zc-pay-tick-bottom" aria-hidden="true" /> : null}
                  <div className="zc-nd-row">
                    <span className="zc-nd" />
                  </div>
                  <span className="zc-bn" data-testid="timeline-node-label">
                    {stop.moreCount > 0 ? (
                      <>
                        <span className="zc-bn-primary">{stop.primaryName}</span>{" "}
                        <span className="zc-bn-more">+ {stop.moreCount} more</span>
                      </>
                    ) : (
                      stop.primaryName
                    )}
                  </span>
                  <span className="zc-ba zc-num" data-testid="timeline-node-amount">
                    {formatWholeMoney(stop.total)}
                  </span>
                </button>
              ),
            )}
          </div>
        </div>
      ) : null}

      <div className="zc-billlist" id="billList">
        {overdueRows.length > 0 ? (
          <>
            <div className="zc-grp" data-testid="scheduled-group-past-due">
              Past due · still planned
            </div>
            {overdueRows.map((row, idx) => (
              <button
                key={row.id || `od-${idx}`}
                type="button"
                className="zc-brow"
                onClick={() =>
                  setInspectedBill({
                    id: `od-${row.id || idx}`,
                    entryId: row.id ?? null,
                    scheduledId: row.scheduled_id ?? null,
                    date: row.date,
                    day: dayOffset(today, row.date),
                    name: row.payee,
                    payee: row.payee,
                    amt: Math.abs(Number(row.amount)),
                    amount: Number(row.amount),
                    category: row.category || "",
                  })
                }
              >
                <span className="zc-num" style={{ color: "var(--muted)", fontWeight: 600 }}>
                  {formatIsoShort(row.date)}
                </span>
                <span style={{ fontWeight: 600 }}>{row.payee}</span>
                <span className="zc-tag2 overdue">Past due</span>
                <span className="zc-amt zc-num">
                  {formatWholeMoney(Math.abs(Number(row.amount)), 2)}
                </span>
              </button>
            ))}
          </>
        ) : null}

        <div className="zc-grp" data-testid="scheduled-group-due">
          Before payday{nextPayday ? ` · ${formatIsoShort(nextPayday)}` : ""}
        </div>
        {preBills.length > 0 ? (
          preBills.map((bill) => {
            const paid = previewPaidIds.has(bill.id);
            return (
              <button
                key={bill.id}
                type="button"
                className="zc-brow"
                onClick={() => setInspectedBill(bill)}
              >
                <span className="zc-num" style={{ color: "var(--muted)", fontWeight: 600 }}>
                  {formatIsoShort(bill.date)}
                </span>
                <span style={{ fontWeight: 600 }}>
                  {bill.name}
                  {paid ? (
                    <>
                      {" "}
                      · <span className="zc-teal">previewed paid</span>
                    </>
                  ) : null}
                  {bill.scheduledId == null ? (
                    <span className="zc-note" style={{ marginLeft: 8 }}>
                      planned
                    </span>
                  ) : null}
                </span>
                <span className={`zc-tag2 ${paid ? "paid" : "pre"}`}>
                  {paid ? "Paid (preview)" : "Before payday"}
                </span>
                <span className="zc-amt zc-num">{formatWholeMoney(bill.amt, 2)}</span>
              </button>
            );
          })
        ) : (
          <p className="zc-note">Nothing due before next payday.</p>
        )}

        <div className="zc-grp" data-testid="scheduled-group-later">
          After payday
        </div>
        {postBills.length > 0 ? (
          postBills.map((bill) => {
            const paid = previewPaidIds.has(bill.id);
            return (
              <button
                key={bill.id}
                type="button"
                className="zc-brow"
                onClick={() => setInspectedBill(bill)}
              >
                <span className="zc-num" style={{ color: "var(--muted)", fontWeight: 600 }}>
                  {formatIsoShort(bill.date)}
                </span>
                <span style={{ fontWeight: 600 }}>
                  {bill.name}
                  {paid ? (
                    <>
                      {" "}
                      · <span className="zc-teal">previewed paid</span>
                    </>
                  ) : null}
                </span>
                <span className={`zc-tag2 ${paid ? "paid" : ""}`}>
                  {paid ? "Paid (preview)" : "After payday"}
                </span>
                <span className="zc-amt zc-num">{formatWholeMoney(bill.amt, 2)}</span>
              </button>
            );
          })
        ) : (
          <p className="zc-note">No bills scheduled after payday in this 30-day window.</p>
        )}

        {activeTemplates.length > 0 ? (
          <>
            <div className="zc-grp">Recurring schedules · {activeTemplates.length}</div>
            {activeTemplates.map((template) => (
              <div key={template.id} className="zc-brow" style={{ cursor: "default" }}>
                <span className="zc-num" style={{ color: "var(--muted)", fontWeight: 600 }}>
                  {template.cadence === "every_2_weeks"
                    ? "Biweekly"
                    : template.cadence === "weekly"
                      ? "Weekly"
                      : "Monthly"}
                </span>
                <span style={{ fontWeight: 600 }}>
                  {template.payee}
                  {!template.active ? (
                    <span className="zc-note" style={{ marginLeft: 8 }}>
                      paused
                    </span>
                  ) : null}
                </span>
                <span style={{ justifySelf: "end", display: "flex", gap: 6 }}>
                  {canWrite ? (
                    <>
                      <button
                        type="button"
                        className="zc-pill"
                        onClick={() => openEditSchedule(template)}
                      >
                        Edit
                      </button>
                      <button
                        type="button"
                        className="zc-pill"
                        onClick={() => toggleTemplateActive(template)}
                      >
                        {template.active ? "Pause" : "Resume"}
                      </button>
                    </>
                  ) : null}
                </span>
                <span
                  className={`zc-amt zc-num${Number(template.amount) > 0 ? " zc-teal" : ""}`}
                >
                  {Number(template.amount) > 0 ? "+" : ""}
                  {formatWholeMoney(Math.abs(Number(template.amount)), 2)}
                </span>
              </div>
            ))}
          </>
        ) : null}
      </div>

      {/* Bill Inspector Side Drawer */}
      <SideDrawer
        open={Boolean(inspectedBill)}
        eyebrow="Bill Inspector"
        title={inspectedBill?.name || "Bill"}
        onClose={() => setInspectedBill(null)}
        testId="bills-inspector-drawer"
      >
        {inspectedBill ? (
          <>
            <div style={{ fontSize: 40, fontWeight: 650, letterSpacing: "-0.04em" }} className="zc-num">
              {formatWholeMoney(inspectedBill.amt, 2)}
            </div>
            <div className="zc-kv">
              <span>Due</span>
              <b>{formatIsoWeekday(inspectedBill.date)}</b>
            </div>
            <div className="zc-kv">
              <span>Timing</span>
              <b>
                {inspectedBill.date < today
                  ? "Past due"
                  : !nextPayday || inspectedBill.date < nextPayday
                    ? "Before payday"
                    : "After payday"}
              </b>
            </div>
            <div className="zc-kv">
              <span>Paid from</span>
              <b>{account?.name || "Checking"}</b>
            </div>
            <div className="zc-kv">
              <span>Category</span>
              <b>{inspectedBill.category || "Uncategorized"}</b>
            </div>
            {inspectedOnDay ? (
              <div className="zc-kv">
                <span>Projected balance that day</span>
                <b className={`zc-num${inspectedOnDay.bal < floor ? " zc-hib" : ""}`}>
                  {formatWholeMoney(inspectedOnDay.bal, 2)}
                </b>
              </div>
            ) : null}
            <div className="zc-toggle">
              <div>
                <b>Preview marking paid</b>
                <div className="zc-note" style={{ margin: "2px 0 0" }}>
                  Live-updates the runway. Nothing is saved.
                </div>
              </div>
              <button
                type="button"
                className="zc-sw"
                role="switch"
                aria-checked={previewPaidIds.has(inspectedBill.id)}
                aria-label="Preview marking paid"
                onClick={() => togglePreviewPaid(inspectedBill.id)}
              />
            </div>
            {prePaydayLow ? (
              <div className="zc-kv" style={{ marginTop: 14 }}>
                <span>Pre-payday low</span>
                <b className="zc-num">
                  {formatWholeMoney(prePaydayLow.bal)} on {formatIsoShort(prePaydayLow.date)}
                </b>
              </div>
            ) : null}
            {inspectedSameDayBills.length > 1 ? (
              <div className="zc-daybills" data-testid="inspector-same-day-bills">
                <div className="zc-dsec">
                  All bills due {formatIsoShort(inspectedBill.date)} ({inspectedSameDayBills.length})
                </div>
                {inspectedSameDayBills.map((item) => {
                  const isActive = item.id === inspectedBill.id;
                  const isPaid = previewPaidIds.has(item.id);
                  return (
                    <button
                      key={item.id}
                      type="button"
                      className={`zc-daybill-row${isActive ? " active" : ""}`}
                      aria-current={isActive ? "true" : undefined}
                      onClick={() => setInspectedBill(item)}
                    >
                      <span>
                        <strong>{item.name}</strong>
                        {isPaid ? <small className="zc-teal"> · previewed paid</small> : null}
                      </span>
                      <span className="zc-num">{formatWholeMoney(item.amt, 2)}</span>
                    </button>
                  );
                })}
              </div>
            ) : null}
            {canWrite ? (
              <div className="zc-tools">
                {inspectedBill.scheduledId ? (
                  <button
                    type="button"
                    className="zc-tact"
                    onClick={() => {
                      const tpl = activeTemplates.find((t) => t.id === inspectedBill.scheduledId);
                      setInspectedBill(null);
                      if (tpl) openEditSchedule(tpl);
                    }}
                  >
                    Edit schedule
                  </button>
                ) : null}
                {inspectedBill.entryId && inspectedBill.scheduledId ? (
                  <button
                    type="button"
                    className="zc-tact"
                    onClick={() => skipBillOccurrence(inspectedBill)}
                  >
                    Skip this occurrence
                  </button>
                ) : null}
              </div>
            ) : null}
          </>
        ) : null}
      </SideDrawer>

      {/* Add / Edit Schedule Side Drawer */}
      <SideDrawer
        open={Boolean(schedDrawer)}
        eyebrow="Recurring Schedule"
        title={schedDrawer === "add" ? "Add schedule" : `Edit ${schedDrawer?.payee || "schedule"}`}
        onClose={() => setSchedDrawer(null)}
        testId="schedule-edit-drawer"
      >
        <form onSubmit={saveSchedule}>
          <div className="zc-seg zc-wide" role="group" aria-label="Flow direction">
            <button
              type="button"
              aria-pressed={schedForm.direction === "out"}
              onClick={() => setSchedForm({ ...schedForm, direction: "out" })}
            >
              Bill / Outflow
            </button>
            <button
              type="button"
              aria-pressed={schedForm.direction === "in"}
              onClick={() => setSchedForm({ ...schedForm, direction: "in" })}
            >
              Paycheck / Inflow
            </button>
          </div>
          <div className="zc-field">
            <label htmlFor="sc-payee">Payee</label>
            <input
              id="sc-payee"
              className="zc-input"
              required
              value={schedForm.payee}
              onChange={(e) => setSchedForm({ ...schedForm, payee: e.target.value })}
            />
          </div>
          <div className="zc-field">
            <label htmlFor="sc-amount">Amount</label>
            <input
              id="sc-amount"
              className="zc-input"
              inputMode="decimal"
              required
              value={schedForm.amount}
              onChange={(e) => setSchedForm({ ...schedForm, amount: e.target.value })}
            />
          </div>
          <div className="zc-field">
            <label htmlFor="sc-cadence">Cadence</label>
            <select
              id="sc-cadence"
              className="zc-sel"
              value={schedForm.cadence}
              onChange={(e) => setSchedForm({ ...schedForm, cadence: e.target.value })}
            >
              <option value="monthly">Monthly</option>
              <option value="every_2_weeks">Every 2 weeks</option>
              <option value="weekly">Weekly</option>
            </select>
          </div>
          <div className="zc-field">
            <label htmlFor="sc-next">Next date</label>
            <input
              id="sc-next"
              type="date"
              className="zc-input"
              required
              value={schedForm.next_date}
              onChange={(e) => setSchedForm({ ...schedForm, next_date: e.target.value })}
            />
          </div>
          <div className="zc-field">
            <label htmlFor="sc-cat">Category</label>
            <select
              id="sc-cat"
              className="zc-sel"
              value={schedForm.category}
              onChange={(e) => setSchedForm({ ...schedForm, category: e.target.value })}
            >
              <option value="">Uncategorized</option>
              {categories.map((c) => (
                <option key={c.id} value={c.name}>
                  {c.name}
                </option>
              ))}
            </select>
          </div>
          {schedForm.direction === "in" ? (
            <div className="zc-field">
              <label htmlFor="sc-inctype">Income type</label>
              <select
                id="sc-inctype"
                className="zc-sel"
                value={
                  schedForm.income_type
                  || suggestIncomeType({
                    amount: schedForm.amount || "1",
                    payee: schedForm.payee,
                    category: schedForm.category,
                  })
                  || "other"
                }
                onChange={(e) => setSchedForm({ ...schedForm, income_type: e.target.value })}
              >
                <option value="payroll">Payroll (anchors payday)</option>
                <option value="bonus">Bonus (anchors payday)</option>
                <option value="shared_bill">Shared bill</option>
                <option value="transfer">Transfer</option>
                <option value="other">Other inflow</option>
              </select>
            </div>
          ) : null}
          {schedError ? (
            <p role="alert" className="zc-note zc-hib">
              {schedError}
            </p>
          ) : null}
          <div className="zc-tools">
            <button type="submit" className="zc-tact primary" disabled={savingSched}>
              {savingSched ? "Saving…" : "Save schedule"}
            </button>
            {schedDrawer && schedDrawer !== "add" ? (
              <button
                type="button"
                className="zc-tact"
                onClick={() => archiveTemplate(schedDrawer)}
              >
                {confirmArchiveId === schedDrawer.id ? "Confirm archive" : "Archive schedule"}
              </button>
            ) : null}
          </div>
        </form>
      </SideDrawer>
    </section>
  );
}

export default function BillsPage() {
  return (
    <EnsureRunwayProvider>
      <BillsScreenInner />
    </EnsureRunwayProvider>
  );
}
