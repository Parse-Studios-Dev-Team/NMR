import { useEffect, useState } from "react";
import useSWR from "swr";
import { formatMoney } from "../formatMoney.js";
import {
  dayNumberFromRatio,
  cashFloorLabel,
  emergencyFloorLabel,
  floorAroundStep,
  floorPercents,
  floorStaysLine,
  formatMonthDay,
  formatPolicyDollars,
  formatTransferWhen,
  isoFromDay,
  labelContradictsStep,
  monthBounds,
  openingRowCopy,
  projectedAxisVisibility,
  projectedFloorTitle,
  datedFloorSteps,
  stepEffectLine,
  sweepLine,
  sweepThresholdCaption,
  timingCopy,
  trackDays,
  transferReason,
} from "../floor.js";
import { CarryInIcon, LockIcon } from "../icons.jsx";
import SpendingBudgetCard from "./SpendingBudgetCard.jsx";
import api, { swrAuthFetcher } from "../utils/apiClient.js";

function ChangedTag() {
  return <span className="nmr-floor-tag">Changed</span>;
}

function DayTrack({ month, value, anchorDate, ghostDate, onChange, onInteract, disabled }) {
  const bounds = monthBounds(month);
  const anchor = ghostDate || anchorDate || value;
  const days = trackDays(month, anchor, value);
  const day = Number(String(value || "").slice(-2)) || 1;
  const span = Math.max(days.length - 1, 1);

  function leftOf(dayNumber) {
    const index = days.findIndex((item) => item.day === dayNumber);
    if (index < 0) {
      return null;
    }
    return (index / span) * 100;
  }

  function choose(clientX, track) {
    if (disabled) {
      return;
    }
    const rect = track.getBoundingClientRect();
    const ratio = rect.width ? (clientX - rect.left) / rect.width : 0;
    const index = dayNumberFromRatio(ratio, days.length) - 1;
    const next = days[Math.min(days.length - 1, Math.max(0, index))];
    onInteract?.();
    onChange(next.iso);
  }

  function nudge(delta) {
    if (disabled) {
      return;
    }
    onInteract?.();
    onChange(isoFromDay(month, day + delta));
  }

  const valueLeft = leftOf(day);
  const originDay = ghostDate
    ? Number(String(ghostDate).slice(-2))
    : value && anchorDate && value !== anchorDate
      ? Number(String(anchorDate).slice(-2))
      : null;
  const originLeft = originDay ? leftOf(originDay) : null;
  const band = valueLeft != null && originLeft != null && valueLeft !== originLeft
    ? { left: Math.min(valueLeft, originLeft), width: Math.abs(valueLeft - originLeft) }
    : null;

  return (
    <div
      className="nmr-day-track"
      role="slider"
      aria-label="Transfer Date"
      aria-valuemin={1}
      aria-valuemax={bounds.count}
      aria-valuenow={day}
      aria-valuetext={formatTransferWhen(value)}
      tabIndex={disabled ? -1 : 0}
      onPointerDown={(event) => {
        if (disabled) {
          return;
        }
        event.currentTarget.setPointerCapture(event.pointerId);
        choose(event.clientX, event.currentTarget);
      }}
      onPointerMove={(event) => {
        if (disabled || !event.currentTarget.hasPointerCapture(event.pointerId)) {
          return;
        }
        choose(event.clientX, event.currentTarget);
      }}
      onKeyDown={(event) => {
        if (event.key === "ArrowRight" || event.key === "ArrowUp") {
          event.preventDefault();
          nudge(1);
        }
        if (event.key === "ArrowLeft" || event.key === "ArrowDown") {
          event.preventDefault();
          nudge(-1);
        }
      }}
    >
      <div className="nmr-day-line" />
      {band ? (
        <span className="nmr-day-band" data-testid="floor-date-band" style={{ left: `${band.left}%`, width: `${band.width}%` }} />
      ) : null}
      {days.map((item) => (
        <span key={item.iso} className="nmr-day-mark" style={{ left: `${leftOf(item.day)}%` }}>
          <span className="nmr-day-tick" />
          <span
            className={`nmr-day-caption${item.iso === value ? " is-bold" : ""}`}
            data-testid={`day-caption-${item.iso}`}
          >
            <span className="nmr-day-num">{item.day}</span>
            <span className="nmr-day-dow">{item.weekday}</span>
          </span>
        </span>
      ))}
      {ghostDate && leftOf(Number(String(ghostDate).slice(-2))) != null ? (
        <span
          className="nmr-day-ghost"
          data-testid="floor-ghost"
          style={{ left: `${leftOf(Number(String(ghostDate).slice(-2)))}%` }}
        />
      ) : null}
      {valueLeft != null ? <span className="nmr-day-handle" style={{ left: `${valueLeft}%` }} /> : null}
    </div>
  );
}

function ProjectedFloor({ points, ghostDate, stepDate, changed, scaleMax }) {
  if (!points?.length) {
    return null;
  }
  const width = 360;
  const height = 140;
  const plotLeft = 54;
  const plotRight = width - 10;
  const plotTop = 16;
  const plotBottom = 84;
  const values = points.map((point) => Number(point.floor));
  const max = Math.max(Number(scaleMax) || 0, ...values, 1);
  const low = Math.min(...values);
  const high = Math.max(...values);
  const xFor = (index) => plotLeft + (index / Math.max(points.length - 1, 1)) * (plotRight - plotLeft);
  const yFor = (value) => plotBottom - (value / max) * (plotBottom - plotTop);
  const line = points.map((point, index) => `${xFor(index)},${yFor(Number(point.floor))}`).join(" ");
  const indexOf = (iso) => (iso ? points.findIndex((point) => point.date === iso) : -1);
  const ghostIndex = indexOf(ghostDate);
  const stepIndex = indexOf(stepDate);
  const axis = projectedAxisVisibility({
    pointCount: points.length,
    stepIndex,
    plotLeft,
    plotRight,
  });
  const xGhost = ghostIndex >= 0 ? xFor(ghostIndex) : null;
  const xStep = stepIndex >= 0 ? xFor(stepIndex) : null;
  const showGhost = xGhost != null && xStep != null && ghostIndex !== stepIndex && high !== low;
  const spanLeft = showGhost ? Math.min(xGhost, xStep) : null;
  const spanWidth = showGhost ? Math.abs(xStep - xGhost) : 0;
  return (
    <div className={`nmr-floor-panel${changed ? " is-changed" : ""}`} data-testid="projected-floor">
      {changed ? <ChangedTag /> : null}
      <div className="nmr-floor-spark-head">
        <span className="nmr-floor-cat" data-testid="projected-floor-title">
          {projectedFloorTitle(points[points.length - 1].floor)}
        </span>
        {changed ? <span className="nmr-floor-meta">Step Moved</span> : null}
      </div>
      <svg className="nmr-floor-spark" viewBox={`0 0 ${width} ${height}`} role="img" aria-label="Projected Floor">
        {showGhost ? (
          <rect
            data-testid="floor-chart-span"
            x={spanLeft}
            y={plotTop}
            width={Math.max(spanWidth, 1)}
            height={plotBottom - plotTop}
            fill="var(--nmr-floor-span)"
          />
        ) : null}
        <polyline fill="none" stroke="currentColor" strokeWidth="2.5" points={line} />
        {showGhost ? (
          <g data-testid="floor-ghost-step" fill="none" stroke="currentColor" strokeWidth="2" strokeDasharray="4 3">
            <line x1={xGhost} x2={xGhost} y1={yFor(low)} y2={yFor(high)} />
            <line x1={xGhost} x2={xStep} y1={yFor(high)} y2={yFor(high)} />
          </g>
        ) : null}
        <text className="nmr-floor-ylab" data-testid="floor-y-start" x="0" y={yFor(low)}>
          {formatPolicyDollars(low)}
        </text>
        {high !== low ? (
          <text className="nmr-floor-ylab" data-testid="floor-y-step" x="0" y={yFor(high)}>
            {formatPolicyDollars(high)}
          </text>
        ) : null}
        {axis.showStart ? (
          <text data-testid="axis-start" x={plotLeft} y={height - 6} textAnchor="start">
            {formatMonthDay(points[0].date)}
          </text>
        ) : null}
        {axis.showEnd ? (
          <text data-testid="axis-end" x={plotRight} y={height - 6} textAnchor="end">
            {formatMonthDay(points[points.length - 1].date)}
          </text>
        ) : null}
        {showGhost ? (
          <text className="is-struck" data-testid="axis-old" x={xGhost} y={plotBottom + 22} textAnchor="middle">
            {formatMonthDay(ghostDate)}
          </text>
        ) : null}
        {xStep != null ? (
          <text
            className="is-bold"
            data-testid="axis-new"
            x={axis.showEnd ? xStep : plotRight}
            y={height - 6}
            textAnchor={axis.showEnd ? "middle" : "end"}
          >
            {formatMonthDay(stepDate)}
          </text>
        ) : null}
      </svg>
    </div>
  );
}

export default function FloorPair({
  accountId,
  month,
  envelopes,
  canWrite,
  showFloor = true,
  showSpending = true,
  readyToAssign = null,
  showSendToSavings = false,
  onSendToSavings,
}) {
  const query = showFloor && accountId && month ? `/api/floor?account_id=${accountId}&month=${month}` : null;
  const { data, error, mutate } = useSWR(query, swrAuthFetcher);
  const [selectedId, setSelectedId] = useState(null);
  const [draftDate, setDraftDate] = useState("");
  const [note, setNote] = useState("");
  const [adjusting, setAdjusting] = useState(false);
  const [changed, setChanged] = useState(false);
  const [ghostDate, setGhostDate] = useState(null);
  const [scheduling, setScheduling] = useState(false);
  const [form, setForm] = useState({ amount: "", label: "", payee: "", scheduled_on: "" });
  const [saving, setSaving] = useState(false);
  const [formError, setFormError] = useState("");

  const transfers = data?.transfers || [];
  const selected = transfers.find((row) => row.id === selectedId) || transfers.find((row) => row.status === "scheduled") || null;

  const selectedRowId = selected?.id ?? null;
  const selectedOn = selected?.scheduled_on ?? null;
  useEffect(() => {
    if (selectedRowId == null) {
      return;
    }
    setSelectedId(selectedRowId);
    setDraftDate(selectedOn);
  }, [selectedRowId, selectedOn]);

  async function saveDate(event) {
    event.preventDefault();
    if (!selected || !canWrite || saving) {
      return;
    }
    setSaving(true);
    setFormError("");
    try {
      const response = await api.patch(`/api/floor/transfers/${selected.id}`, {
        scheduled_on: draftDate,
        note: note.trim() || null,
      }, { params: { month } });
      const move = response.data.move;
      if (move && move.old_date !== move.new_date) {
        setGhostDate(move.old_date);
        setChanged(true);
      }
      setAdjusting(false);
      setNote("");
      await mutate(response.data, { revalidate: false });
    } catch (saveError) {
      setFormError(saveError.response?.data?.detail || "Could not save the date");
    } finally {
      setSaving(false);
    }
  }

  async function scheduleTransfer(event) {
    event.preventDefault();
    if (!canWrite || saving) {
      return;
    }
    setSaving(true);
    setFormError("");
    try {
      const response = await api.post("/api/floor/transfers", {
        account_id: accountId,
        amount: form.amount,
        scheduled_on: form.scheduled_on || `${month}-01`,
        label: form.label,
        payee: form.payee,
      });
      setScheduling(false);
      setForm({ amount: "", label: "", payee: "", scheduled_on: "" });
      await mutate(response.data, { revalidate: false });
    } catch (saveError) {
      setFormError(saveError.response?.data?.detail || "Could not schedule the transfer");
    } finally {
      setSaving(false);
    }
  }

  const policy = data?.policy;
  const markerAmount = policy?.cash_floor ?? policy?.emergency_floor;
  const percents = floorPercents(data?.balance, markerAmount, policy?.checking_threshold);
  const bounds = monthBounds(month);
  const editable = canWrite && selected && selected.status === "scheduled";
  const reminder = data && policy ? sweepLine(data.sweep_reminder, policy.checking_threshold) : null;
  const monthOpening = data?.projection?.[0]?.floor ?? data?.opening?.month_amount ?? data?.balance;
  const monthEnding = data?.projection?.length
    ? data.projection[data.projection.length - 1].floor
    : (data?.month_ending ?? data?.balance);
  const opening = openingRowCopy(data?.opening, month, monthOpening);
  const single = Number(showSpending) + Number(showFloor) < 2;

  return (
    <section className={`nmr-floor-grid${single ? " is-single" : ""}`} data-testid="floor-pair">
      {showSpending ? (
        <SpendingBudgetCard
          envelopes={envelopes}
          readyToAssign={readyToAssign}
          showSendToSavings={showSendToSavings}
          onSendToSavings={onSendToSavings}
          changed={changed}
        />
      ) : null}

      {showFloor ? (
      <article className="nmr-floor-card" data-testid="floor-box">
        <p className="nmr-floor-eyebrow">Box 2 · Floor</p>
        <h2 className="nmr-floor-title">Cash Floor</h2>
        <p className="nmr-floor-lock">
          <LockIcon />
          Scheduled In Only · Never Withdrawn
        </p>
        {error ? <p className="nmr-floor-sub">Could not load Floor.</p> : null}
        {data ? (
          <>
            <div className="nmr-floor-panel">
              <div className="nmr-floor-bal-top">
                <span className="nmr-floor-cat">Floor</span>
                <span className="nmr-floor-money" data-testid="floor-balance" style={{ fontSize: 28 }}>
                  {formatMoney(data.balance)}
                </span>
              </div>
              <p className="nmr-floor-sub" data-testid="sweep-threshold">
                {sweepThresholdCaption(policy.checking_threshold)}
              </p>
              <div className="nmr-floor-scale">
                <div className="nmr-floor-scale-track">
                  <i className="nmr-floor-scale-fill" style={{ width: `${percents.fill}%` }} />
                  <span className="nmr-floor-marker" style={{ left: `${percents.marker}%` }}>
                    <span data-testid="emergency-floor-marker">
                      {policy?.cash_floor != null
                        ? cashFloorLabel(policy.cash_floor)
                        : emergencyFloorLabel(policy.emergency_floor)}
                    </span>
                  </span>
                </div>
                <div className="nmr-floor-scale-labels">
                  <span>$0</span>
                  <span data-testid="floor-scale-end">{`Sweep ${formatPolicyDollars(policy.checking_threshold)}`}</span>
                </div>
              </div>
              {reminder ? (
                <p className="nmr-floor-sweep" data-testid="sweep-reminder">
                  {reminder}
                </p>
              ) : null}
            </div>

            {opening ? (
              <div className="nmr-floor-opening" data-testid="floor-opening">
                <CarryInIcon />
                <div>
                  <p className="nmr-floor-opening-title">{opening.title}</p>
                  {opening.detail ? <p className="nmr-floor-opening-sub">{opening.detail}</p> : null}
                </div>
                <span className="nmr-opening-tag">{opening.tag}</span>
              </div>
            ) : null}
            {transfers.length === 0 ? (
              <p className="nmr-floor-empty" data-testid="floor-empty">
                {`No transfer this month. ${floorStaysLine(monthEnding)}`}
              </p>
            ) : null}
            {datedFloorSteps(transfers, data.projection).map((transfer) => {
              const copy = timingCopy(transfer.timing);
              const active = selected?.id === transfer.id;
              const showChanged = changed && ghostDate && active;
              const around = floorAroundStep(data.projection, transfer.scheduled_on, transfer.amount);
              const showLabel = transferReason(transfer.label)
                && !labelContradictsStep(transfer.label, transfer.amount, around.before, around.after);
              return (
                <div
                  key={transfer.id}
                  className={`nmr-floor-panel${showChanged ? " is-changed" : ""}`}
                  data-testid="floor-transfer"
                >
                  {showChanged ? <ChangedTag /> : null}
                  <button
                    type="button"
                    className="nmr-floor-xfer-top"
                    onClick={() => setSelectedId(transfer.id)}
                    style={{ width: "100%", border: 0, background: "transparent", color: "inherit", textAlign: "left", padding: 0, cursor: "pointer" }}
                  >
                    <span className="nmr-floor-xfer-title">
                      <span data-testid="floor-step-effect">
                        {stepEffectLine(transfer.amount, around.before, around.after, transfer.scheduled_on)}
                      </span>
                      {showLabel ? (
                        <span className="nmr-floor-reason">{transferReason(transfer.label)}</span>
                      ) : null}
                    </span>
                    <span className="nmr-floor-pill">{copy.pill}</span>
                  </button>
                  {copy.waiting ? <p className="nmr-floor-waiting">{copy.waiting}</p> : null}
                  {active && transfer.status === "scheduled" ? (
                    <form onSubmit={saveDate}>
                      <DayTrack
                        month={month}
                        value={draftDate || transfer.scheduled_on}
                        anchorDate={transfer.scheduled_on}
                        ghostDate={showChanged ? ghostDate : null}
                        onChange={setDraftDate}
                        onInteract={() => setAdjusting(true)}
                        disabled={!editable}
                      />
                      {editable && !adjusting ? (
                        <button type="button" className="nmr-floor-adjust" onClick={() => setAdjusting(true)}>
                          Adjust Date
                        </button>
                      ) : null}
                      {editable && adjusting ? (
                        <>
                          <label className="nmr-floor-date">
                            Date
                            <input
                              type="date"
                              data-testid="transfer-date"
                              min={bounds.min}
                              max={bounds.max}
                              value={draftDate || transfer.scheduled_on}
                              onChange={(event) => setDraftDate(event.target.value)}
                            />
                          </label>
                          <label className="nmr-floor-note">
                            Note
                            <input
                              value={note}
                              onChange={(event) => setNote(event.target.value)}
                              placeholder="Paycheck late, transfer moved"
                            />
                          </label>
                          <button className="nmr-floor-save" type="submit" disabled={saving}>
                            Save Date
                          </button>
                        </>
                      ) : null}
                    </form>
                  ) : null}
                </div>
              );
            })}

            <ProjectedFloor
              points={data.projection}
              ghostDate={changed ? ghostDate : null}
              stepDate={selected?.scheduled_on}
              changed={changed}
              scaleMax={policy.checking_threshold}
            />

            {canWrite ? (
              scheduling ? (
                <form className="nmr-floor-form" onSubmit={scheduleTransfer}>
                  <label className="nmr-floor-field">
                    Amount
                    <input
                      inputMode="decimal"
                      value={form.amount}
                      onChange={(event) => setForm({ ...form, amount: event.target.value })}
                      required
                    />
                  </label>
                  <label className="nmr-floor-field">
                    Reason
                    <input
                      value={form.label}
                      onChange={(event) => setForm({ ...form, label: event.target.value })}
                      required
                    />
                  </label>
                  <label className="nmr-floor-field">
                    Bank Payee
                    <input
                      value={form.payee}
                      onChange={(event) => setForm({ ...form, payee: event.target.value })}
                      required
                    />
                  </label>
                  <label className="nmr-floor-date">
                    Date
                    <input
                      type="date"
                      min={bounds.min}
                      max={bounds.max}
                      value={form.scheduled_on || bounds.min}
                      onChange={(event) => setForm({ ...form, scheduled_on: event.target.value })}
                      required
                    />
                  </label>
                  <button className="nmr-floor-save" type="submit" disabled={saving}>
                    Schedule Transfer
                  </button>
                </form>
              ) : (
                <button type="button" className="nmr-floor-schedule" onClick={() => setScheduling(true)}>
                  Schedule Transfer
                </button>
              )
            ) : null}
            {formError ? <p className="nmr-floor-waiting">{formError}</p> : null}
          </>
        ) : null}
      </article>
      ) : null}
    </section>
  );
}
