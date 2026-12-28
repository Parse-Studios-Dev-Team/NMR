import { useEffect, useMemo, useState } from "react";
import {
  formatExactMoney,
  formatIsoShort,
  formatIsoWeekday,
  formatWholeMoney,
  wiScenarioKey,
} from "../runwayMath.js";
import {
  formatWhatIfLabel,
  formatWhatIfSigned,
  useRunway,
  verdictSentence,
} from "./RunwayContext.jsx";
import SideDrawer from "./SideDrawer.jsx";

const WI_TABS = [
  ["purchase", "Make a Purchase"],
  ["transfer", "Transfer Money"],
  ["income", "Add Extra Income"],
  ["bill", "Move a Bill"],
  ["debt", "Extra Debt Payment"],
];

const GENERIC_PLACES = ["Groceries", "Dining", "Shopping", "Home", "Travel", "Auto"];
const GENERIC_INCOME_KINDS = ["Side payment", "Refund", "Shared bill", "Bonus"];

function AmountFader({ id, value, max, onChange }) {
  const pct = max > 0 ? Math.min(100, Math.max(0, (value / max) * 100)) : 0;
  const setClamped = (raw) => {
    const next = Math.max(0, Math.min(max, Math.round(Number(raw) || 0)));
    onChange(next);
  };
  return (
    <div className="zc-fader">
      <div className="zc-row">
        <span>Amount</span>
        <b className="zc-num">{formatWholeMoney(value)}</b>
      </div>
      <input
        type="range"
        id={id}
        min="0"
        max={max}
        step="10"
        value={value}
        style={{ "--p": `${pct}%` }}
        aria-label="What-If amount"
        onChange={(event) => setClamped(event.target.value)}
      />
      <div className="zc-amtin">
        <label htmlFor={`${id}Num`}>Or type it</label>
        <input
          type="number"
          id={`${id}Num`}
          min="0"
          max={max}
          step="5"
          value={value}
          inputMode="decimal"
          onChange={(event) => setClamped(event.target.value)}
        />
      </div>
    </div>
  );
}

export default function WhatIfDrawer({ open, onClose }) {
  const {
    runwayModel,
    debts,
    whatIfScenarios,
    addWhatIf,
    removeWhatIf,
    resetWhatIf,
    setWhatIfDraft,
    committedKey,
    setCommittedKey,
    previewPaidIds,
    showToast,
  } = useRunway();

  const [tab, setTab] = useState("purchase");
  const upcomingBills = useMemo(
    () =>
      runwayModel.bills.filter(
        (b) => b.day > 0 && b.day <= Math.max(30, runwayModel.horizonDays) && !previewPaidIds.has(b.id),
      ),
    [runwayModel.bills, runwayModel.horizonDays, previewPaidIds],
  );
  const debtNames = useMemo(() => {
    const active = (debts || [])
      .filter((d) => d.status !== "paused" && d.status !== "paid_off")
      .map((d) => d.name);
    return active.length > 0 ? active : ["Credit Card", "Auto Loan", "Student Loan"];
  }, [debts]);

  const [form, setForm] = useState({
    purchase: { amt: 150, day: 0, who: GENERIC_PLACES[0] },
    transfer: { amt: 200, day: 0, dir: "toSavings" },
    income: { amt: 250, day: 3, label: GENERIC_INCOME_KINDS[0] },
    bill: { billId: "", mode: "shift", shift: 3 },
    debt: { amt: 100, day: 2, who: debtNames[0] },
  });

  const activeBillId = form.bill.billId && upcomingBills.some((b) => b.id === form.bill.billId)
    ? form.bill.billId
    : upcomingBills[0]?.id || "";

  const activeDebtName = debtNames.includes(form.debt.who) ? form.debt.who : debtNames[0];

  const maxDay = Math.max(1, Math.min(runwayModel.paydayDayIndex || 14, runwayModel.horizonDays));

  const draft = useMemo(() => {
    if (!open) {
      return null;
    }
    const id = "draft";
    if (tab === "purchase") {
      return form.purchase.amt > 0
        ? { id, type: "purchase", amt: form.purchase.amt, day: Math.min(form.purchase.day, maxDay), who: form.purchase.who }
        : null;
    }
    if (tab === "transfer") {
      return form.transfer.amt > 0
        ? { id, type: "transfer", amt: form.transfer.amt, day: Math.min(form.transfer.day, maxDay), dir: form.transfer.dir }
        : null;
    }
    if (tab === "income") {
      return form.income.amt > 0
        ? { id, type: "income", amt: form.income.amt, day: Math.min(form.income.day, maxDay), label: form.income.label }
        : null;
    }
    if (tab === "debt") {
      return form.debt.amt > 0
        ? { id, type: "debt", amt: form.debt.amt, day: Math.min(form.debt.day, maxDay), who: activeDebtName }
        : null;
    }
    if (tab === "bill") {
      if (!activeBillId) {
        return null;
      }
      if (form.bill.mode === "shift" && form.bill.shift === 0) {
        return null;
      }
      const bill = upcomingBills.find((b) => b.id === activeBillId);
      return {
        id,
        type: "bill",
        billId: activeBillId,
        billName: bill?.name || "Bill",
        mode: form.bill.mode,
        shift: form.bill.shift,
      };
    }
    return null;
  }, [open, tab, form, maxDay, activeBillId, activeDebtName, upcomingBills]);

  useEffect(() => {
    if (!open) {
      setWhatIfDraft(null);
      return;
    }
    const key = draft ? wiScenarioKey(draft) : "";
    setWhatIfDraft(draft && key !== committedKey ? draft : null);
  }, [open, draft, committedKey, setWhatIfDraft]);

  const dayOptions = useMemo(() => {
    const out = [];
    for (let d = 0; d < maxDay; d += 1) {
      const iso = runwayModel.series[d]?.date;
      const label = d === 0 ? "Today" : d === 1 ? "Tomorrow" : `${formatIsoWeekday(iso)} · Day ${d}`;
      out.push({ value: d, label });
    }
    return out;
  }, [maxDay, runwayModel.series]);

  const { prePaydayLow: low, baselinePrePaydayLow: baseLow, floor } = runwayModel;
  const isDraftPreviewing = Boolean(draft && wiScenarioKey(draft) !== committedKey);

  function handleAdd() {
    if (!draft) {
      showToast(tab === "bill" ? "Pick a shift other than 0 days" : "Choose an amount above $0");
      return;
    }
    addWhatIf(draft);
  }

  return (
    <SideDrawer
      open={open}
      eyebrow="What-If Simulator"
      title="What if you…"
      onClose={onClose}
      testId="whatif-drawer"
    >
      <p className="zc-lead" style={{ marginTop: 0, fontSize: 14.5 }}>
        Try things you might do and watch the runway wave bend. Stack as many as you like. Nothing here is saved.
      </p>

      <div className="zc-witabs" role="tablist" aria-label="What-If actions">
        {WI_TABS.map(([id, label]) => (
          <button
            key={id}
            type="button"
            role="tab"
            aria-selected={tab === id}
            onClick={() => {
              setTab(id);
              setCommittedKey(null);
            }}
          >
            {label}
          </button>
        ))}
      </div>

      <div className="zc-wiform">
        {tab === "purchase" ? (
          <>
            <AmountFader
              id="wp"
              value={form.purchase.amt}
              max={1000}
              onChange={(amt) => setForm((f) => ({ ...f, purchase: { ...f.purchase, amt } }))}
            />
            <div className="zc-dsec">Where</div>
            <div className="zc-chips">
              {GENERIC_PLACES.map((place) => (
                <button
                  key={place}
                  type="button"
                  className="zc-chip"
                  aria-pressed={form.purchase.who === place}
                  onClick={() => setForm((f) => ({ ...f, purchase: { ...f.purchase, who: place } }))}
                >
                  {place}
                </button>
              ))}
            </div>
            <div className="zc-dsec">When</div>
            <select
              className="zc-sel"
              aria-label="Purchase day"
              value={Math.min(form.purchase.day, Math.max(0, maxDay - 1))}
              onChange={(e) => setForm((f) => ({ ...f, purchase: { ...f.purchase, day: Number(e.target.value) } }))}
            >
              {dayOptions.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </>
        ) : null}

        {tab === "transfer" ? (
          <>
            <div className="zc-seg zc-wide" role="group" aria-label="Transfer direction">
              <button
                type="button"
                aria-pressed={form.transfer.dir === "toSavings"}
                onClick={() => setForm((f) => ({ ...f, transfer: { ...f.transfer, dir: "toSavings" } }))}
              >
                Checking → Savings
              </button>
              <button
                type="button"
                aria-pressed={form.transfer.dir === "toChecking"}
                onClick={() => setForm((f) => ({ ...f, transfer: { ...f.transfer, dir: "toChecking" } }))}
              >
                Savings → Checking
              </button>
            </div>
            <p className="zc-note">
              {form.transfer.dir === "toSavings"
                ? "Moving extra into savings tests how much cushion you really have."
                : "Pulling from savings can rescue a dip before payday."}
            </p>
            <AmountFader
              id="wt"
              value={form.transfer.amt}
              max={2000}
              onChange={(amt) => setForm((f) => ({ ...f, transfer: { ...f.transfer, amt } }))}
            />
            <div className="zc-dsec">When</div>
            <select
              className="zc-sel"
              aria-label="Transfer day"
              value={Math.min(form.transfer.day, Math.max(0, maxDay - 1))}
              onChange={(e) => setForm((f) => ({ ...f, transfer: { ...f.transfer, day: Number(e.target.value) } }))}
            >
              {dayOptions.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </>
        ) : null}

        {tab === "income" ? (
          <>
            <AmountFader
              id="wn"
              value={form.income.amt}
              max={2000}
              onChange={(amt) => setForm((f) => ({ ...f, income: { ...f.income, amt } }))}
            />
            <div className="zc-dsec">What kind</div>
            <div className="zc-chips">
              {GENERIC_INCOME_KINDS.map((kind) => (
                <button
                  key={kind}
                  type="button"
                  className="zc-chip"
                  aria-pressed={form.income.label === kind}
                  onClick={() => setForm((f) => ({ ...f, income: { ...f.income, label: kind } }))}
                >
                  {kind}
                </button>
              ))}
            </div>
            <div className="zc-dsec">Arrives</div>
            <select
              className="zc-sel"
              aria-label="Income day"
              value={Math.min(form.income.day, Math.max(0, maxDay - 1))}
              onChange={(e) => setForm((f) => ({ ...f, income: { ...f.income, day: Number(e.target.value) } }))}
            >
              {dayOptions.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </>
        ) : null}

        {tab === "bill" ? (
          upcomingBills.length > 0 ? (
            <>
              <div className="zc-dsec">Which bill</div>
              <select
                className="zc-sel"
                aria-label="Bill to move"
                value={activeBillId}
                onChange={(e) => setForm((f) => ({ ...f, bill: { ...f.bill, billId: e.target.value } }))}
              >
                {upcomingBills.map((b) => (
                  <option key={b.id} value={b.id}>
                    {b.name} · {formatWholeMoney(b.amt, 2)} · due {formatIsoShort(b.date)}
                  </option>
                ))}
              </select>
              <div className="zc-dsec">What to test</div>
              <div className="zc-seg zc-wide" role="group" aria-label="Bill change">
                <button
                  type="button"
                  aria-pressed={form.bill.mode === "shift"}
                  onClick={() => setForm((f) => ({ ...f, bill: { ...f.bill, mode: "shift" } }))}
                >
                  Shift due date
                </button>
                <button
                  type="button"
                  aria-pressed={form.bill.mode === "early"}
                  onClick={() => setForm((f) => ({ ...f, bill: { ...f.bill, mode: "early" } }))}
                >
                  Pay it early (today)
                </button>
              </div>
              {form.bill.mode === "shift" ? (
                <>
                  <div className="zc-fader" style={{ marginTop: 14 }}>
                    <div className="zc-row">
                      <span>Shift by</span>
                      <b className="zc-num">
                        {form.bill.shift > 0 ? `+${form.bill.shift}` : form.bill.shift} days
                      </b>
                    </div>
                    <input
                      type="range"
                      min="-5"
                      max="7"
                      step="1"
                      value={form.bill.shift}
                      style={{ "--p": `${((form.bill.shift + 5) / 12) * 100}%` }}
                      aria-label="Shift bill by days"
                      onChange={(e) =>
                        setForm((f) => ({ ...f, bill: { ...f.bill, shift: Number(e.target.value) } }))
                      }
                    />
                  </div>
                  <p className="zc-note">Negative moves it earlier, positive moves it later.</p>
                </>
              ) : (
                <p className="zc-note">Pays this bill today instead of on its due date.</p>
              )}
            </>
          ) : (
            <p className="zc-note">No upcoming bills scheduled inside the current window.</p>
          )
        ) : null}

        {tab === "debt" ? (
          <>
            <div className="zc-dsec">Which debt</div>
            <div className="zc-chips">
              {debtNames.map((name) => (
                <button
                  key={name}
                  type="button"
                  className="zc-chip"
                  aria-pressed={activeDebtName === name}
                  onClick={() => setForm((f) => ({ ...f, debt: { ...f.debt, who: name } }))}
                >
                  {name}
                </button>
              ))}
            </div>
            <AmountFader
              id="wd"
              value={form.debt.amt}
              max={1000}
              onChange={(amt) => setForm((f) => ({ ...f, debt: { ...f.debt, amt } }))}
            />
            <div className="zc-dsec">When</div>
            <select
              className="zc-sel"
              aria-label="Debt payment day"
              value={Math.min(form.debt.day, Math.max(0, maxDay - 1))}
              onChange={(e) => setForm((f) => ({ ...f, debt: { ...f.debt, day: Number(e.target.value) } }))}
            >
              {dayOptions.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </>
        ) : null}
      </div>

      <div className="zc-tools">
        <button type="button" className="zc-tact primary" onClick={handleAdd}>
          Add this scenario
        </button>
      </div>

      <div className="zc-dsec">Active scenarios · {whatIfScenarios.length}</div>
      {whatIfScenarios.length > 0 ? (
        <>
          <div className="zc-chips">
            {whatIfScenarios.map((sc) => (
              <span key={sc.id} className="zc-wichip">
                {formatWhatIfLabel(sc, runwayModel.bills)}{" "}
                {formatWhatIfSigned(sc) ? <small>{formatWhatIfSigned(sc)}</small> : null}
                <button
                  type="button"
                  aria-label={`Remove ${formatWhatIfLabel(sc, runwayModel.bills)}`}
                  onClick={() => removeWhatIf(sc.id)}
                >
                  ✕
                </button>
              </span>
            ))}
          </div>
          <div className="zc-tools">
            <button type="button" className="zc-tact" onClick={resetWhatIf}>
              Reset All
            </button>
          </div>
        </>
      ) : (
        <p className="zc-note">None yet. Add one above.</p>
      )}

      <div className="zc-dsec">Before vs. after · pre-payday low</div>
      <div className="zc-ba">
        <div>
          <span>Before</span>
          <b className="zc-num">{formatExactMoney(baseLow?.bal)}</b>
          <small>{baseLow ? formatIsoWeekday(baseLow.date) : "—"}</small>
        </div>
        <div className="zc-arrow" aria-hidden="true">
          →
        </div>
        <div>
          <span>After</span>
          <b className={`zc-num${low && low.bal < floor ? " zc-hib" : ""}`}>
            {formatExactMoney(low?.bal)}
          </b>
          <small>{low ? formatIsoWeekday(low.date) : "—"}</small>
        </div>
      </div>

      <div
        className={`zc-verdict zc-num ${low && low.bal < floor ? "bad" : "good"}`}
        data-testid="whatif-verdict"
      >
        {isDraftPreviewing ? "Preview · " : ""}
        {verdictSentence(low, floor)}
      </div>

      <p className="zc-note">
        The dashed line on the wave is your runway before these scenarios. Preview only — nothing is written to your ledger.
      </p>
    </SideDrawer>
  );
}
