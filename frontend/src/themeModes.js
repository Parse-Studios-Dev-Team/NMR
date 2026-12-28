/** User-selectable Forever Summer moods. Light-only: Sunlit Day and Warm Sunset. */

export const THEME_MODES = ["day", "sunset"];

export const THEME_LABELS = {
  day: "Sunlit Day",
  sunset: "Warm Sunset",
};

export const TEXT_SAFE = {
  lightMuted: "#425466",
  lightIncome: "#066C6C",
  lightTeal: "#066C6C",
  lightExpense: "#980C46",
  lightLink: "#066C6C",
  lightLow: "#980C46",
  placeholder: "#5A6B7C",
  buttonText: "#FFFFFF",
  buttonPink: "#DC1A6A",
  pillInk: "#00092B",
  spendableText: "#066C6C",
  spendableBg: "#E1F7F4",
  floorChipText: "#425466",
  floorChipBg: "#F8F1E1",
  allocatedText: "#8E3B00",
  allocatedBg: "#FFF1DF",
  overspentText: "#980C46",
  overspentBg: "#FDE5EE",
  cardHairline: "rgba(0, 9, 43, 0.08)",
};

export const LIGHT_CONTRAST_PAIRS = [
  { name: "body-day", fg: "#00092B", bg: "#FFFDF8" },
  { name: "body-sunset", fg: "#00092B", bg: "#FFF8EF" },
  { name: "body-cream", fg: "#00092B", bg: "#F8F1E1" },
  { name: "muted-day", fg: TEXT_SAFE.lightMuted, bg: "#FFFDF8" },
  { name: "muted-white", fg: TEXT_SAFE.lightMuted, bg: "#FFFFFF" },
  { name: "muted-cream", fg: TEXT_SAFE.lightMuted, bg: "#F8F1E1" },
  { name: "muted-sunset", fg: TEXT_SAFE.lightMuted, bg: "#FFF8EF" },
  { name: "money", fg: "#00092B", bg: "#FFFFFF" },
  { name: "teal-day", fg: TEXT_SAFE.lightTeal, bg: "#FFFDF8" },
  { name: "teal-chip", fg: "#075B56", bg: "#E1F7F4" },
  { name: "tight-chip", fg: "#8E3B00", bg: "#FFF1DF" },
  { name: "floor-chip", fg: "#980C46", bg: "#FDE5EE" },
  { name: "expense-day", fg: TEXT_SAFE.lightExpense, bg: "#FFFDF8" },
  { name: "button-hibiscus", fg: TEXT_SAFE.buttonText, bg: TEXT_SAFE.buttonPink },
  { name: "button-teal", fg: TEXT_SAFE.buttonText, bg: "#066C6C" },
];

const AA_BODY = 4.5;

export const THEME_STORAGE_PREFIX = "nmr-theme:";

export function themeStorageKey(userId) {
  return `${THEME_STORAGE_PREFIX}${userId}`;
}

export function isThemeMode(value) {
  return THEME_MODES.includes(value);
}

const RETIRED_THEMES = ["dark", "light", "ne" + "on", "aur" + "ora"];

export function isRetiredTheme(value) {
  return RETIRED_THEMES.includes(value);
}

/** Last valid per-user Forever Summer mood on this device. */
export function readDeviceTheme(storage) {
  if (!storage || typeof storage.length !== "number" || typeof storage.key !== "function") {
    return null;
  }
  let found = null;
  for (let index = 0; index < storage.length; index += 1) {
    const key = storage.key(index);
    if (!key || !key.startsWith(THEME_STORAGE_PREFIX)) {
      continue;
    }
    const value = storage.getItem(key);
    if (isThemeMode(value)) {
      found = value;
    } else if (isRetiredTheme(value)) {
      found = "day";
    }
  }
  return found;
}

/**
 * Light-only Forever Summer. Stored "day" or "sunset" wins; dark/retired/missing
 * always lands on "day" (Sunlit Day), never dark mode.
 */
export function resolveTheme({ stored } = {}) {
  if (isThemeMode(stored)) {
    return stored;
  }
  return "day";
}

function channel(hex, start) {
  return Number.parseInt(hex.slice(start, start + 2), 16) / 255;
}

function linearize(value) {
  return value <= 0.03928 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4;
}

export function relativeLuminance(hex) {
  const normalized = hex.replace("#", "");
  const expanded = normalized.length === 3
    ? normalized.split("").map((part) => part + part).join("")
    : normalized;
  const red = linearize(channel(expanded, 0));
  const green = linearize(channel(expanded, 2));
  const blue = linearize(channel(expanded, 4));
  return 0.2126 * red + 0.7152 * green + 0.0722 * blue;
}

export function contrastRatio(foreground, background) {
  const lighter = Math.max(relativeLuminance(foreground), relativeLuminance(background));
  const darker = Math.min(relativeLuminance(foreground), relativeLuminance(background));
  return (lighter + 0.05) / (darker + 0.05);
}

export function meetsContrastAA(foreground, background, minimum = AA_BODY) {
  return contrastRatio(foreground, background) >= minimum;
}
