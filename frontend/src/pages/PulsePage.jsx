import { useNavigate } from "react-router-dom";
import {
  HORIZONS,
  HORIZON_PROSE,
  formatCashFloor,
  formatExactMoney,
  formatIsoShort,
  formatIsoWeekday,
} from "../runwayMath.js";
import {
  EnsureRunwayProvider,
  formatWhatIfLabel,
  useRunway,
  verdictSentence,
} from "../zeroChrome/RunwayContext.jsx";

function RunwayScreenInner() {
  const navigate = useNavigate();
  const {
    accounts,
    isLoading,
    horizon,
    setHorizon,
    runwayModel,
    whatIfScenarios,
    removeWhatIf,
    resetWhatIf,
    openDrawer,
  } = useRunway();

  const {
    prePaydayLow: low,
    baselinePrePaydayLow: baseLow,
    horizonLow,
    nextPayday,
    paydayDayIndex,
    nextPaydayAmount,
    floor,
    safeToSpend,
    billsBeforePayday,
    billsBeforePaydayTotal,
    state,
  } = runwayModel;

  const hasAccounts = accounts.length > 0;

  let stateText = "On track · cushion holds above the floor";
  if (!hasAccounts && !isLoading) {
    stateText = "No accounts yet · import a statement to begin";
  } else if (low && low.bal < floor) {
    stateText = `Below floor · ${formatExactMoney(floor - low.bal)} short on ${formatIsoWeekday(low.date)}`;
  } else if (low && low.bal - floor < 500) {
    stateText = `Tight · only ${formatExactMoney(low.bal - floor)} of cushion at the low`;
  }

  let horizonNote = "";
  if (horizon > 14 && horizonLow) {
    horizonNote = `Across the ${HORIZON_PROSE[horizon] || `${horizon}-day`} view, the lowest point is ${formatExactMoney(horizonLow.bal)} on ${formatIsoWeekday(horizonLow.date)}${horizonLow.bal < floor ? `, below your ${formatCashFloor(floor)} floor` : ""}. `;
  }

  const leadText = !hasAccounts && !isLoading
    ? "Nothing posted yet. Add an account and import a CSV, OFX or QFX statement to see your runway wave."
    : `Your projected balance bottoms at ${formatExactMoney(low?.bal)} on ${formatIsoWeekday(low?.date)}${nextPayday ? `, before the ${formatIsoShort(nextPayday)} payday` : ""}. ${
        whatIfScenarios.length > 0
          ? `Includes ${whatIfScenarios.length} What-If scenario${whatIfScenarios.length > 1 ? "s" : ""}. `
          : ""
      }${horizonNote}Move across the wave to inspect any day, or click a bill dot.`;

  const heroFormatted = formatExactMoney(hasAccounts ? safeToSpend : 0);

  return (
    <section
      className="zc-screen"
      id="s-runway"
      data-screen="runway"
      data-testid="pulse-page"
    >
      <div className="zc-statechip zc-num" data-testid="pulse-status" data-verdict={state}>
        <span className="zc-dot" />
        <span id="stateText">{stateText}</span>
      </div>

      <p className="zc-eyebrow">Safe to spend before payday</p>
      <h1 className="zc-hero zc-num" id="safeHero" data-testid="safe-hero">
        {heroFormatted}
      </h1>
      <p className="zc-lead zc-num" id="heroLead" data-testid="hero-lead">
        {leadText}
      </p>

      <div className="zc-hud" data-testid="runway-hud">
        <div className="zc-m">
          <div className="zc-k">Pre-payday low</div>
          <div
            className={`zc-v zc-num${low && low.bal < floor ? " zc-hib" : ""}`}
            data-testid="pulse-lowest"
          >
            {hasAccounts && low ? formatExactMoney(low.bal) : "—"}
          </div>
          <div className="zc-s zc-num" data-testid="pulse-lowest-sub">
            {hasAccounts && low
              ? `${formatIsoWeekday(low.date)} · ${
                  low.bal < floor
                    ? "dips below floor"
                    : `${formatExactMoney(low.bal - floor)} above floor`
                }`
              : "—"}
          </div>
        </div>

        <div className="zc-m">
          <div className="zc-k">Next payday</div>
          <div className="zc-v zc-num" data-testid="pulse-payday">
            {nextPayday ? formatIsoShort(nextPayday) : "—"}
          </div>
          <div className="zc-s zc-num" data-testid="pulse-payday-sub">
            {nextPayday
              ? `${paydayDayIndex === 1 ? "tomorrow" : `in ${paydayDayIndex} days`}${
                  nextPaydayAmount > 0 ? ` · +${formatExactMoney(nextPaydayAmount)}` : ""
                }`
              : "No payroll scheduled"}
          </div>
        </div>

        <div className="zc-m">
          <div className="zc-k">Cash floor</div>
          <div className="zc-v zc-num" data-testid="hud-floor">
            {formatCashFloor(floor)}
          </div>
          <div className="zc-s">Your safety line</div>
          <button
            type="button"
            className="zc-infolink"
            id="floorInfoBtn"
            onClick={() => openDrawer("floor-info")}
          >
            What&apos;s a Cash Floor?
          </button>
        </div>

        <div className="zc-m">
          <div className="zc-k">Bills before payday</div>
          <div className="zc-v zc-num" data-testid="hud-bills">
            {formatExactMoney(billsBeforePaydayTotal)}
          </div>
          <div className="zc-s" data-testid="hud-bills-count">
            {billsBeforePayday.length}{" "}
            {billsBeforePayday.length === 1 ? "bill" : "bills"} scheduled
          </div>
        </div>
      </div>

      <div className="zc-tools">
        <div className="zc-seg zc-hz" role="group" aria-label="Horizon length">
          {HORIZONS.map((item) => (
            <button
              key={item.days}
              type="button"
              data-horizon={item.days}
              aria-pressed={horizon === item.days}
              aria-label={item.ariaLabel}
              onClick={() => setHorizon(item.days)}
            >
              {item.label}
            </button>
          ))}
        </div>
        <button
          type="button"
          className="zc-tact"
          onClick={() => navigate("/scheduled")}
        >
          See scheduled bills
        </button>
        <button
          type="button"
          className="zc-tact"
          onClick={() => openDrawer("import")}
        >
          Local import
        </button>
      </div>

      <div
        className="zc-mobile-wave-slot"
        id="runwayWaveSlot"
        data-testid="mobile-wave-slot"
        aria-hidden="true"
      />

      <div
        className={`zc-wisum glass${whatIfScenarios.length > 0 ? " has" : ""}`}
        id="whatifPanel"
        role="group"
        aria-label="Active What-If scenarios"
      >
        <div className="zc-lbl">What-If simulator · active</div>
        <div className="zc-chips zc-wi-chips" id="wiChips">
          {whatIfScenarios.map((sc) => (
            <span key={sc.id} className="zc-wichip">
              {formatWhatIfLabel(sc, runwayModel.bills)}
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
        <div className="zc-ba-mini" id="wiBA">
          <span>
            Before <b className="zc-num">{formatExactMoney(baseLow?.bal)}</b>
          </span>
          <span>
            After{" "}
            <b className={`zc-num${low && low.bal < floor ? " zc-hib" : ""}`}>
              {formatExactMoney(low?.bal)}
            </b>
          </span>
        </div>
        <div className={`zc-verdict zc-num ${low && low.bal < floor ? "bad" : "good"}`}>
          {verdictSentence(low, floor)}
        </div>
        <div className="zc-row">
          <button
            type="button"
            className="zc-pill"
            onClick={() => openDrawer("whatif")}
          >
            Edit scenarios
          </button>
          <button type="button" className="zc-pill" onClick={resetWhatIf}>
            Reset All
          </button>
        </div>
      </div>
    </section>
  );
}

export default function PulsePage() {
  return (
    <EnsureRunwayProvider>
      <RunwayScreenInner />
    </EnsureRunwayProvider>
  );
}
