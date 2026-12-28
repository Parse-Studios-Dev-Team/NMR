import { useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Link, useSearchParams } from "react-router-dom";
import useSWR from "swr";
import { plainApiDetail } from "../apiDetail.js";
import { moneyFieldError } from "../assignedAmount.js";
import { canWriteLedger } from "../auth/roles.js";
import { useSelectedAccount } from "../hooks/useSelectedAccount.js";
import { useSelectedMonth } from "../hooks/useSelectedMonth.js";
import { linkedDeleteMessage } from "../ledgerLink.js";
import {
  ledgerShowQueryStatus,
  ledgerStatusLabel,
  matchesLedgerShow,
} from "../ledgerStatus.js";
import { LEDGER_SORT_OPTIONS, sortLedgerEntries } from "../ledgerSort.js";
import { useConnection } from "../offline/ConnectionContext.jsx";
import { todayIso } from "../projectionRange.js";
import { formatIsoWeekday, formatWholeMoney } from "../runwayMath.js";
import { pickLedgerJumpEntry } from "../scheduleJump.js";
import {
  SCHEDULED_ROW_DELETE_MESSAGE,
  scheduleDeleteHref,
  scheduledDeleteBlock,
} from "../scheduledDelete.js";
import { currentMonthKey, formatMonthLabel, shiftMonthKey } from "../selectedMonth.js";
import api, { swrAuthFetcher } from "../utils/apiClient.js";
import { EnsureRunwayProvider, useRunway } from "../zeroChrome/RunwayContext.jsx";
import SideDrawer from "../zeroChrome/SideDrawer.jsx";

export const REGISTER_UNDO_MS = 5000;

const emptyForm = {
  account_id: "",
  payee: "",
  amount: "",
  occurred_on: "",
  status: "cleared",
  processing: false,
  category: "",
  memo: "",
  debt_id: "",
  transfer_account_id: "",
};

function pad(v) {
  return String(v).padStart(2, "0");
}

function monthBounds(monthKey) {
  const [year, month] = monthKey.split("-").map(Number);
  const last = new Date(year, month, 0).getDate();
  return {
    dateFrom: `${year}-${pad(month)}-01`,
    dateTo: `${year}-${pad(month)}-${pad(last)}`,
  };
}

function categoryOf(entry) {
  if (entry.splits?.length > 1) return "Split";
  if (entry.splits?.[0]?.category) return entry.splits[0].category;
  return "Uncategorized";
}

function applyDirection(raw, direction) {
  const trimmed = String(raw ?? "").trim().replace(/[$,\s]/g, "");
  if (!/^[+-]?(?:\d+\.?\d*|\.\d+)$/.test(trimmed)) return trimmed;
  const mag = trimmed.replace(/^[+-]/, "");
  return direction === "in" ? mag : `-${mag}`;
}

function LedgerScreenInner() {
  const runway = useRunway();
  const [searchParams] = useSearchParams();
  const { accounts, account, setAccountId } = useSelectedAccount();
  const [month, setMonth] = useSelectedMonth({
    persistSearch: true,
    minMonth: account?.first_ledger_month,
  });
  const [statusFilter, setStatusFilter] = useState("all");
  const [searchQ, setSearchQ] = useState("");
  const [catFilter, setCatFilter] = useState("All");
  const [sort, setSort] = useState({ column: "date", direction: "desc" });
  const [selectedEntry, setSelectedEntry] = useState(null);
  const [drawerMode, setDrawerMode] = useState(null); // "inspect" | "add" | "edit"
  const [quickCat, setQuickCat] = useState("");
  const [form, setForm] = useState(emptyForm);
  const [amountDirection, setAmountDirection] = useState("out");
  const [statusTouched, setStatusTouched] = useState(false);
  const [formError, setFormError] = useState("");
  const [saving, setSaving] = useState(false);
  const savingRef = useRef(false);
  const [scheduledDelete, setScheduledDelete] = useState(null);
  const [pendingDelete, setPendingDelete] = useState(null);
  const [sentDeleteId, setSentDeleteId] = useState(null);
  const [deleteError, setDeleteError] = useState("");

  const pendingRef = useRef(null);
  const sentIdRef = useRef(null);
  const mountedRef = useRef(true);
  pendingRef.current = pendingDelete;

  const { data: me } = useSWR("/api/auth/me", swrAuthFetcher);
  const { readOnly } = useConnection();
  const canWrite = canWriteLedger(me?.role) && !readOnly;
  const bounds = monthBounds(month);

  const query = useMemo(() => {
    if (!account) return null;
    const params = new URLSearchParams({
      account_id: String(account.id),
      date_from: bounds.dateFrom,
      date_to: bounds.dateTo,
      limit: "200",
    });
    const qs = ledgerShowQueryStatus(statusFilter);
    if (qs) params.set("status", qs);
    return `/api/ledger?${params.toString()}`;
  }, [account, bounds.dateFrom, bounds.dateTo, statusFilter]);

  const { data: ledger, mutate: mutateLedger, isLoading } = useSWR(query, swrAuthFetcher);
  const { data: categoriesData } = useSWR("/api/categories", swrAuthFetcher);
  const { data: debtsData } = useSWR("/api/debts?view=active", swrAuthFetcher);
  const categories = categoriesData?.categories || [];
  const debts = debtsData?.debts || [];
  const categoryNames = useMemo(
    () => [...new Set(categories.map((c) => c.name))].sort(),
    [categories],
  );

  const entries = useMemo(() => {
    const raw = (ledger?.entries || []).filter((entry) => matchesLedgerShow(entry, statusFilter));
    return sortLedgerEntries(raw, sort);
  }, [ledger?.entries, statusFilter, sort]);

  const visibleCategories = useMemo(
    () => ["All", ...new Set(entries.map((e) => categoryOf(e)))],
    [entries],
  );

  const shownEntries = useMemo(() => {
    const q = searchQ.trim().toLowerCase();
    return entries.filter((entry) => {
      if (pendingDelete && String(entry.id) === String(pendingDelete.id)) return false;
      const cat = categoryOf(entry);
      if (catFilter !== "All" && cat !== catFilter) return false;
      if (!q) return true;
      const hay = `${entry.payee || ""} ${cat} ${account?.name || ""} ${entry.amount} ${entry.memo || ""}`.toLowerCase();
      return hay.includes(q);
    });
  }, [entries, pendingDelete, catFilter, searchQ, account?.name]);

  useEffect(() => {
    const accountId = searchParams.get("account_id");
    if (accountId) setAccountId(accountId);
  }, [searchParams, setAccountId]);

  useEffect(() => {
    const jumpId = pickLedgerJumpEntry(entries, {
      entry: searchParams.get("entry"),
      debt_id: searchParams.get("debt_id"),
    });
    if (jumpId) {
      const hit = entries.find((e) => e.id === jumpId);
      if (hit) openInspect(hit);
    }
  }, [entries, searchParams]);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const commitDeleteRef = useRef(async () => {});
  commitDeleteRef.current = async (entry) => {
    if (!entry || sentIdRef.current === entry.id) return;
    sentIdRef.current = entry.id;
    if (mountedRef.current) {
      setSentDeleteId(entry.id);
      setDeleteError("");
    }
    try {
      await api.delete(`/api/ledger/${entry.id}`, { params: { confirm: true } });
      if (!mountedRef.current) return;
      pendingRef.current = null;
      setPendingDelete(null);
      setSentDeleteId(null);
      setScheduledDelete(null);
      await mutateLedger();
      await runway?.refreshAll();
    } catch (err) {
      if (sentIdRef.current === entry.id) sentIdRef.current = null;
      if (!mountedRef.current) return;
      setSentDeleteId(null);
      setPendingDelete(null);
      const blocked = scheduledDeleteBlock(err?.response?.data?.detail);
      if (blocked) {
        setScheduledDelete(blocked);
        return;
      }
      setDeleteError(plainApiDetail(err?.response?.data?.detail, "Could not delete this transaction."));
    }
  };

  useEffect(() => {
    function flushPending() {
      const entry = pendingRef.current;
      if (entry) {
        void commitDeleteRef.current(entry);
      }
    }
    window.addEventListener("pagehide", flushPending);
    return () => {
      window.removeEventListener("pagehide", flushPending);
      flushPending();
    };
  }, []);

  useEffect(() => {
    if (!pendingDelete || sentIdRef.current === pendingDelete.id) return undefined;
    const target = pendingDelete;
    const timer = window.setTimeout(() => {
      void commitDeleteRef.current(target);
    }, REGISTER_UNDO_MS);
    return () => window.clearTimeout(timer);
  }, [pendingDelete]);

  function openInspect(entry) {
    setSelectedEntry(entry);
    setQuickCat(entry.splits?.[0]?.category || "");
    setDrawerMode("inspect");
    setFormError("");
  }

  function openAdd() {
    const today = todayIso();
    const defaultDate = currentMonthKey() === month ? today : bounds.dateFrom;
    setSelectedEntry(null);
    setAmountDirection("out");
    setStatusTouched(false);
    setForm({
      ...emptyForm,
      account_id: account ? String(account.id) : "",
      occurred_on: defaultDate,
      status: defaultDate <= today ? "cleared" : "planned",
    });
    setFormError("");
    setDrawerMode("add");
  }

  function openEdit(entry) {
    const neg = String(entry.amount).trim().startsWith("-");
    setSelectedEntry(entry);
    setAmountDirection(neg ? "out" : "in");
    setStatusTouched(true);
    setForm({
      account_id: String(entry.account_id),
      payee: entry.payee || "",
      amount: String(Math.abs(Number(entry.amount) || 0)),
      occurred_on: entry.occurred_on,
      status: entry.status,
      processing: Boolean(entry.processing) && entry.status !== "cleared" && !entry.posted_on,
      category: entry.splits?.[0]?.category || "",
      memo: entry.memo || "",
      debt_id: entry.debt_id ? String(entry.debt_id) : "",
      transfer_account_id: entry.linked?.account_id ? String(entry.linked.account_id) : "",
    });
    setFormError("");
    setDrawerMode("edit");
  }

  async function saveQuickCategory() {
    if (!selectedEntry || saving) return;
    setSaving(true);
    try {
      const mag = Math.abs(Number(selectedEntry.amount) || 0).toFixed(2);
      await api.patch(`/api/ledger/${selectedEntry.id}`, {
        splits: quickCat ? [{ category: quickCat, amount: mag }] : [],
      });
      await mutateLedger();
      await runway?.refreshAll();
      setDrawerMode(null);
      setSelectedEntry(null);
      runway?.showToast(`Recategorized ${selectedEntry.payee} → ${quickCat || "Uncategorized"}`);
    } catch (err) {
      setFormError(plainApiDetail(err?.response?.data?.detail, "Could not update category."));
    } finally {
      setSaving(false);
    }
  }

  async function saveForm(event) {
    event.preventDefault();
    if (savingRef.current || saving) return;
    const postedAmount = applyDirection(form.amount, amountDirection);
    const err = moneyFieldError(postedAmount);
    if (err) {
      setFormError(err);
      return;
    }
    savingRef.current = true;
    setSaving(true);
    setFormError("");
    try {
      const payload = {
        payee: form.payee.trim(),
        amount: postedAmount,
        occurred_on: form.occurred_on,
        status: form.status,
        processing: form.status === "cleared" ? false : Boolean(form.processing),
        memo: form.memo || null,
        debt_id: form.debt_id ? Number(form.debt_id) : null,
      };
      if (form.category) {
        payload.splits = [{ category: form.category, amount: Math.abs(Number(postedAmount)).toFixed(2) }];
      }
      if (drawerMode === "edit" && selectedEntry) {
        payload.transfer_account_id = form.transfer_account_id ? Number(form.transfer_account_id) : null;
        await api.patch(`/api/ledger/${selectedEntry.id}`, payload);
        runway?.showToast(`Updated ${payload.payee}`);
      } else {
        if (form.transfer_account_id) payload.transfer_account_id = Number(form.transfer_account_id);
        await api.post("/api/ledger", {
          ...payload,
          account_id: Number(form.account_id || account.id),
        });
        runway?.showToast(`Added ${payload.payee}`);
      }
      setDrawerMode(null);
      setSelectedEntry(null);
      await mutateLedger();
      await runway?.refreshAll();
    } catch (apiErr) {
      setFormError(plainApiDetail(apiErr?.response?.data?.detail, "Could not save this transaction."));
    } finally {
      savingRef.current = false;
      setSaving(false);
    }
  }

  function requestDelete(entry) {
    if (entry.scheduled_id != null) {
      setScheduledDelete({ scheduledId: entry.scheduled_id, accountId: entry.account_id });
      setDrawerMode(null);
      return;
    }
    if (pendingDelete && pendingDelete.id !== entry.id) {
      void commitDeleteRef.current(pendingDelete);
    }
    setDeleteError("");
    setPendingDelete(entry);
    setDrawerMode(null);
    setSelectedEntry(null);
  }

  const today = todayIso();
  const canStepBack = !account?.first_ledger_month || month > account.first_ledger_month;
  const deleteSent = pendingDelete != null && sentDeleteId === pendingDelete.id;

  let lastDay = null;

  return (
    <section className="zc-screen" id="s-register" data-testid="ledger-register">
      {pendingDelete
        ? createPortal(
            <div
              role="status"
              data-testid="undo-bar"
              className="zc-toast on"
              style={{ pointerEvents: "auto", display: "flex", alignItems: "center", gap: 14 }}
            >
              <span>{deleteSent ? "Already deleted" : linkedDeleteMessage(pendingDelete)}</span>
              <button
                type="button"
                disabled={deleteSent}
                style={{ color: "#FFE08A", fontWeight: 700, border: 0, background: "none", cursor: "pointer" }}
                onClick={() => {
                  pendingRef.current = null;
                  setPendingDelete(null);
                }}
              >
                Undo
              </button>
            </div>,
            document.body,
          )
        : null}

      <div className="zc-head-row">
        <div>
          <p className="zc-eyebrow">Register · {formatMonthLabel(month)}</p>
          <h2 className="zc-title">Every transaction, plainly</h2>
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
          <div className="zc-month-bar" data-testid="ledger-month-stepper">
            <button
              type="button"
              aria-label="Previous month"
              disabled={!canStepBack}
              onClick={() => setMonth(shiftMonthKey(month, -1))}
            >
              ‹
            </button>
            <span className="zc-month-lbl" data-testid="ledger-month">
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
          {canWrite && account ? (
            <button type="button" className="zc-tact primary" onClick={openAdd}>
              + Add transaction
            </button>
          ) : null}
        </div>
      </div>

      <p className="zc-lead">
        Search instantly, filter by category or account, and tap a row to inspect, edit, or recategorize it.
      </p>

      <div className="zc-tools">
        <label className="zc-search">
          <svg viewBox="0 0 24 24" aria-hidden="true">
            <circle cx="11" cy="11" r="7" />
            <path d="m20 20-3.5-3.5" />
          </svg>
          <input
            type="search"
            value={searchQ}
            onChange={(e) => setSearchQ(e.target.value)}
            placeholder="Search payee, category, amount…"
            aria-label="Search register"
          />
        </label>
        <div className="zc-seg" role="group" aria-label="Status filter">
          {[
            ["all", "All"],
            ["cleared", "Cleared"],
            ["processing", "Processing"],
            ["planned", "Planned"],
          ].map(([id, label]) => (
            <button
              key={id}
              type="button"
              aria-pressed={statusFilter === id}
              onClick={() => setStatusFilter(id)}
            >
              {label}
            </button>
          ))}
        </div>
        <select
          className="zc-sel"
          aria-label="Sort transactions"
          style={{ width: "auto", marginTop: 0, padding: "8px 14px" }}
          value={`${sort.column}:${sort.direction}`}
          onChange={(e) => {
            const [column, direction] = e.target.value.split(":");
            setSort({ column, direction });
          }}
        >
          {LEDGER_SORT_OPTIONS.map((opt) => (
            <option key={opt.value} value={opt.value}>
              {opt.label}
            </option>
          ))}
        </select>
        <span className="zc-note" style={{ margin: 0 }}>
          {shownEntries.length} of {entries.length} transactions
        </span>
      </div>

      {visibleCategories.length > 1 ? (
        <div className="zc-tools zc-chips" aria-label="Category filters">
          {visibleCategories.map((cat) => (
            <button
              key={cat}
              type="button"
              className="zc-chip"
              aria-pressed={catFilter === cat}
              onClick={() => setCatFilter(cat)}
            >
              {cat}
            </button>
          ))}
        </div>
      ) : null}

      {accounts.length > 1 ? (
        <div className="zc-tools zc-chips" aria-label="Account filters">
          {accounts.map((item) => (
            <button
              key={item.id}
              type="button"
              className="zc-chip"
              aria-pressed={account?.id === item.id}
              onClick={() => setAccountId(String(item.id))}
            >
              {item.name}
            </button>
          ))}
        </div>
      ) : null}

      {scheduledDelete ? (
        <p role="alert" data-testid="scheduled-delete-block" className="zc-note zc-hib">
          {SCHEDULED_ROW_DELETE_MESSAGE}{" "}
          <Link to={scheduleDeleteHref(scheduledDelete)} style={{ fontWeight: 700, color: "var(--teal)" }}>
            Open Scheduled Bills ›
          </Link>
        </p>
      ) : null}
      {deleteError ? (
        <p role="alert" className="zc-note zc-hib">
          {deleteError}
        </p>
      ) : null}

      {isLoading ? (
        <p className="zc-note">Loading this month…</p>
      ) : (
        <table className="zc-ledger">
          <thead>
            <tr>
              <th>Payee</th>
              <th className="hideS">Category</th>
              <th className="hideS">Account</th>
              <th className="zc-r">Amount</th>
            </tr>
          </thead>
          <tbody>
            {shownEntries.length === 0 ? (
              <tr>
                <td colSpan={4} style={{ padding: "30px 12px", color: "var(--muted)" }}>
                  No transactions match. Try a different month, search, or filter.
                </td>
              </tr>
            ) : (
              shownEntries.map((entry) => {
                const showDay = sort.column === "date" && entry.occurred_on !== lastDay;
                if (showDay) lastDay = entry.occurred_on;
                const amt = Number(entry.amount) || 0;
                const accountLabel =
                  accounts.find((a) => String(a.id) === String(entry.account_id))?.name
                  || account?.name
                  || "—";
                return (
                  <FragmentRows
                    key={entry.id}
                    showDay={showDay}
                    dayLabel={`${entry.occurred_on === today ? "Today · " : ""}${formatIsoWeekday(entry.occurred_on)}`}
                    entry={entry}
                    category={categoryOf(entry)}
                    accountLabel={accountLabel}
                    amt={amt}
                    onOpen={() => openInspect(entry)}
                  />
                );
              })
            )}
          </tbody>
        </table>
      )}

      {/* Transaction Inspector Side Drawer */}
      <SideDrawer
        open={drawerMode === "inspect" && Boolean(selectedEntry)}
        eyebrow="Transaction"
        title={selectedEntry?.payee || "Transaction"}
        onClose={() => {
          setDrawerMode(null);
          setSelectedEntry(null);
        }}
        testId="tx-inspect-drawer"
      >
        {selectedEntry ? (
          <>
            <div
              style={{ fontSize: 40, fontWeight: 650, letterSpacing: "-0.04em" }}
              className={`zc-num${Number(selectedEntry.amount) > 0 ? " zc-teal" : ""}`}
            >
              {Number(selectedEntry.amount) > 0 ? "+" : "\u2212"}
              {formatWholeMoney(Math.abs(Number(selectedEntry.amount)), 2)}
            </div>
            <div className="zc-kv">
              <span>Occurred</span>
              <b>{formatIsoWeekday(selectedEntry.occurred_on)}</b>
            </div>
            {selectedEntry.posted_on ? (
              <div className="zc-kv">
                <span>Posted</span>
                <b>{formatIsoWeekday(selectedEntry.posted_on)}</b>
              </div>
            ) : null}
            <div className="zc-kv">
              <span>Account</span>
              <b>{account?.name || "—"}</b>
            </div>
            <div className="zc-kv">
              <span>Status</span>
              <b>{ledgerStatusLabel(selectedEntry)}</b>
            </div>
            <div className="zc-kv">
              <span>Category</span>
              <b>{categoryOf(selectedEntry)}</b>
            </div>
            {selectedEntry.splits?.length > 1 ? (
              <div data-testid="tx-splits">
                <div className="zc-dsec">Splits</div>
                {selectedEntry.splits.map((sp, idx) => (
                  <div key={`${sp.category}-${idx}`} className="zc-kv">
                    <span>{sp.category}</span>
                    <b className="zc-num">{formatWholeMoney(Number(sp.amount), 2)}</b>
                  </div>
                ))}
              </div>
            ) : null}
            {selectedEntry.memo ? (
              <div className="zc-kv">
                <span>Memo</span>
                <b>{selectedEntry.memo}</b>
              </div>
            ) : null}

            {canWrite ? (
              <>
                <div className="zc-dsec">Recategorize</div>
                <select
                  className="zc-sel"
                  aria-label="Category"
                  value={quickCat}
                  onChange={(e) => setQuickCat(e.target.value)}
                >
                  <option value="">Uncategorized</option>
                  {categoryNames.map((cat) => (
                    <option key={cat} value={cat}>
                      {cat}
                    </option>
                  ))}
                </select>
                {formError ? (
                  <p role="alert" className="zc-note zc-hib">
                    {formError}
                  </p>
                ) : null}
                <div className="zc-tools">
                  <button
                    type="button"
                    className="zc-tact primary"
                    disabled={saving}
                    onClick={saveQuickCategory}
                  >
                    {saving ? "Saving…" : "Save category"}
                  </button>
                  <button
                    type="button"
                    className="zc-tact"
                    onClick={() => openEdit(selectedEntry)}
                  >
                    Edit details
                  </button>
                  <button
                    type="button"
                    className="zc-tact"
                    onClick={() => requestDelete(selectedEntry)}
                  >
                    Delete
                  </button>
                </div>
              </>
            ) : null}
          </>
        ) : null}
      </SideDrawer>

      {/* Add / Edit Transaction Side Drawer */}
      <SideDrawer
        open={drawerMode === "add" || drawerMode === "edit"}
        eyebrow="Register"
        title={drawerMode === "edit" ? "Edit transaction" : "Add transaction"}
        onClose={() => {
          setDrawerMode(null);
          setFormError("");
        }}
        testId="tx-edit-drawer"
      >
        <form onSubmit={saveForm}>
          <div className="zc-seg zc-wide" role="group" aria-label="Transaction direction">
            <button
              type="button"
              aria-pressed={amountDirection === "out"}
              onClick={() => setAmountDirection("out")}
            >
              Outflow (−)
            </button>
            <button
              type="button"
              aria-pressed={amountDirection === "in"}
              onClick={() => setAmountDirection("in")}
            >
              Inflow (+)
            </button>
          </div>
          <div className="zc-field">
            <label htmlFor="tx-payee">Payee</label>
            <input
              id="tx-payee"
              className="zc-input"
              required
              value={form.payee}
              onChange={(e) => setForm({ ...form, payee: e.target.value })}
            />
          </div>
          <div className="zc-field">
            <label htmlFor="tx-amount">Amount</label>
            <input
              id="tx-amount"
              className="zc-input"
              inputMode="decimal"
              required
              value={form.amount}
              onChange={(e) => setForm({ ...form, amount: e.target.value })}
            />
          </div>
          <div className="zc-field">
            <label htmlFor="tx-date">Occurred on</label>
            <input
              id="tx-date"
              type="date"
              className="zc-input"
              required
              value={form.occurred_on}
              onChange={(e) => {
                const occurredOn = e.target.value;
                setForm((cur) => {
                  const next = { ...cur, occurred_on: occurredOn };
                  if (drawerMode === "add" && !statusTouched && /^\d{4}-\d{2}-\d{2}$/.test(occurredOn)) {
                    next.status = occurredOn <= todayIso() ? "cleared" : "planned";
                    if (next.status === "cleared") next.processing = false;
                  }
                  return next;
                });
              }}
            />
          </div>
          <div className="zc-field">
            <label htmlFor="tx-status">Status</label>
            <select
              id="tx-status"
              className="zc-sel"
              value={form.status}
              onChange={(e) => {
                setStatusTouched(true);
                setForm({
                  ...form,
                  status: e.target.value,
                  processing: e.target.value === "cleared" ? false : form.processing,
                });
              }}
            >
              <option value="cleared">Cleared</option>
              <option value="planned">Planned</option>
            </select>
          </div>
          {form.status === "planned" ? (
            <label
              style={{
                display: "flex",
                alignItems: "center",
                gap: 8,
                marginTop: 12,
                fontSize: 14,
                fontWeight: 600,
              }}
            >
              <input
                type="checkbox"
                checked={Boolean(form.processing)}
                onChange={(e) => setForm({ ...form, processing: e.target.checked })}
              />
              Processing (pending at bank)
            </label>
          ) : null}
          <div className="zc-field">
            <label htmlFor="tx-cat-edit">Category</label>
            <select
              id="tx-cat-edit"
              className="zc-sel"
              value={form.category}
              onChange={(e) => setForm({ ...form, category: e.target.value })}
            >
              <option value="">Uncategorized</option>
              {categoryNames.map((cat) => (
                <option key={cat} value={cat}>
                  {cat}
                </option>
              ))}
            </select>
          </div>
          <div className="zc-field">
            <label htmlFor="tx-memo">Memo</label>
            <input
              id="tx-memo"
              className="zc-input"
              value={form.memo}
              onChange={(e) => setForm({ ...form, memo: e.target.value })}
            />
          </div>
          {debts.length > 0 ? (
            <div className="zc-field">
              <label htmlFor="tx-debt">Applies to debt</label>
              <select
                id="tx-debt"
                className="zc-sel"
                value={form.debt_id}
                onChange={(e) => setForm({ ...form, debt_id: e.target.value })}
              >
                <option value="">None</option>
                {debts.map((d) => (
                  <option key={d.id} value={String(d.id)}>
                    {d.name}
                  </option>
                ))}
              </select>
            </div>
          ) : null}
          {accounts.length > 1 ? (
            <div className="zc-field">
              <label htmlFor="tx-xfer">Transfer account</label>
              <select
                id="tx-xfer"
                className="zc-sel"
                value={form.transfer_account_id}
                onChange={(e) => setForm({ ...form, transfer_account_id: e.target.value })}
              >
                <option value="">Not a transfer</option>
                {accounts
                  .filter((a) => String(a.id) !== String(form.account_id || account?.id))
                  .map((a) => (
                    <option key={a.id} value={String(a.id)}>
                      {a.name}
                    </option>
                  ))}
              </select>
            </div>
          ) : null}
          {formError ? (
            <p role="alert" className="zc-note zc-hib">
              {formError}
            </p>
          ) : null}
          <div className="zc-tools">
            <button type="submit" className="zc-tact primary" disabled={saving}>
              {saving ? "Saving…" : "Save transaction"}
            </button>
          </div>
        </form>
      </SideDrawer>
    </section>
  );
}

function FragmentRows({ showDay, dayLabel, entry, category, accountLabel, amt, onOpen }) {
  return (
    <>
      {showDay ? (
        <tr>
          <td colSpan={4} className="zc-day">
            {dayLabel}
          </td>
        </tr>
      ) : null}
      <tr
        className="zc-tx"
        data-testid={`ledger-row-${entry.id}`}
        tabIndex={0}
        onClick={onOpen}
        onKeyDown={(e) => {
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            onOpen();
          }
        }}
      >
        <td style={{ fontWeight: 600 }}>{entry.payee || "Untitled"}</td>
        <td className="hideS zc-cat">{category}</td>
        <td className="hideS zc-cat">{accountLabel}</td>
        <td className={`zc-r${amt > 0 ? " zc-pos" : ""}`}>
          {amt > 0 ? "+" : "\u2212"}
          {formatWholeMoney(Math.abs(amt), 2)}
        </td>
      </tr>
    </>
  );
}

export default function LedgerPage() {
  return (
    <EnsureRunwayProvider>
      <LedgerScreenInner />
    </EnsureRunwayProvider>
  );
}
