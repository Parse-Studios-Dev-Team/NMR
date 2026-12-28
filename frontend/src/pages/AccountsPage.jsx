import { useEffect, useRef, useState } from "react";
import useSWR, { mutate } from "swr";
import { accountNameError } from "../accountName.js";
import { plainApiDetail } from "../apiDetail.js";
import { moneyFieldError } from "../assignedAmount.js";
import {
  USER_MANAGERS,
  canExportSnapshot,
  canWriteLedger,
  canWriteStatement,
  manageUserRoles,
} from "../auth/roles.js";
import { formatMoney } from "../formatMoney.js";
import { useSelectedAccount } from "../hooks/useSelectedAccount.js";
import { useConnection } from "../offline/ConnectionContext.jsx";
import { cashBalancePresentation, labeledBalances } from "../round4/pulse.js";
import { formatWholeMoney } from "../runwayMath.js";
import api, { swrAuthFetcher } from "../utils/apiClient.js";
import { EnsureRunwayProvider, useRunway } from "../zeroChrome/RunwayContext.jsx";
import SideDrawer from "../zeroChrome/SideDrawer.jsx";

const emptyCreate = { name: "", type: "checking", opening_balance: "", opening_as_of: "" };
const emptyStatement = { period_end: "", ending_balance: "" };
const emptyExport = { accountIds: [], asOf: "", dateFrom: "", dateTo: "" };
const emptyUser = { username: "", email: "", password: "", role: "viewer", accountIds: [] };

function formatType(type) {
  const raw = String(type || "account").replaceAll("_", " ").trim();
  return raw ? raw.charAt(0).toUpperCase() + raw.slice(1).toLowerCase() : "Account";
}

function openingBalanceError(amount, asOf) {
  const trimmed = String(amount ?? "").trim();
  const day = String(asOf ?? "").trim();
  if (!trimmed && !day) return "";
  if (!trimmed || !day) return "Enter the opening balance and the as-of date together.";
  return moneyFieldError(trimmed, { allowZero: true, required: true });
}

function statementGapSentence(gap) {
  const amount = Number(gap);
  if (!Number.isFinite(amount) || amount === 0) {
    return "This statement matches the books.";
  }
  const money = formatMoney(Math.abs(amount));
  if (amount > 0) {
    return `The statement is ${money} higher than the cleared book balance.`;
  }
  return `The books are ${money} higher than this statement.`;
}

function sameAccountIds(left, right) {
  const a = [...(left ?? [])].map(Number).sort((x, y) => x - y);
  const b = [...(right ?? [])].map(Number).sort((x, y) => x - y);
  return a.length === b.length && a.every((id, index) => id === b[index]);
}

function orderedAccountIds(accounts, selected) {
  const selectedSet = new Set((selected ?? []).map(Number));
  const visible = accounts.map((account) => account.id).filter((id) => selectedSet.has(id));
  const visibleSet = new Set(visible);
  const hidden = [...selectedSet].filter((id) => !visibleSet.has(id));
  return [...visible, ...hidden];
}

function downloadBlob(data, filename, type) {
  const blob = data instanceof Blob ? data : new Blob([data], { type });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
}

function AccountRow({ item, canWrite, onEdit, onStatement, onArchive }) {
  const { data: balance } = useSWR(
    item.active === false ? null : `/api/accounts/${item.id}/balance`,
    swrAuthFetcher,
  );
  const lines = labeledBalances(balance);
  const balNum = Number(balance?.available);
  const presentation = cashBalancePresentation(item, balance);

  return (
    <div className="zc-acct" data-testid={`account-row-${item.id}`}>
      <div>
        <div className="zc-nm">
          {item.name}
          {item.active === false ? (
            <span className="zc-note" style={{ marginLeft: 10 }}>
              Archived
            </span>
          ) : null}
        </div>
        <div className="zc-sub">
          {formatType(item.type)} ·{" "}
          {lines
            .map(([label, val]) => `${label} ${val == null ? "—" : formatMoney(val)}`)
            .join(" · ")}
        </div>
      </div>
      <div
        className={`zc-bal zc-num${Number.isFinite(balNum) && balNum < 0 ? " zc-hib" : ""}`}
        data-testid={`available-${item.id}`}
      >
        {item.active === false ? "—" : presentation.label}
      </div>
      <div className="zc-imp">
        {canWrite && item.active !== false ? (
          <div style={{ display: "flex", gap: 6, justifyContent: "flex-end", flexWrap: "wrap" }}>
            <button type="button" className="zc-pill" onClick={() => onStatement(item)}>
              Statement
            </button>
            <button type="button" className="zc-pill" onClick={() => onEdit(item)}>
              Edit
            </button>
            <button type="button" className="zc-pill" onClick={() => onArchive(item)}>
              Archive
            </button>
          </div>
        ) : (
          <span>Local file import</span>
        )}
      </div>
    </div>
  );
}

function UserManageCard({ item, me, accounts, readOnly, onPatch }) {
  const [email, setEmail] = useState(item.email);
  const [role, setRole] = useState(item.role);
  const [accountIds, setAccountIds] = useState(item.account_ids ?? []);
  const [saving, setSaving] = useState(false);
  const [actionError, setActionError] = useState("");
  const accountKey = (item.account_ids ?? []).join(",");
  const accountsDirty = !sameAccountIds(accountIds, item.account_ids);
  const dirty = email !== item.email || role !== item.role || accountsDirty;

  useEffect(() => {
    setEmail(item.email);
    setRole(item.role);
    setAccountIds(item.account_ids ?? []);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [item.email, item.role, accountKey]);

  async function save() {
    const body = {};
    if (email !== item.email) body.email = email;
    if (role !== item.role) body.role = role;
    if (accountsDirty) body.account_ids = orderedAccountIds(accounts, accountIds);
    if (!Object.keys(body).length) return;
    setSaving(true);
    setActionError("");
    try {
      await onPatch(item.id, body);
    } catch (err) {
      setActionError(plainApiDetail(err?.response?.data?.detail, "Could not update this user."));
    } finally {
      setSaving(false);
    }
  }

  async function toggleActive() {
    setActionError("");
    try {
      await onPatch(item.id, { is_active: !item.is_active });
    } catch (err) {
      setActionError(plainApiDetail(err?.response?.data?.detail, "Could not update this user."));
    }
  }

  return (
    <div
      data-testid={`user-row-${item.id}`}
      style={{
        padding: "14px 0",
        borderBottom: "1px solid var(--hair)",
        display: "grid",
        gap: 10,
      }}
    >
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline" }}>
        <b>{item.username}</b>
        <span className="zc-tag2">{item.is_active ? "Active" : "Inactive"}</span>
      </div>
      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
        <div className="zc-field" style={{ marginTop: 0 }}>
          <label htmlFor={`u-email-${item.id}`}>Email</label>
          <input
            id={`u-email-${item.id}`}
            type="email"
            className="zc-input"
            value={email}
            disabled={readOnly}
            onChange={(e) => setEmail(e.target.value)}
          />
        </div>
        <div className="zc-field" style={{ marginTop: 0 }}>
          <label htmlFor={`u-role-${item.id}`}>Role</label>
          <select
            id={`u-role-${item.id}`}
            className="zc-sel"
            value={role}
            disabled={readOnly}
            onChange={(e) => setRole(e.target.value)}
          >
            {manageUserRoles(me?.role, item.role).map((opt) => (
              <option key={opt} value={opt}>
                {opt}
              </option>
            ))}
          </select>
        </div>
      </div>
      {accounts.length > 0 ? (
        <div data-testid={`grant-accounts-${item.id}`} style={{ display: "grid", gap: 4 }}>
          {(item.account_ids ?? []).length === 0 ? (
            <span className="zc-note zc-hib" style={{ margin: 0 }}>
              No accounts
            </span>
          ) : null}
          {accounts.map((acct) => (
            <label key={acct.id} style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 13.5 }}>
              <input
                type="checkbox"
                checked={accountIds.includes(acct.id)}
                disabled={readOnly}
                onChange={() => {
                  setActionError("");
                  setAccountIds((cur) =>
                    cur.includes(acct.id) ? cur.filter((id) => id !== acct.id) : [...cur, acct.id],
                  );
                }}
              />
              {acct.name}
            </label>
          ))}
        </div>
      ) : null}
      {actionError ? (
        <p role="alert" className="zc-note zc-hib" style={{ margin: 0 }}>
          {actionError}
        </p>
      ) : null}
      {!readOnly ? (
        <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
          <button type="button" className="zc-pill" onClick={toggleActive}>
            {item.is_active ? "Deactivate" : "Reactivate"}
          </button>
          {dirty ? (
            <button type="button" className="zc-tact primary" disabled={saving} onClick={save}>
              Save
            </button>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

function AccountsScreenInner() {
  const runway = useRunway();
  const { accounts, account, setAccountId } = useSelectedAccount();
  const { readOnly } = useConnection();
  const { data: me } = useSWR("/api/auth/me", swrAuthFetcher);
  const { data: usersData, mutate: mutateUsers } = useSWR(
    USER_MANAGERS.has(me?.role) ? "/api/admin/users" : null,
    swrAuthFetcher,
  );

  const canManageUsers = USER_MANAGERS.has(me?.role);
  const canExport = canExportSnapshot(me?.role);
  const canWrite = canWriteLedger(me?.role) && !readOnly;
  const canRecordStatement = canWriteStatement(me?.role) && !readOnly;

  const [drawer, setDrawer] = useState(null); // "create" | "edit" | "statement" | "export" | "users"
  const [editingAccount, setEditingAccount] = useState(null);
  const [form, setForm] = useState(emptyCreate);
  const [formError, setFormError] = useState("");
  const [statementAccount, setStatementAccount] = useState(null);
  const [statement, setStatement] = useState(emptyStatement);
  const [review, setReview] = useState(null);
  const [statementBusy, setStatementBusy] = useState(false);
  const [statementError, setStatementError] = useState("");
  const [exportForm, setExportForm] = useState(emptyExport);
  const [addingUser, setAddingUser] = useState(false);
  const [userForm, setUserForm] = useState(emptyUser);
  const signedExportRef = useRef(null);

  const targetStatementAccount = statementAccount || account;
  const users = usersData?.users ?? [];
  const grantMissing = accounts.length > 0 && userForm.accountIds.length === 0;

  function closeDrawer() {
    setDrawer(null);
    setEditingAccount(null);
    setForm(emptyCreate);
    setFormError("");
    setStatement(emptyStatement);
    setReview(null);
    setStatementError("");
    setAddingUser(false);
    setUserForm(emptyUser);
    signedExportRef.current = null;
  }

  async function saveAccount(event) {
    event.preventDefault();
    const nameErr = accountNameError(form.name);
    if (nameErr) {
      setFormError(nameErr);
      return;
    }
    const openErr = openingBalanceError(form.opening_balance, form.opening_as_of);
    if (openErr) {
      setFormError(openErr);
      return;
    }
    if (
      drawer === "edit"
      && editingAccount?.first_statement_on
      && form.opening_as_of
      && form.opening_as_of >= editingAccount.first_statement_on
    ) {
      setFormError(`Opening date must be before the first statement (${editingAccount.first_statement_on}).`);
      return;
    }
    setFormError("");
    const body = { name: form.name.trim(), type: form.type };
    if (String(form.opening_balance).trim()) {
      body.opening_balance = String(form.opening_balance).trim();
      body.opening_as_of = form.opening_as_of;
    } else if (drawer === "edit") {
      body.opening_balance = null;
      body.opening_as_of = null;
    }
    try {
      if (drawer === "edit" && editingAccount) {
        await api.patch(`/api/accounts/${editingAccount.id}`, body);
        runway?.showToast(`Updated ${body.name}`);
      } else {
        await api.post("/api/accounts", body);
        runway?.showToast(`Created ${body.name}`);
      }
      closeDrawer();
      await mutate("/api/accounts");
      await runway?.refreshAll();
    } catch (err) {
      setFormError(plainApiDetail(err?.response?.data?.detail, "Could not save account."));
    }
  }

  async function handleArchive(item) {
    try {
      await api.post(`/api/accounts/${item.id}/archive`);
      await mutate("/api/accounts");
      await runway?.refreshAll();
      runway?.showToast(`Archived ${item.name}`);
    } catch (err) {
      runway?.showToast(plainApiDetail(err?.response?.data?.detail, "Could not archive account."));
    }
  }

  async function previewStatement() {
    const res = await api.post("/api/statements/preview", {
      account_id: targetStatementAccount.id,
      period_end: statement.period_end,
      ending_balance: statement.ending_balance,
    });
    return res.data;
  }

  async function handleMarkCleared(entry) {
    if (!targetStatementAccount || statementBusy) return;
    setStatementBusy(true);
    setStatementError("");
    try {
      await api.patch(`/api/ledger/${entry.id}`, {
        status: "cleared",
        posted_on: entry.occurred_on,
        processing: false,
      });
      setReview(await previewStatement());
      await mutate(`/api/accounts/${targetStatementAccount.id}/balance`);
    } catch {
      setStatementError("Could not mark that item cleared.");
    } finally {
      setStatementBusy(false);
    }
  }

  async function handleStatementSubmit(event) {
    event.preventDefault();
    if (!targetStatementAccount || statementBusy) return;
    if (
      targetStatementAccount.opening_as_of
      && statement.period_end
      && statement.period_end <= targetStatementAccount.opening_as_of
    ) {
      setStatementError(
        `Statement date must be after the opening date (${targetStatementAccount.opening_as_of}).`,
      );
      return;
    }
    setStatementBusy(true);
    setStatementError("");
    try {
      if (!review) {
        const preview = await previewStatement();
        const gap = Number(preview.gap);
        if (Number.isFinite(gap) && gap !== 0) {
          setReview(preview);
          return;
        }
      }
      await api.post("/api/statements", {
        account_id: targetStatementAccount.id,
        period_end: statement.period_end,
        ending_balance: statement.ending_balance,
      });
      await mutate(`/api/accounts/${targetStatementAccount.id}/balance`);
      await runway?.refreshAll();
      runway?.showToast(`Recorded statement for ${targetStatementAccount.name}`);
      closeDrawer();
    } catch (err) {
      setStatementError(plainApiDetail(err?.response?.data?.detail, "Could not record statement."));
    } finally {
      setStatementBusy(false);
    }
  }

  async function signedExportDocument() {
    const body = { account_ids: exportForm.accountIds };
    if (exportForm.asOf) body.as_of = exportForm.asOf;
    if (exportForm.dateFrom && exportForm.dateTo) {
      body.date_from = exportForm.dateFrom;
      body.date_to = exportForm.dateTo;
    }
    const key = JSON.stringify(body);
    if (signedExportRef.current?.key === key) {
      return signedExportRef.current.promise;
    }
    const promise = api.post("/api/export", { ...body, format: "json" }).then((res) => res.data);
    signedExportRef.current = { key, promise };
    try {
      return await promise;
    } catch (err) {
      if (signedExportRef.current?.promise === promise) {
        signedExportRef.current = null;
      }
      throw err;
    }
  }

  async function downloadExport(format) {
    const doc = await signedExportDocument();
    if (format === "pdf") {
      const pdf = await api.post("/api/export/pdf", doc, { responseType: "blob" });
      downloadBlob(pdf.data, "nmr-snapshot.pdf", "application/pdf");
      return;
    }
    downloadBlob(JSON.stringify(doc, null, 2), "nmr-snapshot.json", "application/json");
  }

  async function patchUser(id, body) {
    await api.patch(`/api/admin/users/${id}`, body);
    await mutateUsers();
  }

  return (
    <section className="zc-screen" id="s-accounts" data-testid="accounts-page">
      <p className="zc-eyebrow">Accounts · local only</p>
      <h2 className="zc-title">Your accounts, from your files</h2>
      <p className="zc-lead">
        Balances come only from CSV, OFX or QFX files you import yourself. No More Regret never links to a bank and never asks for bank credentials.
      </p>

      <div className="zc-lanes" id="acctList" style={{ marginTop: 22 }}>
        {accounts.length === 0 ? (
          <p className="zc-note">No accounts yet. Create an account or import a statement file.</p>
        ) : (
          accounts.map((item) => (
            <AccountRow
              key={item.id}
              item={item}
              canWrite={canWrite}
              onEdit={(target) => {
                setEditingAccount(target);
                setForm({
                  name: target.name,
                  type: target.type,
                  opening_balance: target.opening_balance ?? "",
                  opening_as_of: target.opening_as_of ?? "",
                });
                setFormError("");
                setDrawer("edit");
              }}
              onStatement={(target) => {
                setStatementAccount(target);
                setAccountId(String(target.id));
                setStatement(emptyStatement);
                setReview(null);
                setStatementError("");
                setDrawer("statement");
              }}
              onArchive={handleArchive}
            />
          ))
        )}
      </div>

      <div className="zc-tools">
        <button
          type="button"
          className="zc-tact primary"
          onClick={() => runway?.openDrawer("import")}
        >
          Import a local file
        </button>
        {canWrite ? (
          <button
            type="button"
            className="zc-tact"
            onClick={() => {
              setForm(emptyCreate);
              setFormError("");
              setDrawer("create");
            }}
          >
            New account
          </button>
        ) : null}
        {canRecordStatement && account ? (
          <button
            type="button"
            className="zc-tact"
            onClick={() => {
              setStatementAccount(account);
              setStatement(emptyStatement);
              setReview(null);
              setStatementError("");
              setDrawer("statement");
            }}
          >
            Record statement
          </button>
        ) : null}
        {canExport && !readOnly && accounts.length > 0 ? (
          <button
            type="button"
            className="zc-tact"
            onClick={() => {
              setExportForm({ ...emptyExport, accountIds: accounts.map((a) => a.id) });
              signedExportRef.current = null;
              setDrawer("export");
            }}
          >
            Export snapshot
          </button>
        ) : null}
        {canManageUsers ? (
          <button type="button" className="zc-tact" onClick={() => setDrawer("users")}>
            Manage users
          </button>
        ) : null}
        <span className="zc-note" style={{ margin: 0 }}>
          <span className="zc-fmt">CSV</span>
          <span className="zc-fmt">OFX</span>
          <span className="zc-fmt">QFX</span> only
        </span>
      </div>

      {/* Create / Edit Account Drawer */}
      <SideDrawer
        open={drawer === "create" || drawer === "edit"}
        eyebrow="Account"
        title={drawer === "edit" ? `Edit ${editingAccount?.name || "account"}` : "New account"}
        onClose={closeDrawer}
        testId="account-form-drawer"
      >
        <form onSubmit={saveAccount}>
          <div className="zc-field">
            <label htmlFor="ac-name">Name</label>
            <input
              id="ac-name"
              className="zc-input"
              required
              placeholder="e.g. Reserve Savings"
              value={form.name}
              onChange={(e) => setForm({ ...form, name: e.target.value })}
            />
          </div>
          <div className="zc-field">
            <label htmlFor="ac-type">Type</label>
            <select
              id="ac-type"
              className="zc-sel"
              value={form.type}
              onChange={(e) => setForm({ ...form, type: e.target.value })}
            >
              <option value="checking">Checking</option>
              <option value="savings">Savings</option>
              <option value="cash">Cash</option>
            </select>
          </div>
          <div className="zc-field">
            <label htmlFor="ac-open">Opening balance (optional)</label>
            <input
              id="ac-open"
              className="zc-input"
              inputMode="decimal"
              value={form.opening_balance}
              onChange={(e) => setForm({ ...form, opening_balance: e.target.value })}
            />
          </div>
          <div className="zc-field">
            <label htmlFor="ac-asof">As of date</label>
            <input
              id="ac-asof"
              type="date"
              className="zc-input"
              value={form.opening_as_of}
              onChange={(e) => setForm({ ...form, opening_as_of: e.target.value })}
            />
          </div>
          {formError ? (
            <p role="alert" className="zc-note zc-hib">
              {formError}
            </p>
          ) : null}
          <div className="zc-tools">
            <button type="submit" className="zc-tact primary">
              {drawer === "edit" ? "Save account" : "Create account"}
            </button>
          </div>
        </form>
      </SideDrawer>

      {/* Record Statement Drawer */}
      <SideDrawer
        open={drawer === "statement"}
        eyebrow="Reconcile"
        title="Record statement"
        onClose={closeDrawer}
        testId="statement-drawer"
      >
        <form onSubmit={handleStatementSubmit}>
          <div className="zc-kv">
            <span>Account</span>
            <b>{targetStatementAccount?.name || "—"}</b>
          </div>
          <div className="zc-field">
            <label htmlFor="st-end">Period end</label>
            <input
              id="st-end"
              type="date"
              className="zc-input"
              required
              value={statement.period_end}
              onChange={(e) => {
                setStatement({ ...statement, period_end: e.target.value });
                setReview(null);
                setStatementError("");
              }}
            />
          </div>
          <div className="zc-field">
            <label htmlFor="st-bal">Ending balance</label>
            <input
              id="st-bal"
              className="zc-input"
              inputMode="decimal"
              required
              value={statement.ending_balance}
              onChange={(e) => {
                setStatement({ ...statement, ending_balance: e.target.value });
                setReview(null);
                setStatementError("");
              }}
            />
          </div>
          {review ? (
            <div data-testid="reconciliation" style={{ marginTop: 16 }}>
              <p className="zc-note" data-testid="recon-gap-sentence" style={{ color: "var(--ink)", fontWeight: 600 }}>
                {statementGapSentence(review.gap)}
              </p>
              <div className="zc-kv">
                <span>Statement ending</span>
                <b className="zc-num">{formatMoney(review.ending_balance)}</b>
              </div>
              <div className="zc-kv">
                <span>Book available</span>
                <b className="zc-num">{formatMoney(review.available)}</b>
              </div>
              <div className="zc-kv">
                <span>Gap</span>
                <b className="zc-num zc-hib">{formatMoney(review.gap)}</b>
              </div>
              {(review.unmatched_planned || []).map((entry) => (
                <div key={entry.id || `${entry.payee}-${entry.amount}`} className="zc-kv">
                  <span>
                    {entry.payee} {formatMoney(entry.amount)}
                  </span>
                  <button
                    type="button"
                    className="zc-pill"
                    disabled={statementBusy}
                    onClick={() => handleMarkCleared(entry)}
                  >
                    Mark cleared
                  </button>
                </div>
              ))}
              {(review.likely_duplicates || []).map((pair) => (
                <p key={`${pair.id_a}-${pair.id_b}`} className="zc-note zc-cit">
                  Likely duplicate {formatMoney(pair.amount)} on {pair.occurred_on}
                </p>
              ))}
              {Number(review.gap) !== 0 ? (
                <p className="zc-note" data-testid="adjustment-note">
                  Recording this statement adds a cleared Bank balance correction row of{" "}
                  {formatWholeMoney(Number(review.gap), 2)}.
                </p>
              ) : null}
            </div>
          ) : null}
          {statementError ? (
            <p role="alert" className="zc-note zc-hib">
              {statementError}
            </p>
          ) : null}
          <div className="zc-tools">
            <button type="submit" className="zc-tact primary" disabled={statementBusy}>
              {review ? "Record statement" : "Preview statement"}
            </button>
            {review ? (
              <button type="button" className="zc-tact" disabled={statementBusy} onClick={closeDrawer}>
                Cancel
              </button>
            ) : null}
          </div>
        </form>
      </SideDrawer>

      {/* Export Snapshot Drawer */}
      <SideDrawer
        open={drawer === "export"}
        eyebrow="Snapshot"
        title="Export snapshot"
        onClose={closeDrawer}
        testId="export-drawer"
      >
        <p className="zc-note" style={{ marginTop: 0 }}>
          This is a signed file you save locally. There is no live share link.
        </p>
        <div className="zc-dsec">Accounts</div>
        {accounts.map((item) => (
          <label
            key={item.id}
            style={{ display: "flex", alignItems: "center", gap: 8, padding: "6px 0", fontSize: 14.5 }}
          >
            <input
              type="checkbox"
              checked={exportForm.accountIds.includes(item.id)}
              onChange={() =>
                setExportForm((cur) => ({
                  ...cur,
                  accountIds: cur.accountIds.includes(item.id)
                    ? cur.accountIds.filter((id) => id !== item.id)
                    : [...cur.accountIds, item.id],
                }))
              }
            />
            {item.name}
          </label>
        ))}
        <div className="zc-field">
          <label htmlFor="ex-asof">As of</label>
          <input
            id="ex-asof"
            type="date"
            className="zc-input"
            value={exportForm.asOf}
            onChange={(e) => setExportForm({ ...exportForm, asOf: e.target.value })}
          />
        </div>
        <div className="zc-tools">
          <button
            type="button"
            className="zc-tact primary"
            disabled={!exportForm.accountIds.length}
            onClick={() => downloadExport("pdf")}
          >
            Download PDF
          </button>
          <button
            type="button"
            className="zc-tact"
            disabled={!exportForm.accountIds.length}
            onClick={() => downloadExport("json")}
          >
            Download JSON
          </button>
        </div>
      </SideDrawer>

      {/* Manage Users Drawer */}
      <SideDrawer
        open={drawer === "users"}
        eyebrow="Household"
        title={addingUser ? "Add user" : "Users"}
        onClose={closeDrawer}
        testId="users-drawer"
      >
        {addingUser ? (
          <form
            onSubmit={async (event) => {
              event.preventDefault();
              if (grantMissing) return;
              await api.post("/api/admin/users", {
                username: userForm.username,
                email: userForm.email,
                password: userForm.password,
                role: userForm.role,
                account_ids: orderedAccountIds(accounts, userForm.accountIds),
              });
              setAddingUser(false);
              setUserForm(emptyUser);
              await mutateUsers();
              runway?.showToast(`Added ${userForm.username}`);
            }}
          >
            <div className="zc-field">
              <label htmlFor="u-name">Username</label>
              <input
                id="u-name"
                className="zc-input"
                required
                value={userForm.username}
                onChange={(e) => setUserForm({ ...userForm, username: e.target.value })}
              />
            </div>
            <div className="zc-field">
              <label htmlFor="u-email">Email</label>
              <input
                id="u-email"
                type="email"
                className="zc-input"
                required
                value={userForm.email}
                onChange={(e) => setUserForm({ ...userForm, email: e.target.value })}
              />
            </div>
            <div className="zc-field">
              <label htmlFor="u-pass">Password</label>
              <input
                id="u-pass"
                type="password"
                className="zc-input"
                required
                value={userForm.password}
                onChange={(e) => setUserForm({ ...userForm, password: e.target.value })}
              />
            </div>
            <div className="zc-field">
              <label htmlFor="u-role">Role</label>
              <select
                id="u-role"
                className="zc-sel"
                value={userForm.role}
                onChange={(e) => setUserForm({ ...userForm, role: e.target.value })}
              >
                {manageUserRoles(me?.role).map((role) => (
                  <option key={role} value={role}>
                    {role}
                  </option>
                ))}
              </select>
            </div>
            {accounts.length > 0 ? (
              <div style={{ marginTop: 14, display: "grid", gap: 6 }}>
                <div className="zc-dsec" style={{ marginTop: 0 }}>
                  Household accounts
                </div>
                {accounts.map((acct) => (
                  <label key={acct.id} style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 14 }}>
                    <input
                      type="checkbox"
                      checked={userForm.accountIds.includes(acct.id)}
                      onChange={() =>
                        setUserForm((cur) => ({
                          ...cur,
                          accountIds: cur.accountIds.includes(acct.id)
                            ? cur.accountIds.filter((id) => id !== acct.id)
                            : [...cur.accountIds, acct.id],
                        }))
                      }
                    />
                    {acct.name}
                  </label>
                ))}
              </div>
            ) : null}
            {grantMissing ? (
              <p role="alert" className="zc-note zc-hib">
                Select at least one household account.
              </p>
            ) : null}
            <div className="zc-tools">
              <button type="submit" className="zc-tact primary" disabled={grantMissing}>
                Add user
              </button>
              <button type="button" className="zc-tact" onClick={() => setAddingUser(false)}>
                Back
              </button>
            </div>
          </form>
        ) : users.length === 0 ? (
          <div data-testid="users-empty">
            <p className="zc-note" style={{ marginTop: 0 }}>
              No users yet. Add someone to this household and they will show up here.
            </p>
            {!readOnly ? (
              <div className="zc-tools">
                <button
                  type="button"
                  className="zc-tact primary"
                  onClick={() => {
                    setUserForm({ ...emptyUser, accountIds: accounts.map((a) => a.id) });
                    setAddingUser(true);
                  }}
                >
                  Add user
                </button>
              </div>
            ) : null}
          </div>
        ) : (
          <>
            {users.map((u) => (
              <UserManageCard
                key={u.id}
                item={u}
                me={me}
                accounts={accounts}
                readOnly={readOnly}
                onPatch={patchUser}
              />
            ))}
            {!readOnly ? (
              <div className="zc-tools">
                <button
                  type="button"
                  className="zc-tact primary"
                  onClick={() => {
                    setUserForm({ ...emptyUser, accountIds: accounts.map((a) => a.id) });
                    setAddingUser(true);
                  }}
                >
                  Add user
                </button>
              </div>
            ) : null}
          </>
        )}
      </SideDrawer>
    </section>
  );
}

export default function AccountsPage() {
  return (
    <EnsureRunwayProvider>
      <AccountsScreenInner />
    </EnsureRunwayProvider>
  );
}
