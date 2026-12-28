import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useAuth } from "../auth/AuthContext.jsx";
import { useThemeMode } from "../ThemeModeContext.jsx";
import {
  formatCashFloor,
  formatExactMoney,
  formatIsoShort,
  formatIsoWeekday,
} from "../runwayMath.js";
import LocalImportPanel from "./LocalImportPanel.jsx";
import { useRunway, verdictSentence } from "./RunwayContext.jsx";
import SideDrawer from "./SideDrawer.jsx";
import WhatIfDrawer from "./WhatIfDrawer.jsx";

function QuickJumpDrawer({ open, onClose }) {
  const navigate = useNavigate();
  const { setMood } = useThemeMode();
  const { logout } = useAuth();
  const { setHorizon, openDrawer, resetWhatIf } = useRunway();
  const [query, setQuery] = useState("");
  const [highlight, setHighlight] = useState(0);
  const inputRef = useRef(null);

  useEffect(() => {
    if (open) {
      setQuery("");
      setHighlight(0);
      window.setTimeout(() => inputRef.current?.focus(), 60);
    }
  }, [open]);

  const commands = useMemo(
    () => [
      ["Runway home", "Screen", () => navigate("/")],
      ["Envelopes", "Screen", () => navigate("/budget")],
      ["Scheduled Bills", "Screen", () => navigate("/scheduled")],
      ["Cash Flow", "Screen", () => navigate("/cash-flow")],
      ["Register", "Screen", () => navigate("/ledger")],
      ["Debts & Payoff", "Screen", () => navigate("/debts")],
      ["Accounts", "Screen", () => navigate("/accounts")],
      ["Settings & Local Import", "Screen", () => navigate("/settings")],
      ["Local import drawer", "Action", () => window.setTimeout(() => openDrawer("import"), 120)],
      [
        "Open What-If Simulator",
        "What-If",
        () => {
          navigate("/");
          window.setTimeout(() => openDrawer("whatif"), 120);
        },
      ],
      ["Reset all What-If scenarios", "What-If", () => resetWhatIf()],
      ["What's a Cash Floor?", "Runway", () => window.setTimeout(() => openDrawer("floor-info"), 120)],
      ["Switch to 14-Day horizon", "Runway", () => { navigate("/"); setHorizon(14); }],
      ["Switch to 30-Day horizon", "Runway", () => { navigate("/"); setHorizon(30); }],
      ["Switch to 60-Day horizon", "Runway", () => { navigate("/"); setHorizon(60); }],
      ["Switch to 90-Day horizon", "Runway", () => { navigate("/"); setHorizon(90); }],
      ["Switch to 6-Month horizon", "Runway", () => { navigate("/"); setHorizon(182); }],
      ["Switch to 1-Year horizon", "Runway", () => { navigate("/"); setHorizon(365); }],
      ["Warmth: Sunlit Day", "Mood", () => setMood("day")],
      ["Warmth: Warm Sunset", "Mood", () => setMood("sunset")],
      ["Sign out", "Account", () => logout()],
    ],
    [navigate, openDrawer, resetWhatIf, setHorizon, setMood, logout],
  );

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return commands;
    return commands.filter(
      ([label, group]) => label.toLowerCase().includes(q) || group.toLowerCase().includes(q),
    );
  }, [commands, query]);

  const safeHi = Math.min(highlight, Math.max(0, filtered.length - 1));

  function run(index) {
    const chosen = filtered[index];
    if (!chosen) return;
    onClose();
    chosen[2]();
  }

  return (
    <SideDrawer open={open} eyebrow="Quick Jump" title="Go anywhere" onClose={onClose} testId="cmd-drawer">
      <div className="zc-cmd">
        <input
          ref={inputRef}
          value={query}
          onChange={(e) => {
            setQuery(e.target.value);
            setHighlight(0);
          }}
          onKeyDown={(e) => {
            if (e.key === "ArrowDown") {
              e.preventDefault();
              setHighlight((h) => Math.min(filtered.length - 1, h + 1));
            } else if (e.key === "ArrowUp") {
              e.preventDefault();
              setHighlight((h) => Math.max(0, h - 1));
            } else if (e.key === "Enter") {
              e.preventDefault();
              run(safeHi);
            }
          }}
          placeholder="Type a screen or action…"
          aria-label="Quick Jump search"
          autoComplete="off"
        />
        <div className="zc-cmdlist">
          {filtered.length > 0 ? (
            filtered.map(([label, group], idx) => (
              <button
                key={label}
                type="button"
                className={idx === safeHi ? "hi" : undefined}
                onClick={() => run(idx)}
              >
                <span>{label}</span>
                <small>{group}</small>
              </button>
            ))
          ) : (
            <p className="zc-note">No matches.</p>
          )}
        </div>
        <p className="zc-note">↑ ↓ to move · Enter to open · Esc to close</p>
      </div>
    </SideDrawer>
  );
}

function CashFloorInfoDrawer({ open, onClose }) {
  const navigate = useNavigate();
  const { cashFloor, runwayModel } = useRunway();
  const { prePaydayLow: low } = runwayModel;

  return (
    <SideDrawer
      open={open}
      eyebrow="Cash Floor"
      title="What's a Cash Floor?"
      onClose={onClose}
      testId="floor-info-drawer"
    >
      <p className="zc-lead" style={{ marginTop: 0, fontSize: 15 }}>
        Your <b>Cash Floor</b> is your personal safety cushion: the lowest balance you ever want checking to touch before payday.
      </p>
      <p className="zc-note" style={{ fontSize: 14, color: "var(--muted)" }}>
        It starts at <b>$100</b>, and you can raise it whenever you are ready. The dashed hibiscus line on the runway wave is your floor. If the wave stays above it, you are covered; if it dips below, that day needs attention.
      </p>
      <div className="zc-kv">
        <span>Current floor</span>
        <b className="zc-num">{formatCashFloor(cashFloor)}</b>
      </div>
      {low ? (
        <p className="zc-note zc-num">
          Pre-payday low is {formatExactMoney(low.bal)} on {formatIsoWeekday(low.date)}.{" "}
          {verdictSentence(low, cashFloor)}.
        </p>
      ) : null}
      <div className="zc-tools">
        <button
          type="button"
          className="zc-tact primary"
          onClick={() => {
            onClose();
            navigate("/settings");
          }}
        >
          Adjust it in Settings
        </button>
      </div>
    </SideDrawer>
  );
}

function LocalImportDrawer({ open, onClose }) {
  const navigate = useNavigate();
  return (
    <SideDrawer
      open={open}
      eyebrow="Local Import"
      title="Import a statement file"
      onClose={onClose}
      testId="import-drawer"
    >
      <p className="zc-lead" style={{ marginTop: 0, fontSize: 14.5 }}>
        Use a <b>CSV</b>, <b>OFX</b> or <b>QFX</b> file you downloaded yourself. No More Regret never links to your bank and never asks for bank credentials.
      </p>
      <LocalImportPanel compact />
      <div className="zc-tools">
        <button
          type="button"
          className="zc-tact"
          onClick={() => {
            onClose();
            navigate("/settings");
          }}
        >
          Open full import in Settings
        </button>
      </div>
    </SideDrawer>
  );
}

function BillInspectorDrawer({ bill, open, onClose }) {
  const navigate = useNavigate();
  const { account, runwayModel, previewPaidIds, togglePreviewPaid } = useRunway();
  if (!bill) {
    return null;
  }
  const paid = previewPaidIds.has(bill.id);
  const onDay = runwayModel.series.find((p) => p.date === bill.date);
  const beforePayday = runwayModel.nextPayday ? bill.date < runwayModel.nextPayday : true;
  const { prePaydayLow: low, floor } = runwayModel;

  return (
    <SideDrawer
      open={open}
      eyebrow="Bill Inspector"
      title={bill.name || bill.payee}
      onClose={onClose}
      testId="bill-inspector-drawer"
    >
      <div style={{ fontSize: 40, fontWeight: 650, letterSpacing: "-0.04em" }} className="zc-num">
        {formatExactMoney(bill.amt ?? Math.abs(bill.amount))}
      </div>
      <div className="zc-kv">
        <span>Due</span>
        <b>
          {formatIsoWeekday(bill.date)}
          {bill.day != null ? ` · Day ${bill.day}` : ""}
        </b>
      </div>
      <div className="zc-kv">
        <span>Timing</span>
        <b>{beforePayday ? "Before payday" : "After payday"}</b>
      </div>
      <div className="zc-kv">
        <span>Paid from</span>
        <b>{account?.name || "Checking"}</b>
      </div>
      <div className="zc-kv">
        <span>Category</span>
        <b>{bill.category || "Uncategorized"}</b>
      </div>
      {onDay ? (
        <div className="zc-kv">
          <span>Projected balance that day</span>
          <b className={`zc-num${onDay.bal < floor ? " zc-hib" : ""}`}>
            {formatExactMoney(onDay.bal)}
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
          aria-checked={paid}
          aria-label="Preview marking paid"
          onClick={() => togglePreviewPaid(bill.id)}
        />
      </div>
      {low ? (
        <div className="zc-kv" style={{ marginTop: 14 }}>
          <span>Pre-payday low</span>
          <b className="zc-num">
            {formatExactMoney(low.bal)} on {formatIsoShort(low.date)}
          </b>
        </div>
      ) : null}
      <div className="zc-tools">
        <button
          type="button"
          className="zc-tact"
          onClick={() => {
            onClose();
            navigate("/scheduled");
          }}
        >
          Manage on Scheduled Bills
        </button>
      </div>
    </SideDrawer>
  );
}

export default function GlobalDrawers() {
  const { activeDrawer, closeDrawer, toastMessage } = useRunway();
  const billSpec = activeDrawer && typeof activeDrawer === "object" && activeDrawer.type === "bill"
    ? activeDrawer.bill
    : null;

  return (
    <>
      <WhatIfDrawer open={activeDrawer === "whatif"} onClose={closeDrawer} />
      <QuickJumpDrawer open={activeDrawer === "cmd"} onClose={closeDrawer} />
      <CashFloorInfoDrawer open={activeDrawer === "floor-info"} onClose={closeDrawer} />
      <LocalImportDrawer open={activeDrawer === "import"} onClose={closeDrawer} />
      <BillInspectorDrawer bill={billSpec} open={Boolean(billSpec)} onClose={closeDrawer} />
      <div className={`zc-toast${toastMessage ? " on" : ""}`} role="status">
        {toastMessage}
      </div>
    </>
  );
}
