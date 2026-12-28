import { useEffect, useMemo, useState } from "react";
import useSWR from "swr";
import {
  NO_GATE_BEST_FOR,
  privacyGateConfigText,
  readPrivacyGatePreference,
  writePrivacyGatePreference,
} from "../privacyGate.js";
import { swrAuthFetcher } from "../utils/apiClient.js";

const TIERS = [
  {
    id: "full",
    name: "Full Gate",
    badge: "Masked & Read-Only",
    fit: "Recommended starting point",
    description:
      "Hides real merchant and payee names, memos, statuses, and exact days. Blocks all writes.",
    tradeoff: "Exact dollar amounts still show so math works, and the AI can't tell category names apart.",
  },
  {
    id: "partial",
    name: "Partial Gate",
    badge: "Account-Scoped Exact",
    fit: "Best for daily budgeting",
    description:
      "Real payees, exact dates, and cents stay inside the accounts you choose. Out-of-scope accounts stay blocked.",
    tradeoff: "The AI sees real merchant names, dates, and memos for the accounts you opt in.",
  },
  {
    id: "none",
    name: "No Gate",
    badge: "Direct / Full Access",
    fit: "Zero isolation",
    description: "Complete visibility and unrestricted writes across every account.",
    tradeoff: "Zero isolation. Every payee, memo, account, and write tool is exposed directly.",
    bestFor: NO_GATE_BEST_FOR,
  },
];

const COMPARE_COLUMNS = [
  { id: "full", title: "Full Gate" },
  { id: "partial", title: "Partial Gate" },
  { id: "none", title: "No Gate" },
];

const CELL_KIND_META = {
  blocked: { label: "Blocked", glyph: "⨯", className: "blocked" },
  masked: { label: "Masked", glyph: "◐", className: "masked" },
  scoped: { label: "Scoped", glyph: "◎", className: "scoped" },
  open: { label: "Open", glyph: "✓", className: "open" },
};

const COMPARE_ROWS = [
  {
    label: "Accounts AI can see",
    cells: {
      full: { kind: "masked", text: "Masked summary only" },
      partial: { kind: "scoped", text: 'Only accounts you check "In scope" (unchecked stay blocked)' },
      none: { kind: "open", text: "Every account in NMR" },
    },
  },
  {
    label: "Merchant names & memos",
    cells: {
      full: { kind: "blocked", text: "Hidden" },
      partial: { kind: "scoped", text: "In-scope accounts only" },
      none: { kind: "open", text: "All accounts" },
    },
  },
  {
    label: "Exact dollar amounts",
    cells: {
      full: { kind: "open", text: "Shown (so math works)" },
      partial: { kind: "scoped", text: "In-scope accounts" },
      none: { kind: "open", text: "All accounts" },
    },
  },
  {
    label: "Exact dates & categories",
    cells: {
      full: { kind: "masked", text: "Hidden / Masked" },
      partial: { kind: "scoped", text: "In-scope accounts only" },
      none: { kind: "open", text: "All accounts" },
    },
  },
  {
    label: "Writes (add / edit / delete)",
    cells: {
      full: { kind: "blocked", text: "Blocked (read-only)" },
      partial: { kind: "scoped", text: "Opted-in accounts only" },
      none: { kind: "open", text: "Unrestricted across every account" },
    },
  },
  {
    label: "Transfers to blocked accounts",
    cells: {
      full: { kind: "blocked", text: "Hidden" },
      partial: {
        kind: "scoped",
        text: 'Redacted automatically (payee → "Transfer", memo blanked, blocked account hidden)',
      },
      none: { kind: "open", text: "Fully visible (zero isolation)" },
    },
  },
  {
    label: "Best for",
    cells: {
      full: { kind: "masked", text: "Privacy-first read-only starting point" },
      partial: { kind: "scoped", text: "Daily budgeting while keeping other accounts walled off" },
      none: { kind: "open", text: NO_GATE_BEST_FOR },
    },
  },
];

function PrivacyCompareCell({ cell }) {
  const meta = CELL_KIND_META[cell.kind] || CELL_KIND_META.open;
  return (
    <span className="zc-privacy-compare-cell">
      <span className={`zc-privacy-compare-icon ${meta.className}`} aria-hidden="true" title={meta.label}>
        {meta.glyph}
      </span>
      <span className="zc-privacy-compare-text">{cell.text}</span>
    </span>
  );
}

export default function PrivacyGatePanel({ onSaved } = {}) {
  const stored = readPrivacyGatePreference();
  const { data } = useSWR("/api/accounts", swrAuthFetcher);
  const accounts = data?.accounts || [];
  const [tier, setTier] = useState(stored?.tier || "full");
  const [accountIds, setAccountIds] = useState(stored?.accountIds || []);
  const [savedNote, setSavedNote] = useState("");

  useEffect(() => {
    if (tier !== "partial" || accountIds.length > 0 || accounts.length === 0) {
      return;
    }
    setAccountIds(accounts.map((account) => Number(account.id)).filter((id) => Number.isInteger(id) && id > 0));
  }, [tier, accountIds.length, accounts]);

  const selected = useMemo(() => new Set(accountIds), [accountIds]);

  function toggleAccount(accountId) {
    setAccountIds((current) =>
      current.includes(accountId) ? current.filter((id) => id !== accountId) : [...current, accountId],
    );
    setSavedNote("");
  }

  function save() {
    const preference = writePrivacyGatePreference({
      tier,
      accountIds: tier === "partial" ? accountIds : [],
    });
    setSavedNote("Privacy Gate saved on this computer.");
    if (typeof onSaved === "function") {
      onSaved(preference);
    }
  }

  return (
    <div className="zc-privacy" data-testid="privacy-gate-panel">
      <fieldset className="zc-privacy-tiers">
        <legend>Privacy level</legend>
        {TIERS.map((item) => (
          <label
            key={item.id}
            className={`zc-privacy-tier${tier === item.id ? " on" : ""}`}
            data-tier={item.id}
          >
            <input
              type="radio"
              name="privacy-gate-tier"
              value={item.id}
              checked={tier === item.id}
              onChange={() => {
                setTier(item.id);
                setSavedNote("");
              }}
            />
            <span className="zc-privacy-copy">
              <span className="zc-privacy-head">
                <strong>{item.name}</strong>
                <span className="zc-tag">{item.badge}</span>
                <span className="zc-note">{item.fit}</span>
              </span>
              <span className="zc-note">{item.description}</span>
              {item.bestFor ? (
                <span className="zc-note">
                  <b>Best for:</b> {item.bestFor}
                </span>
              ) : null}
              <span className="zc-note">{item.tradeoff}</span>
            </span>
          </label>
        ))}
      </fieldset>
      <section className="zc-privacy-compare-wrap" aria-labelledby="privacy-gate-compare-heading">
        <h2 id="privacy-gate-compare-heading" className="zc-privacy-compare-title">
          Tier comparison
        </h2>
        <p className="zc-note zc-privacy-compare-lead">
          See what each level allows and blocks before you save. Your selection highlights its column.
        </p>
        <div className="zc-privacy-compare-scroll">
          <table className="zc-privacy-compare" data-testid="privacy-gate-comparison">
            <thead>
              <tr>
                <th scope="col" className="zc-privacy-compare-feature">
                  Capability
                </th>
                {COMPARE_COLUMNS.map((column) => (
                  <th
                    key={column.id}
                    scope="col"
                    className={`zc-privacy-compare-col${tier === column.id ? " on" : ""}`}
                    data-testid={`privacy-gate-compare-col-${column.id}`}
                    data-tier={column.id}
                  >
                    {column.title}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {COMPARE_ROWS.map((row) => (
                <tr key={row.label}>
                  <th scope="row" className="zc-privacy-compare-feature">
                    {row.label}
                  </th>
                  {COMPARE_COLUMNS.map((column) => (
                    <td
                      key={column.id}
                      className={`zc-privacy-compare-col${tier === column.id ? " on" : ""}`}
                      data-tier={column.id}
                    >
                      <PrivacyCompareCell cell={row.cells[column.id]} />
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
      {tier === "partial" ? (
        <div className="zc-privacy-scope">
          <p className="zc-note">Accounts the AI may see</p>
          {accounts.map((account) => {
            const id = Number(account.id);
            const inScope = selected.has(id);
            return (
              <label key={account.id} className="zc-privacy-acct">
                <input
                  type="checkbox"
                  checked={inScope}
                  onChange={() => toggleAccount(id)}
                />
                {account.name}
                <span>{inScope ? "In scope" : "Blocked"}</span>
              </label>
            );
          })}
        </div>
      ) : null}
      <pre className="zc-privacy-config">{privacyGateConfigText({ tier, accountIds })}</pre>
      <div className="zc-tools">
        <button type="button" className="zc-tact primary" onClick={save}>
          Save privacy gate
        </button>
      </div>
      {savedNote ? <p className="zc-note zc-teal">{savedNote}</p> : null}
    </div>
  );
}
