export const PROJECTION_RANGES = [
  { id: "3d", label: "3 days", days: 3 },
  { id: "week", label: "Week", days: 7 },
  { id: "2w", label: "2 weeks", days: 14 },
  { id: "month", label: "Month", days: 30 },
  { id: "quarter", label: "Quarter", days: 90 },
  { id: "year", label: "Year", days: 365 },
  { id: "payday", label: "To payday", days: 16 },
];

export const CASHFLOW_RANGES = [
  { id: "payday", label: "To payday" },
  { id: "month", label: "30 days" },
  { id: "quarter", label: "3 months" },
  { id: "year", label: "1 year" },
];

export const DEFAULT_PROJECTION_RANGE = "month";
export const DEFAULT_PROJECTION_DIRECTION = "forward";
export const PROJECTION_DIRECTIONS = [
  { id: "backward", label: "Backward" },
  { id: "forward", label: "Forward" },
];

export function addUtcDays(isoDate, days) {
  const [year, month, day] = isoDate.split("-").map(Number);
  const date = new Date(Date.UTC(year, month - 1, day));
  date.setUTCDate(date.getUTCDate() + days);
  return date.toISOString().slice(0, 10);
}

// Projection "today" is this browser calendar date. Home, Bills, and Cash flow
// send it as the `today` query on GET /api/projection. The server uses it for
// the history/upcoming cut when it is the business date (APP_TIMEZONE, default
// America/Chicago) or one day either side. A date further away is ignored, and
// the response `today` is the date the cut actually used.
export function todayIso(now = new Date()) {
  const year = now.getFullYear();
  const month = String(now.getMonth() + 1).padStart(2, "0");
  const day = String(now.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

export function monthStartIso(monthKey) {
  return `${monthKey}-01`;
}

export function monthEndIso(monthKey) {
  const [year, month] = String(monthKey).split("-").map(Number);
  const date = new Date(Date.UTC(year, month, 0));
  return date.toISOString().slice(0, 10);
}

export function projectionAnchor(today, monthKey, direction = DEFAULT_PROJECTION_DIRECTION) {
  if (!monthKey || today.startsWith(monthKey)) {
    return today;
  }
  if (direction === "backward") {
    return monthEndIso(monthKey);
  }
  // A closed month is history. Forward is a forecast from today, not from the 1st.
  if (monthKey < today.slice(0, 7)) {
    return today;
  }
  return monthStartIso(monthKey);
}

export function projectionToDate(today, rangeId) {
  const range = PROJECTION_RANGES.find((item) => item.id === rangeId);
  if (!range) {
    throw new Error(`Unknown projection range: ${rangeId}`);
  }
  return addUtcDays(today, range.days);
}

function startOfUtcWeek(isoDate) {
  const [year, month, day] = isoDate.split("-").map(Number);
  const date = new Date(Date.UTC(year, month - 1, day));
  date.setUTCDate(date.getUTCDate() - date.getUTCDay());
  return date.toISOString().slice(0, 10);
}

function startOfUtcQuarter(isoDate) {
  const [year, month] = isoDate.split("-").map(Number);
  const quarterStart = Math.floor((month - 1) / 3) * 3 + 1;
  return `${year}-${String(quarterStart).padStart(2, "0")}-01`;
}

export const PROJECTION_HORIZON_DAYS = 365;
export const APPLY_WINDOW_DAYS = 90;

export const RUNWAY_RANGE_KEY = "nmr.runwayRange";

export const RUNWAY_RANGES = [
  { id: "week", label: "7 days", days: 7, lowest: "7 days" },
  { id: "2w", label: "2 weeks", days: 14, lowest: "2 weeks" },
  { id: "month", label: "1 month", days: 30, lowest: "1 month" },
  { id: "quarter", label: "1 quarter", days: 90, lowest: "1 quarter" },
  { id: "year", label: "1 year", days: 365, lowest: "1 year" },
  { id: "payday", label: "To payday", days: 16, lowest: "payday" },
];

export const DEFAULT_RUNWAY_RANGE = "month";

export function runwayRangeById(rangeId) {
  return RUNWAY_RANGES.find((item) => item.id === rangeId) || RUNWAY_RANGES[2];
}

export function readRunwayRange(stored = null) {
  const value = stored == null && typeof sessionStorage !== "undefined" ? sessionStorage.getItem(RUNWAY_RANGE_KEY) : stored;
  return runwayRangeById(value).id;
}

export function runwayWindow(today, month, rangeId) {
  const range = runwayRangeById(rangeId);
  const anchor = projectionAnchor(today, month, "forward");
  const window = projectionWindow(anchor, "forward", range.id, today);
  return { from: window.from, to: window.to };
}

export function projectionOutOfRangeMessage() {
  return "This window starts more than 365 days from today.";
}

export function projectionFailureMessage(error) {
  const detail = error?.response?.data?.detail;
  if (typeof detail === "string" && detail.trim()) {
    return detail;
  }
  if (!error) {
    return "";
  }
  return "Cash flow couldn't load this window.";
}

export function projectionWindow(anchor, direction, rangeId, today = null) {
  if (direction === "forward") {
    const window = { from: anchor, to: projectionToDate(anchor, rangeId) };
    if (!today) {
      return window;
    }
    const limit = addUtcDays(today, PROJECTION_HORIZON_DAYS);
    if (window.from > limit || window.to < window.from) {
      return { ...window, clamped: false, outOfRange: true };
    }
    if (window.to > limit) {
      return { from: window.from, to: limit, clamped: true, outOfRange: false };
    }
    return { ...window, clamped: false, outOfRange: false };
  }
  if (rangeId === "3d") {
    return { from: addUtcDays(anchor, -3), to: anchor };
  }
  if (rangeId === "week") {
    return { from: startOfUtcWeek(anchor), to: anchor };
  }
  if (rangeId === "2w") {
    return { from: addUtcDays(anchor, -14), to: anchor };
  }
  if (rangeId === "month") {
    return { from: `${anchor.slice(0, 7)}-01`, to: anchor };
  }
  if (rangeId === "quarter") {
    return { from: startOfUtcQuarter(anchor), to: anchor };
  }
  if (rangeId === "year") {
    return { from: addUtcDays(anchor, -365), to: anchor };
  }
  throw new Error(`Unknown projection range: ${rangeId}`);
}
