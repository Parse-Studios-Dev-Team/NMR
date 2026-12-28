import { useMemo, useRef, useState } from "react";
import useSWR, { useSWRConfig } from "swr";
import { plainApiDetail } from "../apiDetail.js";
import { canWriteLedger } from "../auth/roles.js";
import {
  debtFormError,
  focusOrder,
  formatAprLabel,
  formatDebtMoney,
  paidDownPercent,
} from "../debtDisplay.js";
import { useConnection } from "../offline/ConnectionContext.jsx";
import { calculateDebtPayoff, formatWholeMoney } from "../runwayMath.js";
import api, { swrAuthFetcher } from "../utils/apiClient.js";
import { EnsureRunwayProvider, useRunway } from "../zeroChrome/RunwayContext.jsx";
import SideDrawer from "../zeroChrome/SideDrawer.jsx";

const DEBT_TYPES = [
  { value: "credit_card", label: "Credit card" },
  { value: "loan", label: "Loan" },
  { value: "student", label: "Student" },
  { value: "medical", label: "Medical" },
  { value: "other", label: "Other" },
];

const emptyForm = {
  name: "",
  type: "credit_card",
  current_balance: "",
  apr: "",
  minimum_payment: "",
  due_day: "",
  first_due_on: "",
  funding_account_id: "",
  notes: "",
  status: "active",
};

function payloadFromForm(form) {
  const dueDay = Number(form.due_day);
  return {
    name: form.name,
    type: form.type,
    current_balance: form.current_balance,
    apr: form.apr || null,
    minimum_payment: form.minimum_payment,
    due_day: Number.isInteger(dueDay) ? dueDay : form.due_day,
    first_due_on: form.first_due_on || null,
    funding_account_id: form.funding_account_id ? Number(form.funding_account_id) : null,
    notes: form.notes,
  };
}

function formFromDebt(debt) {
  return {
    name: debt.name ?? "",
    type: debt.type ?? "credit_card",
    current_balance: debt.current_balance ?? "",
    apr: debt.apr ?? "",
    minimum_payment: debt.minimum_payment ?? "",
    due_day: debt.due_day == null ? "" : String(debt.due_day),
    first_due_on: debt.first_due_on ?? "",
    funding_account_id: debt.funding_account_id == null ? "" : String(debt.funding_account_id),
    notes: debt.notes ?? "",
    status: debt.status ?? "active",
  };
}

function DebtsScreenInner() {
  const runway = useRunway();
  const { mutate } = useSWRConfig();
  const [view, setView] = useState("active");
  const [strategy, setStrategy] = useState("avalanche");
  const [extraMonthly, setExtraMonthly] = useState(0);
  const [drawer, setDrawer] = useState(null); // "detail" | "add" | "edit" | "payment"
  const [selected, setSelected] = useState(null);
  const [form, setForm] = useState(emptyForm);
  const [formError, setFormError] = useState("");
  const [payment, setPayment] = useState("");
  const [paymentAccountId, setPaymentAccountId] = useState("");
  const [paymentError, setPaymentError] = useState("");
  const [paymentKey, setPaymentKey] = useState("");
  const [paymentSaving, setPaymentSaving] = useState(false);
  const paymentInFlight = useRef(false);

  const { data } = useSWR(`/api/debts?view=${view}`, swrAuthFetcher);
  const { data: accountsData } = useSWR("/api/accounts", swrAuthFetcher);
  const { data: me } = useSWR("/api/auth/me", swrAuthFetcher);
  const { readOnly } = useConnection();
  const canWrite = canWriteLedger(me?.role) && !readOnly;

  const debts = data?.debts ?? [];
  const activeDebts = useMemo(
    () => focusOrder(debts.filter((d) => d.status !== "paused"), strategy),
    [debts, strategy],
  );
  const pausedDebts = useMemo(
    () => debts.filter((d) => d.status === "paused"),
    [debts],
  );
  const accounts = accountsData?.accounts ?? [];
  const totalOwed = debts.reduce((s, d) => s + (Number(d.current_balance) || 0), 0);
  const payoff = useMemo(
    () => calculateDebtPayoff(debts, extraMonthly, strategy),
    [debts, extraMonthly, strategy],
  );

  const debtFreeDate = useMemo(() => {
    if (!payoff.months) return "—";
    const dt = new Date();
    dt.setMonth(dt.getMonth() + payoff.months);
    return `around ${dt.toLocaleDateString("en-US", { month: "short", year: "numeric" })}`;
  }, [payoff.months]);

  async function refresh() {
    await mutate("/api/debts?view=active");
    await mutate("/api/debts?view=archive");
    await mutate(`/api/debts?view=${view}`);
    await runway?.refreshAll();
  }

  function closeDrawer() {
    setDrawer(null);
    setSelected(null);
    setForm(emptyForm);
    setFormError("");
    setPayment("");
    setPaymentError("");
    paymentInFlight.current = false;
  }

  function openAdd() {
    setSelected(null);
    setForm({
      ...emptyForm,
      funding_account_id: accounts[0]?.id ? String(accounts[0].id) : "",
    });
    setFormError("");
    setDrawer("add");
  }

  function openDetail(debt) {
    setSelected(debt);
    setForm(formFromDebt(debt));
    setFormError("");
    setDrawer("detail");
  }

  function openEdit(debt) {
    const target = debt || selected;
    if (!target) return;
    setSelected(target);
    setForm(formFromDebt(target));
    setFormError("");
    setDrawer("edit");
  }

  function openPayment(debt) {
    const target = debt || selected;
    if (!target) return;
    setSelected(target);
    setPayment(String(target.minimum_payment || ""));
    setPaymentAccountId(
      target.funding_account_id != null
        ? String(target.funding_account_id)
        : accounts[0]?.id
          ? String(accounts[0].id)
          : "",
    );
    setPaymentError("");
    setPaymentKey(crypto.randomUUID());
    setPaymentSaving(false);
    paymentInFlight.current = false;
    setDrawer("payment");
  }

  async function saveDebt(event, mode) {
    event.preventDefault();
    const msg = debtFormError(form);
    if (msg) {
      setFormError(msg);
      return;
    }
    try {
      if (mode === "add") {
        await api.post("/api/debts", payloadFromForm(form));
        runway?.showToast(`Added ${form.name}`);
      } else {
        await api.patch(`/api/debts/${selected.id}`, {
          ...payloadFromForm(form),
          status: form.status,
        });
        runway?.showToast(`Updated ${form.name}`);
      }
      closeDrawer();
      await refresh();
    } catch (err) {
      setFormError(plainApiDetail(err?.response?.data?.detail, "Could not save this debt."));
    }
  }

  async function recordPayment(event) {
    event.preventDefault();
    if (paymentInFlight.current || !selected) return;
    const amt = Number(String(payment).trim());
    if (!Number.isFinite(amt) || amt <= 0) {
      setPaymentError("Amount must be greater than zero");
      return;
    }
    if (Math.round(amt * 100) > Math.round(Number(selected.current_balance) * 100)) {
      setPaymentError("Amount cannot be more than the remaining balance");
      return;
    }
    paymentInFlight.current = true;
    setPaymentSaving(true);
    setPaymentError("");
    try {
      const body = { amount: amt.toFixed(2), idempotency_key: paymentKey };
      if (paymentAccountId) body.account_id = Number(paymentAccountId);
      await api.post(`/api/debts/${selected.id}/payments`, body);
      runway?.showToast(`Recorded ${formatWholeMoney(amt, 2)} payment to ${selected.name}`);
      closeDrawer();
      await refresh();
    } catch (err) {
      setPaymentError(plainApiDetail(err?.response?.data?.detail, "Could not record this payment."));
    } finally {
      paymentInFlight.current = false;
      setPaymentSaving(false);
    }
  }

  return (
    <section className="zc-screen" id="s-debts" data-testid="debts-page">
      <div className="zc-head-row">
        <div>
          <p className="zc-eyebrow">Debts &amp; Payoff</p>
          <h2 className="zc-title">The payoff horizon</h2>
        </div>
        <div style={{ display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap" }}>
          <div className="zc-seg" role="group" aria-label="Debt view">
            <button type="button" aria-pressed={view === "active"} onClick={() => setView("active")}>
              Active
            </button>
            <button type="button" aria-pressed={view === "archive"} onClick={() => setView("archive")}>
              Archive
            </button>
          </div>
          {canWrite ? (
            <button type="button" className="zc-tact primary" onClick={openAdd}>
              + Add debt
            </button>
          ) : null}
        </div>
      </div>

      <p className="zc-lead">
        Your balances and a live payoff estimate. Slide the extra monthly payment to see how many months it could save.
      </p>

      <div className="zc-hud">
        <div className="zc-m">
          <div className="zc-k">Total owed</div>
          <div className="zc-v zc-num" data-testid="total-owed">
            {formatWholeMoney(totalOwed)}
          </div>
        </div>
        <div className="zc-m">
          <div className="zc-k">Debt-free in</div>
          <div className="zc-v zc-num zc-teal">
            {payoff.months > 0 ? `${payoff.months} mo` : "—"}
          </div>
          <div className="zc-s">{debtFreeDate}</div>
        </div>
        <div className="zc-m">
          <div className="zc-k">Months saved</div>
          <div className="zc-v zc-num zc-hib">{payoff.monthsSaved} mo</div>
          <div className="zc-s">vs. minimums only</div>
        </div>
      </div>

      <div className="zc-tools" style={{ alignItems: "flex-end", gap: 24 }}>
        <div className="zc-fader" style={{ maxWidth: 460, flex: 1 }}>
          <div className="zc-row">
            <span>Extra monthly payment</span>
            <b className="zc-num">{formatWholeMoney(extraMonthly)}</b>
          </div>
          <input
            type="range"
            min="0"
            max="500"
            step="25"
            value={extraMonthly}
            style={{ "--p": `${(extraMonthly / 500) * 100}%` }}
            aria-label="Extra monthly payment"
            onChange={(e) => setExtraMonthly(Number(e.target.value))}
          />
        </div>
        <div className="zc-seg" role="group" aria-label="Payoff strategy">
          <button
            type="button"
            aria-pressed={strategy === "avalanche"}
            onClick={() => setStrategy("avalanche")}
          >
            Avalanche (highest APR)
          </button>
          <button
            type="button"
            aria-pressed={strategy === "snowball"}
            onClick={() => setStrategy("snowball")}
          >
            Snowball (smallest balance)
          </button>
        </div>
      </div>

      <div className="zc-lanes" id="debtList" style={{ marginTop: 22 }}>
        {debts.length === 0 ? (
          <p className="zc-note">No {view} debts yet.</p>
        ) : (
          <>
            {activeDebts.map((debt) => {
              const pct = paidDownPercent(debt.current_balance, debt.original_balance);
              const clearIn = payoff.paidMonthById[debt.id] || payoff.months;
              return (
                <button
                  key={debt.id}
                  type="button"
                  className="zc-debt"
                  data-testid={`debt-${debt.id}`}
                  onClick={() => openDetail(debt)}
                >
                  <div>
                    <div style={{ fontSize: 17, fontWeight: 650, color: "var(--ink)" }}>{debt.name}</div>
                    <div style={{ fontSize: 12.5, color: "var(--muted)", marginTop: 3 }}>
                      Min {formatDebtMoney(debt.minimum_payment)}/mo · {formatAprLabel(debt.apr)}
                    </div>
                  </div>
                  <div>
                    <div className="zc-meter">
                      <i style={{ width: `${pct}%` }} />
                    </div>
                    <div style={{ fontSize: 12.5, color: "var(--muted)", marginTop: 6 }}>
                      {pct}% paid off{clearIn ? ` · clear in ~${clearIn} mo` : ""}
                    </div>
                  </div>
                  <div style={{ textAlign: "right" }}>
                    <b className="zc-num" style={{ fontSize: 22, letterSpacing: "-0.02em" }}>
                      {formatWholeMoney(Number(debt.current_balance))}
                    </b>
                    <div style={{ fontSize: 12, color: "var(--muted)" }}>remaining</div>
                  </div>
                </button>
              );
            })}
            {pausedDebts.length > 0 ? (
              <div data-testid="paused-debts">
                <div className="zc-grp">Paused</div>
                {pausedDebts.map((debt) => {
                  const pct = paidDownPercent(debt.current_balance, debt.original_balance);
                  return (
                    <button
                      key={debt.id}
                      type="button"
                      className="zc-debt"
                      data-testid={`debt-${debt.id}`}
                      onClick={() => openDetail(debt)}
                    >
                      <div>
                        <div style={{ fontSize: 17, fontWeight: 650, color: "var(--ink)" }}>{debt.name}</div>
                        <div style={{ fontSize: 12.5, color: "var(--muted)", marginTop: 3 }}>
                          Min {formatDebtMoney(debt.minimum_payment)}/mo · {formatAprLabel(debt.apr)} · Paused
                        </div>
                      </div>
                      <div>
                        <div className="zc-meter">
                          <i style={{ width: `${pct}%` }} />
                        </div>
                        <div style={{ fontSize: 12.5, color: "var(--muted)", marginTop: 6 }}>
                          {pct}% paid off · Paused
                        </div>
                      </div>
                      <div style={{ textAlign: "right" }}>
                        <b className="zc-num" style={{ fontSize: 22, letterSpacing: "-0.02em" }}>
                          {formatWholeMoney(Number(debt.current_balance))}
                        </b>
                        <div style={{ fontSize: 12, color: "var(--muted)" }}>remaining</div>
                      </div>
                    </button>
                  );
                })}
              </div>
            ) : null}
          </>
        )}
      </div>

      {/* Debt Detail Side Drawer */}
      <SideDrawer
        open={drawer === "detail" && Boolean(selected)}
        eyebrow="Debt"
        title={selected?.name || "Debt"}
        onClose={closeDrawer}
        testId="debt-detail-drawer"
      >
        {selected ? (
          <>
            <div style={{ fontSize: 40, fontWeight: 650, letterSpacing: "-0.04em" }} className="zc-num">
              {formatDebtMoney(selected.current_balance)}
            </div>
            <div className="zc-kv">
              <span>APR</span>
              <b>{formatAprLabel(selected.apr)}</b>
            </div>
            <div className="zc-kv">
              <span>Minimum payment</span>
              <b className="zc-num">{formatDebtMoney(selected.minimum_payment)}/mo</b>
            </div>
            <div className="zc-kv">
              <span>Due day</span>
              <b>Day {selected.due_day}</b>
            </div>
            <div className="zc-kv">
              <span>Progress</span>
              <b>{paidDownPercent(selected.current_balance, selected.original_balance)}% paid down</b>
            </div>
            {selected.notes ? (
              <div className="zc-kv">
                <span>Notes</span>
                <b>{selected.notes}</b>
              </div>
            ) : null}
            {canWrite ? (
              <div className="zc-tools">
                <button
                  type="button"
                  className="zc-tact primary"
                  onClick={() => openPayment(selected)}
                >
                  Record payment
                </button>
                <button
                  type="button"
                  className="zc-tact"
                  onClick={() => openEdit(selected)}
                >
                  Edit debt
                </button>
              </div>
            ) : null}
          </>
        ) : null}
      </SideDrawer>

      {/* Add / Edit Debt Side Drawer */}
      <SideDrawer
        open={drawer === "add" || drawer === "edit"}
        eyebrow="Debts"
        title={drawer === "add" ? "Add debt" : `Edit ${selected?.name || "debt"}`}
        onClose={closeDrawer}
        testId="debt-form-drawer"
      >
        <form onSubmit={(e) => saveDebt(e, drawer)}>
          <div className="zc-field">
            <label htmlFor="db-name">Name</label>
            <input
              id="db-name"
              className="zc-input"
              required
              value={form.name}
              onChange={(e) => setForm({ ...form, name: e.target.value })}
            />
          </div>
          <div className="zc-field">
            <label htmlFor="db-type">Type</label>
            <select
              id="db-type"
              className="zc-sel"
              value={form.type}
              onChange={(e) => setForm({ ...form, type: e.target.value })}
            >
              {DEBT_TYPES.map((t) => (
                <option key={t.value} value={t.value}>
                  {t.label}
                </option>
              ))}
            </select>
          </div>
          <div className="zc-field">
            <label htmlFor="db-bal">Current balance</label>
            <input
              id="db-bal"
              className="zc-input"
              inputMode="decimal"
              required
              value={form.current_balance}
              onChange={(e) => setForm({ ...form, current_balance: e.target.value })}
            />
          </div>
          <div className="zc-field">
            <label htmlFor="db-apr">APR (%)</label>
            <input
              id="db-apr"
              className="zc-input"
              inputMode="decimal"
              value={form.apr}
              onChange={(e) => setForm({ ...form, apr: e.target.value })}
            />
          </div>
          <div className="zc-field">
            <label htmlFor="db-min">Minimum payment</label>
            <input
              id="db-min"
              className="zc-input"
              inputMode="decimal"
              required
              value={form.minimum_payment}
              onChange={(e) => setForm({ ...form, minimum_payment: e.target.value })}
            />
          </div>
          <div className="zc-field">
            <label htmlFor="db-due">Due day (1–31)</label>
            <input
              id="db-due"
              type="number"
              className="zc-input"
              required
              value={form.due_day}
              onChange={(e) => setForm({ ...form, due_day: e.target.value })}
            />
          </div>
          <div className="zc-field">
            <label htmlFor="db-acct">Funding account</label>
            <select
              id="db-acct"
              className="zc-sel"
              value={form.funding_account_id}
              onChange={(e) => setForm({ ...form, funding_account_id: e.target.value })}
            >
              <option value="">None</option>
              {accounts.map((a) => (
                <option key={a.id} value={String(a.id)}>
                  {a.name}
                </option>
              ))}
            </select>
          </div>
          {drawer === "edit" ? (
            <div className="zc-field">
              <label htmlFor="db-status">Status</label>
              <select
                id="db-status"
                className="zc-sel"
                value={form.status}
                onChange={(e) => setForm({ ...form, status: e.target.value })}
              >
                <option value="active">Active</option>
                <option value="paused">Paused</option>
                <option value="paid_off">Paid off</option>
              </select>
            </div>
          ) : null}
          <div className="zc-field">
            <label htmlFor="db-notes">Notes</label>
            <input
              id="db-notes"
              className="zc-input"
              value={form.notes}
              onChange={(e) => setForm({ ...form, notes: e.target.value })}
            />
          </div>
          {formError ? (
            <p role="alert" className="zc-note zc-hib">
              {formError}
            </p>
          ) : null}
          <div className="zc-tools">
            <button type="submit" className="zc-tact primary">
              Save debt
            </button>
            {drawer === "edit" && selected ? (
              <button type="button" className="zc-tact" onClick={() => openDetail(selected)}>
                Cancel
              </button>
            ) : null}
          </div>
        </form>
      </SideDrawer>

      {/* Record Payment Side Drawer */}
      <SideDrawer
        open={drawer === "payment" && Boolean(selected)}
        eyebrow="Debt Payment"
        title={`Pay ${selected?.name || "debt"}`}
        onClose={closeDrawer}
        testId="debt-payment-drawer"
      >
        <form onSubmit={recordPayment}>
          <p className="zc-note" style={{ marginTop: 0 }}>
            Creates a cleared ledger payment linked to this debt.
          </p>
          <div className="zc-field">
            <label htmlFor="dp-amt">Amount</label>
            <input
              id="dp-amt"
              className="zc-input"
              inputMode="decimal"
              required
              value={payment}
              onChange={(e) => {
                setPayment(e.target.value);
                setPaymentError("");
              }}
            />
          </div>
          <div className="zc-field">
            <label htmlFor="dp-acct">Account</label>
            <select
              id="dp-acct"
              className="zc-sel"
              required
              value={paymentAccountId}
              onChange={(e) => setPaymentAccountId(e.target.value)}
            >
              <option value="">Select account</option>
              {accounts.map((a) => (
                <option key={a.id} value={String(a.id)}>
                  {a.name}
                </option>
              ))}
            </select>
          </div>
          {paymentError ? (
            <p role="alert" className="zc-note zc-hib">
              {paymentError}
            </p>
          ) : null}
          <div className="zc-tools">
            <button type="submit" className="zc-tact primary" disabled={paymentSaving}>
              {paymentSaving ? "Recording…" : "Record payment"}
            </button>
          </div>
        </form>
      </SideDrawer>
    </section>
  );
}

export default function DebtsPage() {
  return (
    <EnsureRunwayProvider>
      <DebtsScreenInner />
    </EnsureRunwayProvider>
  );
}
