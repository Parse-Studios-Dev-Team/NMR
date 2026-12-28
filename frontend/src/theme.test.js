import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { NMR, amountColor, DISPLAY_FONT_STACK, FONT_STACK, FORBIDDEN_FACES, displayFontFamily, fontFamily } from "./theme.js";
import tokens from "./theme.json";
import packageTokens from "../../design/theme.json";

function themeCss() {
  return readFileSync(join(dirname(fileURLToPath(import.meta.url)), "./theme.css"), "utf8");
}

function cssBlock(css, selector) {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const match = css.match(new RegExp(`${escaped}\\s*\\{[^}]*\\}`));
  expect(match, `missing ${selector} block`).toBeTruthy();
  return match[0];
}

test("paper tokens match the signed NMR-280 package", () => {
  expect(tokens.signedMode).toBe("light");
  expect(NMR).toEqual({
    paper: "#F7F3EA",
    surface: "#FFFFFF",
    ink: "#00092B",
    cream: "#F8F1E1",
    pink: "#FD2F80",
    yellow: "#FCEA07",
    teal: "#0AA8A8",
    coral: "#E04A32",
    muted: "#6B7385",
  });
  expect(NMR).toEqual({
    paper: tokens.modes.light.paper,
    surface: tokens.modes.light.surface,
    ink: tokens.modes.light.ink,
    cream: tokens.modes.light.cream,
    pink: tokens.modes.light.pink,
    yellow: tokens.modes.light.yellow,
    teal: tokens.modes.light.teal,
    coral: tokens.modes.light.coral,
    muted: tokens.modes.light.muted,
  });
});

test("amountColor uses text-safe income and expense tokens", () => {
  expect(amountColor("12.00")).toBe("var(--nmr-amount-income)");
  expect(amountColor("-12.00")).toBe("var(--nmr-amount-expense)");
});

test("frontend tokens match the durable design package", () => {
  expect(tokens.modes.light).toEqual(packageTokens.modes.light);
  expect(tokens.fonts.ui).toEqual(packageTokens.fonts.ui);
  expect(tokens.fonts.display).toEqual(packageTokens.fonts.display);
  expect(tokens.fonts.load).toEqual(packageTokens.fonts.load);
});

test("header logo is the traced asset not a text wordmark", () => {
  const svg = readFileSync(join(dirname(fileURLToPath(import.meta.url)), "../public/nmr-logo.svg"), "utf8");
  expect(svg).not.toMatch(/<text[\s>]/i);
  expect(svg).toMatch(/<path[\s>]/i);
  expect(svg).toMatch(/fill="#00092B"/);
  expect(svg).toMatch(/fill="#FD2F80"/);
  expect(svg.match(/fill="#FCEA07"/g)).toEqual(["fill=\"#FCEA07\""]);
});

test("UI font stack is Inter first and rejects carnival faces", () => {
  expect(FONT_STACK[0]).toBe("Inter");
  expect(fontFamily()).toBe('Inter, "Helvetica Neue", Helvetica, Arial, sans-serif');
  for (const face of FORBIDDEN_FACES) {
    expect(FONT_STACK.join(" ").toLowerCase()).not.toContain(face.toLowerCase());
  }
});

test("display stack is Newsreader for page titles and hero money only", () => {
  expect(DISPLAY_FONT_STACK[0]).toBe("Newsreader");
  expect(displayFontFamily()).toBe(
    '"Newsreader", "Iowan Old Style", "Palatino Linotype", Palatino, serif',
  );
  expect(tokens.fonts.load).toBe(
    "https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=Newsreader:opsz,wght@6..72,400;6..72,500;6..72,600&display=swap",
  );
  for (const face of FORBIDDEN_FACES) {
    expect(DISPLAY_FONT_STACK.join(" ").toLowerCase()).not.toContain(face.toLowerCase());
  }
});

test("index.html loads Rubik and Inter for Forever Summer", () => {
  const html = readFileSync(join(dirname(fileURLToPath(import.meta.url)), "../index.html"), "utf8");
  expect(html).toContain("family=Rubik:");
  expect(html).toContain("family=Inter:");
  expect(html).toContain("color-scheme: light only");
  expect(html).not.toMatch(/Anton|Impact/i);
});

test("viewport shrinks with the keyboard so short-window CTAs stay on screen", () => {
  const html = readFileSync(join(dirname(fileURLToPath(import.meta.url)), "../index.html"), "utf8");
  expect(html).toMatch(/interactive-widget=resizes-content/);
});

test("theme css wires chrome Inter and display Newsreader tokens", () => {
  const css = themeCss();
  expect(css).toMatch(/--nmr-font:\s*"Inter", "Helvetica Neue", Helvetica, Arial, sans-serif/);
  expect(css).toMatch(
    /--nmr-font-display:\s*"Newsreader", "Iowan Old Style", "Palatino Linotype", Palatino, serif/,
  );
  expect(css).toMatch(/\.nmr-page-title/);
  expect(css).toMatch(/\.nmr-hero-money/);
  expect(css).toMatch(/font-optical-sizing:\s*auto/);
  expect(css).toMatch(/tabular-nums/);
  expect(css).toMatch(/lining-nums/);
  expect(css).toMatch(/\.nmr-status-dot--processing/);
  expect(css).toMatch(/\.nmr-status-dot--cleared/);
  expect(css).toMatch(/\.nmr-ledger-row__payee/);
  expect(css).toMatch(/\.nmr-ledger-row__desc/);
  expect(css).toMatch(/\.nmr-ledger-register\s*\{[^}]*background:\s*var\(--nmr-paper\)/);
  expect(css).toMatch(/\.nmr-ledger-day-group\s*\{[^}]*gap:\s*var\(--nmr-space-3\)/);
  expect(css).toMatch(/\.nmr-ledger-row\s*\{[^}]*background:\s*var\(--nmr-register-card\)/);
  expect(css).toMatch(/\.nmr-ledger-row\s*\{[^}]*grid-template-columns:\s*40px minmax\(0, 1fr\) auto/);
  expect(css).toMatch(/\.nmr-ledger-row\s*\{[^}]*column-gap:\s*12px/);
  expect(css).toMatch(/\.nmr-ledger-row\s*\{[^}]*min-height:\s*56px/);
  expect(css).toMatch(/\.nmr-ledger-table\s*\{[^}]*table-layout:\s*fixed/);
  expect(css).toMatch(/\.nmr-ledger-table tr\s*\{[^}]*height:\s*56px/);
  expect(css).toMatch(/\.nmr-row-action\s*\{[^}]*opacity:\s*0/);
  expect(css).toMatch(/\.nmr-row-action\s*\{[^}]*visibility:\s*hidden/);
  expect(css).toMatch(/\.nmr-row-action\s*\{[^}]*pointer-events:\s*none/);
  expect(css).toMatch(/:focus-within \.nmr-row-action[\s\S]*?\{[^}]*visibility:\s*visible/);
  expect(css).toMatch(/:focus-within \.nmr-row-action[\s\S]*?\{[^}]*pointer-events:\s*auto/);
  expect(css).toMatch(/\.nmr-ledger-row:hover \.nmr-row-action/);
  expect(css).toMatch(/\.nmr-ledger-row:focus-within \.nmr-row-action/);
  expect(css).toMatch(/\.nmr-row--selected \.nmr-row-action/);
  expect(css).toMatch(/\.nmr-ledger-row__merchant\s*\{[^}]*width:\s*40px/);
  expect(css).toMatch(/\.nmr-ledger-row__merchant\s*\{[^}]*border-radius:\s*8\.8px/);
  expect(css).toMatch(/\.nmr-ledger-row__merchant\s*\{[^}]*box-shadow:\s*inset 0 0 0 1px rgba\(0, 9, 43, 0\.10\)/);
  expect(css).toMatch(/\.nmr-ledger-row__dot\s*\{[^}]*width:\s*12px/);
  expect(css).toMatch(/\.nmr-ledger-row__dot\s*\{[^}]*right:\s*-2px/);
  expect(css).toMatch(/\.nmr-ledger-row__dot\s*\{[^}]*bottom:\s*-2px/);
  expect(css).toMatch(/\.nmr-ledger-row__dot\s*\{[^}]*border:\s*2px solid var\(--nmr-dot-ring\)/);
  expect(css).toMatch(/\.nmr-ledger-payee\s*\{[^}]*gap:\s*12px/);
  expect(css).toMatch(/--nmr-register-muted:\s*#4A5160/);
  expect(css).toMatch(/\[data-theme="dark"\] \.nmr-ledger-register\s*\{[^}]*--nmr-dot-ring:\s*#161E3B/);
  expect(css).toMatch(/\[data-theme="dark"\] \.nmr-ledger-row[\s\S]*--nmr-dot-ring:\s*#161E3B/);
  expect(css).toMatch(/\[data-theme="dark"\] \.nmr-ledger-row[\s\S]*--nmr-ink:\s*#F8F1E1/);
  expect(css).not.toMatch(/\.nmr-ledger-row__glyph/);
  expect(css).toMatch(/\.nmr-ledger-row\s*\{[^}]*border-radius:\s*var\(--nmr-radius-lg\)/);
  expect(css).toMatch(/\.nmr-ledger-row\s*\{[^}]*box-shadow:\s*var\(--nmr-shadow-card\)/);
  expect(css).toMatch(/\.nmr-ledger-row:hover\s*\{[^}]*box-shadow:\s*var\(--nmr-shadow-card-hover\)/);
  expect(css).not.toMatch(/\.nmr-ledger-row \+ \.nmr-ledger-row\s*\{[^}]*border-top/);
  expect(css).toMatch(/\.nmr-ledger-row \.nmr-paper-link--edit\s*\{[^}]*color:\s*var\(--nmr-link\)/);
  expect(css).not.toMatch(/\.nmr-ledger-row__glyph--expense/);
  expect(css).not.toMatch(/\.nmr-ledger-row__glyph--income/);
  expect(css).toMatch(/\.nmr-status-pill--planned/);
  expect(css).toMatch(/\.nmr-status-pill--cleared/);
  expect(css).toMatch(/\.nmr-status-pill--quiet/);
  expect(css).toMatch(/\.nmr-month-flow\s*\{[^}]*background:\s*var\(--nmr-floor-card\)/);
  expect(css).toMatch(/\.nmr-month-flow\s*\{[^}]*border:\s*1px solid var\(--nmr-border\)/);
  expect(css).toMatch(/\.nmr-month-flow\s*\{[^}]*border-radius:\s*18px/);
  expect(css).toMatch(/\.nmr-month-flow\s*\{[^}]*box-shadow:\s*var\(--nmr-floor-shadow\)/);
  expect(css).toMatch(/\.nmr-month-flow__amount\s*\{[^}]*font-family:\s*var\(--nmr-font-display\)/);
  expect(css).toMatch(/\.nmr-month-flow__amount--income\s*,\s*\.nmr-month-flow__amount--net-positive\s*\{[^}]*color:\s*var\(--nmr-spend-bar\)/);
  expect(css).toMatch(/\.nmr-month-flow__amount--expense\s*\{[^}]*color:\s*var\(--nmr-floor-card-text\)/);
  expect(css).toMatch(/\.nmr-month-flow__amount--net-negative\s*\{[^}]*color:\s*var\(--nmr-flow-negative\)/);
  expect(css).not.toMatch(/\.nmr-month-flow__amount--expense\s*\{[^}]*--nmr-pink/);
  expect(css).toMatch(/\.nmr-ledger-row__amount\s*\{[^}]*font-weight:\s*650/);
  expect(css).toMatch(/\.nmr-ledger-row__payee\s*\{[^}]*font-size:\s*15px/);
  expect(css).toMatch(/\.nmr-ledger-row__payee\s*\{[^}]*font-weight:\s*600/);
  expect(css).toMatch(/\.nmr-ledger-row__meta\s*\{[^}]*font-size:\s*12\.5px/);
  expect(css).toMatch(/\.nmr-ledger-row__meta\s*\{[^}]*color:\s*var\(--nmr-register-muted\)/);
  expect(css).not.toMatch(/\.nmr-ledger-row__meta\s*\{[^}]*display:\s*flex/);
  expect(css).toMatch(/\.nmr-ledger-row__sep\s*\{[^}]*font-size:\s*16px/);
  expect(css).not.toMatch(/nmr-ledger-row__rail/);
  expect(css).not.toMatch(/nmr-ledger-row__plate/);
  expect(css).toMatch(/@media \(max-width: 600px\)[\s\S]*\.nmr-ledger-row\s*\{[^}]*border-radius:\s*var\(--nmr-radius-md\)/);
  expect(css).toMatch(/\.nmr-paper-link--edit/);
  expect(css).toMatch(/\.nmr-paper-link--delete/);
  expect(css).toMatch(
    /\.nmr-paper-link--touch\s*\{[^}]*min-width:\s*40px[^}]*min-height:\s*40px/,
  );
  expect(css).toMatch(/\.nmr-paper-link--touch\s*\{[^}]*background:\s*var\(--nmr-raised\)/);
  expect(css).toMatch(/\.nmr-paper-link--touch\s*\{[^}]*font-size:\s*14px/);
  expect(css).toMatch(/\.nmr-paper-link--touch\s*\{[^}]*border-radius:\s*999px/);
  expect(css).not.toMatch(/MuiFab|nmr-ledger-fab|nmr-scheduled-fab/);
  expect(css).toMatch(/\.nmr-text-cta/);
  expect(css).toMatch(/--nmr-border-quiet:\s*rgba\(0, 9, 43, 0\.12\)/);
  expect(css).toMatch(/--nmr-shadow-card:\s*none/);
  expect(css).toMatch(/--nmr-shadow-card-hover:\s*none/);
  expect(css).toMatch(/\.nmr-drawer-field--boxed input:-webkit-autofill/);
  expect(css).toMatch(/\.nmr-drawer-footer\s*\{[^}]*background:\s*var\(--nmr-paper\)/);
  expect(css).toMatch(/\.nmr-drawer-footer:empty\s*\{[^}]*display:\s*none/);
  expect(css).toMatch(/\.nmr-sticky-cta\s*\{[^}]*position:\s*sticky/);
  expect(css).toMatch(/\.nmr-sticky-cta\s*\{[^}]*background:\s*var\(--nmr-surface\)/);
  expect(css).toMatch(/\.nmr-month-field input\[type="month"\]::-webkit-calendar-picker-indicator/);
  expect(css).toMatch(/\.nmr-month-stepper\s*\{/);
  expect(css).toMatch(/\.nmr-month-stepper__label\s*\{[^}]*font-family:\s*var\(--nmr-round-font\)/);
  expect(css).toMatch(/\.nmr-month-chevron\s*\{[^}]*background:\s*rgba\(0, 9, 43, 0\.06\)/);
  expect(css).not.toMatch(/MuiFab|nmr-month-fab/);
  expect(css).toMatch(/\.nmr-nav-item\.active/);
  expect(css).toMatch(/\.nmr-nav-item\.active \.nmr-icon/);
  expect(css).toMatch(/\.nmr-wordmark/);
  expect(css).not.toMatch(/\.nmr-wordmark[^{]*\{[^}]*line-through/);
  expect(css).not.toMatch(/CalendarMonth|MuiSvgIcon-root/);
});

test("month stepper label yields at 320 so chevrons keep a 40px hit area", () => {
  const css = themeCss();
  const label = cssBlock(css, ".nmr-month-stepper__label");
  const chevron = cssBlock(css, ".nmr-month-chevron");
  const stepper = cssBlock(css, ".nmr-month-stepper");

  expect(label).not.toMatch(/min-width:\s*220px/);
  expect(label).toMatch(/min-width:\s*0/);
  expect(label).toMatch(/overflow:\s*hidden/);
  expect(label).toMatch(/text-overflow:\s*ellipsis/);
  expect(label).toMatch(/white-space:\s*nowrap/);
  expect(label).toMatch(/font-size:\s*18px/);
  expect(label).toMatch(/font-weight:\s*600/);
  expect(chevron).toMatch(/min-width:\s*40px/);
  expect(chevron).toMatch(/min-height:\s*40px/);
  expect(chevron).toMatch(/width:\s*48px/);
  expect(chevron).toMatch(/height:\s*48px/);
  expect(chevron).toMatch(/flex-shrink:\s*0/);
  expect(stepper).toMatch(/min-width:\s*0/);
});

test("flow swatches reuse teal and pink and keep the cream ring and hairline", () => {
  const css = themeCss();
  const income = cssBlock(css, ".nmr-flow-swatch--income");
  const expense = cssBlock(css, ".nmr-flow-swatch--expense");
  const rowDot = cssBlock(css, ".nmr-ledger-row__dot");
  const legendDot = cssBlock(css, ".nmr-flow-legend__dot");

  expect(income).toMatch(/background:\s*var\(--nmr-teal\)/);
  expect(expense).toMatch(/background:\s*var\(--nmr-ink\)/);
  expect(income).not.toMatch(/#[0-9a-fA-F]{3,8}/);
  expect(expense).not.toMatch(/#[0-9a-fA-F]{3,8}/);
  expect(css).not.toMatch(/\.nmr-status-swatch--/);
  expect(rowDot).toMatch(/width:\s*12px/);
  expect(rowDot).toMatch(/border:\s*2px solid var\(--nmr-dot-ring\)/);
  expect(rowDot).toMatch(/box-shadow:\s*inset 0 0 0 1px #00092B/);
  expect(rowDot).not.toMatch(/box-shadow:\s*0 0 0 1px #00092B/);
  expect(legendDot).toMatch(/border:\s*2px solid var\(--nmr-dot-ring\)/);
  expect(legendDot).toMatch(/box-shadow:\s*inset 0 0 0 1px #00092B/);
});

test("signed register amounts use the same cream-card tokens in light and warm graphite", () => {
  const css = themeCss();
  const light = css.slice(0, css.indexOf('[data-theme="dark"]'));
  const darkStart = css.indexOf('[data-theme="dark"]');
  const dark = css.slice(darkStart);
  expect(light).toMatch(/--nmr-amount-expense:\s*#00092B/i);
  expect(light).toMatch(/--nmr-amount-income:\s*#066C6C/i);
  expect(dark).toMatch(/--nmr-amount-expense:\s*#F8F1E1/i);
  expect(dark).toMatch(/--nmr-amount-income:\s*#7DCFC0/i);

  const expense = cssBlock(css, ".nmr-register-amount--expense");
  const income = cssBlock(css, ".nmr-register-amount--income");
  const zero = cssBlock(css, ".nmr-register-amount--zero");
  expect(expense).toMatch(/color:\s*var\(--nmr-amount-expense\)/);
  expect(income).toMatch(/color:\s*var\(--nmr-amount-income\)/);
  expect(zero).toMatch(/color:\s*var\(--nmr-register-ink\)/);
  expect(zero).toMatch(/font-weight:\s*650/);
  expect(expense).not.toMatch(/--nmr-expense-text|#BB321C|#2F6B5E/);
  expect(income).not.toMatch(/--nmr-income-text|#BB321C|#2F6B5E/);

  const amount = cssBlock(css, ".nmr-ledger-row__amount");
  expect(amount).toMatch(/font-size:\s*15px/);
  expect(amount).toMatch(/font-weight:\s*650/);
  expect(amount).toMatch(/font-variant-numeric:\s*tabular-nums lining-nums/);
  expect(amount).toMatch(/text-align:\s*right/);

  const day = cssBlock(css, ".nmr-ledger-day");
  const header = cssBlock(css, ".nmr-ledger-table th");
  expect(day).toMatch(/font-size:\s*12px/);
  expect(day).toMatch(/color:\s*var\(--nmr-register-muted\)/);
  expect(header).toMatch(/font-size:\s*11px/);
  expect(header).toMatch(/color:\s*var\(--nmr-register-muted\)/);
});
