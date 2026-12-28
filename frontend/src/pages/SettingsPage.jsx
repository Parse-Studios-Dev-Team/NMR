import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import useSWR from "swr";
import { canSeeNotebook, canSeeSystem, canWriteLedger } from "../auth/roles.js";
import { useConnection } from "../offline/ConnectionContext.jsx";
import {
  CTA_SAVE,
  EMPTY_MUTED,
  EMPTY_PROMPT,
  PILL_NONE_YET,
  PILL_ON_LAN,
  PILL_ON_NETWORK,
  SNAPSHOT_HELPER,
} from "../offline/copy.js";
import {
  MAX_CASH_FLOOR,
  MIN_CASH_FLOOR,
  formatCashFloor,
  formatExactMoney,
  formatIsoWeekday,
} from "../runwayMath.js";
import { backupSummary, buildDateLabel, databaseLabel, systemSummary, versionLabel } from "../systemStatus.js";
import { useThemeMode } from "../ThemeModeContext.jsx";
import { swrAuthFetcher } from "../utils/apiClient.js";
import PrivacyGatePanel from "../zeroChrome/PrivacyGatePanel.jsx";
import LocalImportPanel from "../zeroChrome/LocalImportPanel.jsx";
import { EnsureRunwayProvider, useRunway } from "../zeroChrome/RunwayContext.jsx";

function SettingsScreenInner() {
  const { mood, setMood } = useThemeMode();
  const { online, lanUrl, network, posture, view, saveSnapshot, copyLanUrl } = useConnection();
  const { cashFloor, saveCashFloor, runwayModel, showToast } = useRunway();
  const { data: me } = useSWR("/api/auth/me", swrAuthFetcher);
  const canWrite = canWriteLedger(me?.role);
  const showSystem = canSeeSystem(me?.role);
  const showNotebook = canSeeNotebook(me?.role);
  const { data: system } = useSWR(online && showSystem ? "/api/ops/build" : null, swrAuthFetcher);

  const [sliderFloor, setSliderFloor] = useState(cashFloor);
  const [savingFloor, setSavingFloor] = useState(false);
  const [floorSavedNote, setFloorSavedNote] = useState("");
  const [systemOpen, setSystemOpen] = useState(false);

  useEffect(() => {
    setSliderFloor(cashFloor);
  }, [cashFloor]);

  const clampedSlider = Math.max(MIN_CASH_FLOOR, Math.min(MAX_CASH_FLOOR, Math.round(sliderFloor)));
  const sliderPct = ((clampedSlider - MIN_CASH_FLOOR) / (MAX_CASH_FLOOR - MIN_CASH_FLOOR)) * 100;
  const low = runwayModel.prePaydayLow;
  const empty = view.kind === "empty";

  async function persistFloor(nextVal) {
    if (!canWrite || savingFloor) return;
    setSavingFloor(true);
    try {
      await saveCashFloor(nextVal);
      setFloorSavedNote(`Saved ${formatCashFloor(nextVal)} Cash Floor`);
      showToast(`Cash floor set to ${formatCashFloor(nextVal)}`);
    } catch {
      setFloorSavedNote("Could not save cash floor.");
    } finally {
      setSavingFloor(false);
    }
  }

  return (
    <section className="zc-screen" id="s-settings" data-testid="settings-page">
      <p className="zc-eyebrow">Settings &amp; Local Import</p>
      <h2 className="zc-title">Tune your runway</h2>
      <p className="zc-lead">
        Free and local. AGPL-3.0. Your data stays in files on your own computer.
      </p>

      <div className="zc-set">
        {/* Left column: Local file import */}
        <div>
          <h3>Local file import</h3>
          <p>
            Drop a CSV, OFX or QFX export from your bank&apos;s website. Nothing is uploaded to a third party and no bank login is ever requested.
          </p>
          <LocalImportPanel />

          <div style={{ marginTop: 40 }}>
            <h3>Home network</h3>
            <p data-testid="lan-posture">{posture}</p>
            <div className="zc-kv">
              <span data-testid="lan-url" style={{ fontWeight: 600, color: "var(--ink)" }}>
                {lanUrl || "http://localhost:3010"}
              </span>
              <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                {online && network.badge === "on-lan" ? (
                  <span className="zc-tag2 paid" data-testid="on-lan-pill">
                    {PILL_ON_LAN}
                  </span>
                ) : null}
                {online && network.badge === "this-computer" ? (
                  <span className="zc-tag2" data-testid="this-computer-pill">
                    This computer only
                  </span>
                ) : null}
                <button type="button" className="zc-pill" onClick={copyLanUrl}>
                  Copy link
                </button>
              </div>
            </div>
          </div>

          <div style={{ marginTop: 32 }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
              <h3 style={{ margin: 0 }}>Offline snapshot</h3>
              <span className={`zc-tag2${empty ? "" : " paid"}`} data-testid="snapshot-pill">
                {empty ? PILL_NONE_YET : PILL_ON_NETWORK}
              </span>
            </div>
            {empty ? (
              <>
                <p className="zc-note">
                  {EMPTY_MUTED} {EMPTY_PROMPT}
                </p>
                {canWrite ? (
                  <div className="zc-tools">
                    <button
                      type="button"
                      className="zc-tact"
                      disabled={!view.ctaEnabled}
                      onClick={saveSnapshot}
                    >
                      {CTA_SAVE}
                    </button>
                  </div>
                ) : null}
              </>
            ) : (
              <>
                <p className="zc-note" data-testid="last-synced" style={{ fontWeight: 600, color: "var(--ink)" }}>
                  {view.lastSyncedLabel}
                </p>
                <p className="zc-note">{SNAPSHOT_HELPER}</p>
                {canWrite ? (
                  <div className="zc-tools">
                    <button
                      type="button"
                      className="zc-tact"
                      disabled={!view.ctaEnabled}
                      onClick={saveSnapshot}
                    >
                      {view.cta}
                    </button>
                  </div>
                ) : null}
              </>
            )}
          </div>
        </div>

        {/* Right column: Cash Floor, Warmth, System, About */}
        <div>
          <h3>Cash floor</h3>
          <p>
            The safety line on your runway. Move it and the floor line on the wave follows live.
          </p>
          <p className="zc-note" data-testid="cash-floor-explainer">
            <b>What&apos;s a Cash Floor?</b> Your Cash Floor is your personal safety cushion: the lowest balance you ever want checking to touch before payday. It starts at $100, and you can raise it whenever you&apos;re ready.
          </p>
          <div className="zc-fader" style={{ marginTop: 14 }}>
            <div className="zc-row">
              <span>Keep at least</span>
              <b className="zc-num" data-testid="settings-floor-value">
                {formatCashFloor(sliderFloor)}
              </b>
            </div>
            <input
              type="range"
              id="floorRange"
              min={MIN_CASH_FLOOR}
              max={MAX_CASH_FLOOR}
              step="50"
              value={clampedSlider}
              disabled={!canWrite}
              style={{ "--p": `${sliderPct}%` }}
              aria-label="Cash floor"
              onChange={(event) => {
                const next = Number(event.target.value);
                setSliderFloor(next);
                setFloorSavedNote("");
              }}
              onPointerUp={() => persistFloor(sliderFloor)}
              onKeyUp={() => persistFloor(sliderFloor)}
            />
          </div>
          {canWrite && Math.round(sliderFloor) !== Math.round(cashFloor) ? (
            <div className="zc-tools" style={{ marginTop: 12 }}>
              <button
                type="button"
                className="zc-tact primary"
                disabled={savingFloor}
                onClick={() => persistFloor(sliderFloor)}
              >
                {savingFloor ? "Saving…" : `Save ${formatCashFloor(sliderFloor)} floor`}
              </button>
            </div>
          ) : null}
          {floorSavedNote ? (
            <p className="zc-note zc-teal" style={{ fontWeight: 600 }}>
              {floorSavedNote}
            </p>
          ) : null}
          {low ? (
            <p className="zc-note zc-num" id="floorEffect">
              Pre-payday low is {formatExactMoney(low.bal)} on {formatIsoWeekday(low.date)} —{" "}
              {low.bal >= sliderFloor
                ? `${formatExactMoney(low.bal - sliderFloor)} above`
                : `${formatExactMoney(sliderFloor - low.bal)} below`}{" "}
              this floor.
            </p>
          ) : null}

          <h3 style={{ marginTop: 40 }}>Warmth</h3>
          <p>
            Both moods stay bright and sunlit. Switch any time from the bottom bar too.
          </p>
          <div className="zc-seg" role="radiogroup" aria-label="Warmth" data-testid="theme-setting">
            <button
              type="button"
              role="radio"
              aria-checked={mood === "day"}
              aria-pressed={mood === "day"}
              data-testid="theme-day"
              onClick={() => setMood("day")}
            >
              Sunlit Day
            </button>
            <button
              type="button"
              role="radio"
              aria-checked={mood === "sunset"}
              aria-pressed={mood === "sunset"}
              data-testid="theme-sunset"
              onClick={() => setMood("sunset")}
            >
              Warm Sunset
            </button>
          </div>

          {showSystem ? (
            <div style={{ marginTop: 40 }} data-testid="system-section">
              <button
                type="button"
                aria-expanded={systemOpen}
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  width: "100%",
                  alignItems: "center",
                  padding: "6px 0",
                }}
                onClick={() => setSystemOpen((o) => !o)}
              >
                <h3 style={{ margin: 0 }}>System</h3>
                <span className="zc-note" style={{ margin: 0 }}>
                  {systemOpen ? "Hide" : "Show"}
                </span>
              </button>
              <p className="zc-note" data-testid="system-summary">
                {systemSummary(system)}
              </p>
              {systemOpen ? (
                <div style={{ marginTop: 8 }}>
                  <div className="zc-kv">
                    <span>Version</span>
                    <b data-testid="system-version">{versionLabel(system)}</b>
                  </div>
                  <div className="zc-kv">
                    <span>Built</span>
                    <b data-testid="system-built">{buildDateLabel(system)}</b>
                  </div>
                  <div className="zc-kv">
                    <span>Database</span>
                    <b data-testid="system-database">{databaseLabel(system)}</b>
                  </div>
                  <div className="zc-kv">
                    <span>Backup</span>
                    <b data-testid="system-backup">{backupSummary(system?.backup)}</b>
                  </div>
                  {showNotebook ? (
                    <div style={{ marginTop: 12 }}>
                      <Link to="/notebook" style={{ color: "var(--teal)", fontWeight: 650 }}>
                        Notebook ›
                      </Link>
                    </div>
                  ) : null}
                </div>
              ) : null}
            </div>
          ) : null}

          <h3 style={{ marginTop: 40 }}>Privacy Gate</h3>
          <p>
            Choose what an AI agent can see. You can switch tiers anytime.
          </p>
          <PrivacyGatePanel />

          <h3 style={{ marginTop: 40 }}>About</h3>
          <p>
            No More Regret v2 · free · local-first · AGPL-3.0 · imports CSV / OFX / QFX files only.
          </p>
        </div>
      </div>
    </section>
  );
}

export default function SettingsPage() {
  return (
    <EnsureRunwayProvider>
      <SettingsScreenInner />
    </EnsureRunwayProvider>
  );
}
