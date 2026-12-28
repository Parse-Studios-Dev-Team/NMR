import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { contrastRatio } from "./themeModes.js";

function themeCss() {
  return readFileSync(join(dirname(fileURLToPath(import.meta.url)), "./theme.css"), "utf8");
}

function selectorBlock(css, selector) {
  const start = css.indexOf(selector);
  expect(start, `missing ${selector}`).toBeGreaterThanOrEqual(0);
  const open = css.indexOf("{", start);
  let depth = 0;
  for (let index = open; index < css.length; index += 1) {
    if (css[index] === "{") {
      depth += 1;
    } else if (css[index] === "}") {
      depth -= 1;
      if (depth === 0) {
        return css.slice(open + 1, index);
      }
    }
  }
  throw new Error(`unclosed ${selector}`);
}

test("each theme has one card fill and one raised well", () => {
  const css = themeCss();
  const light = css.slice(0, css.indexOf('[data-theme="dark"]'));
  const dark = selectorBlock(css, '[data-theme="dark"]');
  expect(light).toMatch(/--nmr-paper:\s*#f7f3ea/i);
  expect(light).toMatch(/--nmr-card-bg:\s*#FFFFFF/i);
  expect(light).toMatch(/--nmr-raised:\s*#FFFDF7/i);
  expect(light).toMatch(/--nmr-card-hairline:\s*rgba\(0,\s*9,\s*43,\s*0\.12\)/);
  expect(light).toMatch(/--nmr-amount-expense:\s*#00092B/i);
  expect(light).toMatch(/--nmr-amount-income:\s*#066C6C/i);
  expect(light).toMatch(/--chart-line:\s*#00092B/i);
  expect(light).toMatch(/--chart-fill:\s*rgba\(47,\s*107,\s*94,\s*0\.16\)/);
  expect(light).toMatch(/--floor:\s*#2F6B5E/i);

  expect(dark).toMatch(/--bg:\s*#00092B/i);
  expect(dark).toMatch(/--card-bg:\s*#161E3B/i);
  expect(dark).toMatch(/--nmr-raised:\s*#232944/i);
  expect(dark).toMatch(/--border:\s*#32374F/i);
  expect(dark).toMatch(/--text:\s*#F8F1E1/i);
  expect(dark).toMatch(/--text-muted:\s*#B3B0AE/i);
  expect(dark).toMatch(/--nmr-amount-expense:\s*#F8F1E1/i);
  expect(dark).toMatch(/--nmr-amount-income:\s*#7DCFC0/i);
  expect(dark).toMatch(/--nmr-pink:\s*#FD2F80/i);
  expect(dark).toMatch(/--chart-line:\s*#F8F1E1/i);
  expect(dark).toMatch(/--chart-fill:\s*transparent/i);
  expect(dark).toMatch(/--floor:\s*#F8F1E1/i);
  expect(dark).toMatch(/--nmr-banner-bar:\s*#E88282/i);
  expect(css.toLowerCase()).not.toContain("ne" + "on");
});

test("card text and amount pairs clear WCAG AA on the one card fill", () => {
  const pairs = [
    ["light ink", "#00092B", "#F8F1E1", 4.5],
    ["light muted", "#5E6575", "#F8F1E1", 4.5],
    ["light register meta", "#4A5160", "#FFFDF7", 4.5],
    ["light expense", "#00092B", "#F8F1E1", 4.5],
    ["light income", "#066C6C", "#F8F1E1", 4.5],
    ["light on-track", "#066262", "#F8F1E1", 4.5],
    ["dark text", "#F8F1E1", "#161E3B", 4.5],
    ["dark muted", "#B3B0AE", "#161E3B", 4.5],
    ["dark muted on raised", "#B3B0AE", "#232944", 4.5],
    ["dark expense", "#F8F1E1", "#161E3B", 4.5],
    ["dark income", "#7DCFC0", "#161E3B", 4.5],
    ["button ink", "#FFFFFF", "#DC1A6A", 4.5],
  ];
  for (const [name, fg, bg, min] of pairs) {
    const score = contrastRatio(fg, bg);
    expect(score, `${name} ${fg} on ${bg} is ${score.toFixed(2)}`).toBeGreaterThanOrEqual(min);
  }
  const bars = [
    ["dark banner", "#E88282", "#232944"],
    ["dark dot expense", "#E88282", "#161E3B"],
    ["light floor", "#2F6B5E", "#F8F1E1"],
  ];
  for (const [name, fg, bg] of bars) {
    const score = contrastRatio(fg, bg);
    expect(score, `${name} ${fg} on ${bg} is ${score.toFixed(2)}`).toBeGreaterThanOrEqual(3);
  }
});

test("on-track pills are transparent and allocated pills follow the theme", () => {
  const css = themeCss();
  const lightOnTrack = css.match(/\.nmr-envelope-status--on-track\s*\{[^}]*\}/);
  expect(lightOnTrack?.[0]).toMatch(/background(?:-color)?:\s*transparent/);
  expect(lightOnTrack?.[0]).toMatch(/#066262/i);
  expect(css).toMatch(/\[data-theme="dark"\] \.nmr-envelope-status--on-track\s*\{[^}]*transparent/);
  expect(css).toMatch(/\[data-theme="dark"\] \.nmr-envelope-status--on-track\s*\{[^}]*#7DCFC0/i);
  expect(css).toMatch(/\[data-theme="dark"\] \.nmr-envelope-status--allocated,\s*\[data-theme="dark"\] \.nmr-envelope-status--low\s*\{[^}]*#EE8100/i);
  expect(css).toMatch(/\[data-theme="dark"\] \.nmr-envelope-status--allocated,\s*\[data-theme="dark"\] \.nmr-envelope-status--low\s*\{[^}]*#00092B/i);
});

test("register dot ring matches the row surface and dark rows are not cream", () => {
  const css = themeCss();
  const light = css.slice(0, css.indexOf('[data-theme="dark"]'));
  expect(light).toMatch(/--nmr-dot-ring:\s*#FFFDF7/i);
  expect(css).toMatch(/\[data-theme="dark"\] \.nmr-ledger-row[\s\S]*--nmr-dot-ring:\s*#161E3B/i);
  expect(css).toMatch(/\[data-theme="dark"\] \.nmr-ledger-row[\s\S]*background:\s*#161E3B/i);
  expect(css).not.toMatch(/\[data-theme="dark"\] \.nmr-ledger-row[\s\S]*background:\s*#EDE6DA/i);
  expect(css).toMatch(/\[data-theme="dark"\] \.nmr-flow-swatch--expense\s*\{[^}]*#E88282/i);
  expect(css).toMatch(/\[data-theme="dark"\] \.nmr-flow-swatch--income\s*\{[^}]*#F8F1E1/i);
});
