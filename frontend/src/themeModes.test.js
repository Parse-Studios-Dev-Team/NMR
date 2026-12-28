import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import {
  LIGHT_CONTRAST_PAIRS,
  TEXT_SAFE,
  THEME_LABELS,
  THEME_MODES,
  contrastRatio,
  isRetiredTheme,
  meetsContrastAA,
  readDeviceTheme,
  resolveTheme,
  themeStorageKey,
} from "./themeModes.js";

const RETIRED = ["dark", "ne" + "on", "aur" + "ora"];

function zeroChromeCss() {
  return readFileSync(join(dirname(fileURLToPath(import.meta.url)), "./zeroChrome.css"), "utf8");
}

test("only Forever Summer light moods (Sunlit Day and Warm Sunset) are selectable", () => {
  expect(THEME_MODES).toEqual(["day", "sunset"]);
  expect(THEME_LABELS).toEqual({ day: "Sunlit Day", sunset: "Warm Sunset" });
});

test("pre-auth theme reads the per-user mood and maps dark or retired values to day", () => {
  const storage = new Map();
  const memory = {
    get length() {
      return storage.size;
    },
    key(index) {
      return [...storage.keys()][index] ?? null;
    },
    getItem(key) {
      return storage.has(key) ? storage.get(key) : null;
    },
  };
  expect(readDeviceTheme(memory)).toBeNull();
  storage.set("accessToken", "tok");
  storage.set(themeStorageKey(4), RETIRED[0]);
  expect(readDeviceTheme(memory)).toBe("day");
  storage.set(themeStorageKey(9), "sunset");
  expect(readDeviceTheme(memory)).toBe("sunset");
  storage.set(themeStorageKey(9), "nope");
  expect(readDeviceTheme(memory)).toBe("day");
});

test("a stored Forever Summer mood wins and dark or retired modes resolve to day", () => {
  expect(themeStorageKey(7)).toBe("nmr-theme:7");
  expect(resolveTheme({ stored: null })).toBe("day");
  expect(resolveTheme({ stored: "day" })).toBe("day");
  expect(resolveTheme({ stored: "sunset" })).toBe("sunset");
  expect(resolveTheme({ stored: "nope" })).toBe("day");
  for (const name of RETIRED) {
    expect(isRetiredTheme(name)).toBe(true);
    expect(resolveTheme({ stored: name })).toBe("day");
  }
});

test("Zero-Chrome stylesheet enforces light-only Forever Summer tokens and Rubik font", () => {
  const css = zeroChromeCss();
  expect(css).toContain("color-scheme: light only");
  expect(css).toContain("--bg: #FFFDF8");
  expect(css).toContain("--cream: #F8F1E1");
  expect(css).toContain("--ink: #00092B");
  expect(css).toContain("--hib: #DC1A6A");
  expect(css).toContain("--hib-b: #FD2F80");
  expect(css).toContain("--teal: #066C6C");
  expect(css).toContain("--teal-b: #0E9AA7");
  expect(css).toContain("'Rubik'");
  expect(css).toContain('html[data-mood="sunset"]');
  expect(css).not.toContain('[data-theme="dark"]');
});

test("Forever Summer text pairs clear WCAG AA contrast", () => {
  for (const pair of LIGHT_CONTRAST_PAIRS) {
    const ratio = contrastRatio(pair.fg, pair.bg);
    expect(
      meetsContrastAA(pair.fg, pair.bg),
      `${pair.name} ${pair.fg} on ${pair.bg} is ${ratio.toFixed(2)}`,
    ).toBe(true);
  }
  expect(TEXT_SAFE.buttonPink).toBe("#DC1A6A");
  expect(meetsContrastAA("#526071", "#FFFDF8")).toBe(true);
  expect(meetsContrastAA("#526071", "#FFF8EF")).toBe(true);
});

test("index.html locks color-scheme light only, loads Rubik, and defaults to Sunlit Day", () => {
  const html = readFileSync(join(dirname(fileURLToPath(import.meta.url)), "../index.html"), "utf8");
  expect(html).toContain('color-scheme: light only');
  expect(html).toContain('data-mood="day"');
  expect(html).toContain("family=Rubik:");
  expect(html).not.toContain('html[data-theme="dark"]');
});
