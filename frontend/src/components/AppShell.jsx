import { useEffect, useRef, useState } from "react";
import { NavLink, Navigate, Outlet, useLocation, useNavigate } from "react-router-dom";
import { useAuth } from "../auth/AuthContext.jsx";
import { readPrivacyGatePreference } from "../privacyGate.js";
import { useThemeMode } from "../ThemeModeContext.jsx";
import GlobalDrawers from "../zeroChrome/GlobalDrawers.jsx";
import { RunwayProvider, useRunway } from "../zeroChrome/RunwayContext.jsx";
import RunwayWaveCanvas from "../zeroChrome/RunwayWaveCanvas.jsx";
import Wordmark from "./Wordmark.jsx";

const RAIL_ITEMS = [
  {
    to: "/",
    end: true,
    screen: "runway",
    label: "Runway",
    tip: "Runway",
    icon: (
      <svg viewBox="0 0 24 24" aria-hidden="true">
        <path d="M3 15c3 0 4-6 7-6s3 5 6 5 3-4 5-4" />
        <path d="M3 20h18" />
      </svg>
    ),
  },
  {
    to: "/budget",
    screen: "envelopes",
    label: "Envelopes",
    tip: "Envelopes",
    icon: (
      <svg viewBox="0 0 24 24" aria-hidden="true">
        <rect x="3" y="6" width="18" height="13" rx="2.5" />
        <path d="M3.5 7.5 12 13l8.5-5.5" />
      </svg>
    ),
  },
  {
    to: "/scheduled",
    screen: "bills",
    label: "Scheduled Bills",
    tip: "Scheduled Bills",
    icon: (
      <svg viewBox="0 0 24 24" aria-hidden="true">
        <rect x="3.5" y="5" width="17" height="15" rx="2.5" />
        <path d="M3.5 10h17M8 3v4M16 3v4" />
      </svg>
    ),
  },
  {
    to: "/cash-flow",
    screen: "cashflow",
    label: "Cash Flow",
    tip: "Cash Flow",
    icon: (
      <svg viewBox="0 0 24 24" aria-hidden="true">
        <path d="M4 20V10M10 20V4M16 20v-7M22 20H2" />
      </svg>
    ),
  },
  {
    to: "/ledger",
    screen: "register",
    label: "Register",
    tip: "Register",
    icon: (
      <svg viewBox="0 0 24 24" aria-hidden="true">
        <path d="M5 4h14v16H5z" />
        <path d="M8.5 9h7M8.5 12.5h7M8.5 16h4" />
      </svg>
    ),
  },
  {
    to: "/debts",
    screen: "debts",
    label: "Debts",
    tip: "Debts & Payoff",
    icon: (
      <svg viewBox="0 0 24 24" aria-hidden="true">
        <path d="M4 17 10 11l4 3 6-7" />
        <path d="M15 7h5v5" />
      </svg>
    ),
  },
  {
    to: "/accounts",
    screen: "accounts",
    label: "Accounts",
    tip: "Accounts",
    icon: (
      <svg viewBox="0 0 24 24" aria-hidden="true">
        <path d="M3 9.5 12 4l9 5.5" />
        <path d="M5 10v8M9.5 10v8M14.5 10v8M19 10v8M3 20h18" />
      </svg>
    ),
  },
  {
    sep: true,
    to: "/settings",
    screen: "settings",
    label: "Settings and Local Import",
    tip: "Settings & Local Import",
    icon: (
      <svg viewBox="0 0 24 24" aria-hidden="true">
        <circle cx="12" cy="12" r="3" />
        <path d="M12 3v2.5M12 18.5V21M3 12h2.5M18.5 12H21M5.6 5.6l1.8 1.8M16.6 16.6l1.8 1.8M5.6 18.4l1.8-1.8M16.6 7.4l1.8-1.8" />
      </svg>
    ),
  },
];

function screenFromPath(pathname) {
  if (pathname === "/" || pathname === "/runway") return "runway";
  if (pathname.startsWith("/budget")) return "envelopes";
  if (pathname.startsWith("/scheduled") || pathname.startsWith("/bills") || pathname.startsWith("/schedules")) return "bills";
  if (pathname.startsWith("/cash-flow")) return "cashflow";
  if (pathname.startsWith("/ledger")) return "register";
  if (pathname.startsWith("/debts")) return "debts";
  if (pathname.startsWith("/accounts")) return "accounts";
  if (pathname.startsWith("/settings")) return "settings";
  return "other";
}

function RailLink({ item }) {
  const [tipHide, setTipHide] = useState(false);

  return (
    <NavLink
      to={item.to}
      end={Boolean(item.end)}
      aria-label={item.label}
      className={({ isActive }) =>
        [isActive ? "active" : "", tipHide ? "tiphide" : ""].filter(Boolean).join(" ") || undefined
      }
      onClick={(event) => {
        setTipHide(true);
        event.currentTarget.blur();
      }}
      onPointerLeave={() => setTipHide(false)}
      onBlur={(event) => {
        if (!event.currentTarget.matches(":hover")) {
          setTipHide(false);
        }
      }}
    >
      {item.icon}
      <span className="zc-tip">{item.tip}</span>
    </NavLink>
  );
}

function ZeroChromeShellInner() {
  const location = useLocation();
  const navigate = useNavigate();
  const { logout } = useAuth();
  const { mood, setMood } = useThemeMode();
  const {
    accounts,
    account,
    setAccountId,
    runwayModel,
    whatIfScenarios,
    openDrawer,
  } = useRunway();
  const mainRef = useRef(null);
  const screenName = screenFromPath(location.pathname);
  const isRunway = screenName === "runway";

  useEffect(() => {
    document.body.classList.add("zc-body");
    document.body.dataset.screen = screenName;
    if (mainRef.current) {
      mainRef.current.scrollTop = 0;
    }
    return () => {
      document.body.classList.remove("zc-body");
    };
  }, [screenName]);

  useEffect(() => {
    const onKeyDown = (event) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        openDrawer("cmd");
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [openDrawer]);

  const activeWiCount = whatIfScenarios.length;
  const stateLabel =
    runwayModel.state === "below"
      ? "Below Floor"
      : runwayModel.state === "tight"
        ? "Tight"
        : "OK";

  return (
    <div className="zc-shell" data-testid="app-shell">
      <div className="zc-brand" aria-label="No More Regret">
        <Wordmark height={17} />
        {accounts.length > 0 ? (
          <select
            className="zc-acct-select"
            aria-label="Active account"
            data-testid="account-switcher"
            value={account ? String(account.id) : ""}
            onChange={(event) => setAccountId(event.target.value)}
          >
            {accounts.map((item) => (
              <option key={item.id} value={String(item.id)}>
                {item.name}
              </option>
            ))}
          </select>
        ) : (
          <span className="zc-tag">Forever Summer</span>
        )}
      </div>

      <div className="zc-strip" role="toolbar" aria-label="Runway status and quick tools">
        <span className="zc-state-badge" data-testid="strip-state">
          <span className="zc-dot" />
          {stateLabel}
        </span>
        <button
          type="button"
          className={`zc-pill zc-whatif${activeWiCount > 0 ? " on" : ""}`}
          id="whatifBtn"
          aria-haspopup="dialog"
          onClick={() => {
            if (!isRunway) {
              navigate("/");
            }
            openDrawer("whatif");
          }}
        >
          <span className="zc-dot" />
          What-If{activeWiCount > 0 ? ` · ${activeWiCount}` : ""}
        </button>
        <button
          type="button"
          className="zc-pill"
          id="cmdBtn"
          aria-haspopup="dialog"
          onClick={() => openDrawer("cmd")}
        >
          Jump <kbd>⌘K</kbd>
        </button>
        <button
          type="button"
          className="zc-pill"
          onClick={logout}
          aria-label="Sign out"
        >
          Sign out
        </button>
      </div>

      <nav className="zc-rail" data-testid="sidebar-nav" aria-label="Screens">
        {RAIL_ITEMS.map((item) => (
          <div key={item.to} style={{ display: "contents" }}>
            {item.sep ? <div className="zc-sep" /> : null}
            <RailLink item={item} />
          </div>
        ))}
      </nav>

      <RunwayWaveCanvas isRunway={isRunway} />

      <main id="main" ref={mainRef} className="zc-main" data-testid="app-shell-content">
        <Outlet />
      </main>

      <div className="zc-bottom" data-testid="warmth-bar">
        <span className="zc-sun-ic" aria-hidden="true" />
        <div className="zc-seg" role="group" aria-label="Warmth">
          <button
            type="button"
            data-mood="day"
            aria-pressed={mood === "day"}
            onClick={() => setMood("day")}
          >
            Sunlit Day
          </button>
          <button
            type="button"
            data-mood="sunset"
            aria-pressed={mood === "sunset"}
            onClick={() => setMood("sunset")}
          >
            Warm Sunset
          </button>
        </div>
        <span className="zc-fine">Forever summer · local-first · CSV / OFX / QFX only</span>
      </div>

      <GlobalDrawers />
    </div>
  );
}

export default function AppShell() {
  const { token } = useAuth();
  const location = useLocation();
  if (!token) {
    return <Navigate to="/login" replace />;
  }
  if (!readPrivacyGatePreference() && location.pathname !== "/onboarding") {
    return <Navigate to="/onboarding" replace />;
  }
  return (
    <RunwayProvider>
      <ZeroChromeShellInner />
    </RunwayProvider>
  );
}
