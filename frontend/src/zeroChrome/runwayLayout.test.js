import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, test } from "vitest";
import { contrastRatio, meetsContrastAA } from "../themeModes.js";
import {
  computeRunwayPlotInsets,
  computeScrubTooltipPlacement,
  runwayRailSafeLeft,
} from "./runwayWaveGeometry.js";

function zeroChromeCss() {
  return readFileSync(join(dirname(fileURLToPath(import.meta.url)), "../zeroChrome.css"), "utf8");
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

describe("Runway hover tooltip stacking and contrast (NMR-UI-042, NMR-UI-044)", () => {
  test("raises .zc-scrub above the floating .zc-rail so the readout cannot tuck behind nav chrome", () => {
    const css = zeroChromeCss();
    const scrub = selectorBlock(css, ".zc-scrub {");
    const rail = selectorBlock(css, ".zc-rail {");
    const scrubZ = Number(scrub.match(/z-index:\s*(\d+)/)?.[1]);
    const railZ = Number(rail.match(/z-index:\s*(\d+)/)?.[1]);
    expect(scrubZ).toBeGreaterThan(railZ);
  });

  test("keeps the Runway duration chooser above the date tooltip so 14D/30D stay visible and clickable", () => {
    const css = zeroChromeCss();
    const main = selectorBlock(css, 'body[data-screen="runway"] #main.zc-main {');
    const rail = selectorBlock(
      css,
      'body[data-screen="runway"] .zc-brand,\nbody[data-screen="runway"] .zc-strip,\nbody[data-screen="runway"] .zc-rail,\nbody[data-screen="runway"] .zc-bottom {',
    );
    const tools = selectorBlock(css, 'body[data-screen="runway"] .zc-tools {');
    const scrub = selectorBlock(css, ".zc-scrub {");
    const mainZ = Number(main.match(/z-index:\s*(\d+)/)?.[1]);
    const railZ = Number(rail.match(/z-index:\s*(\d+)/)?.[1]);
    const toolsZ = Number(tools.match(/z-index:\s*(\d+)/)?.[1]);
    const scrubZ = Number(scrub.match(/z-index:\s*(\d+)/)?.[1]);
    // #main is the stacking context that contains the chooser; a child z-index
    // cannot escape it. Raise that context above the tooltip, then keep chrome
    // above #main so the rail stays clickable.
    expect(mainZ).toBeGreaterThan(scrubZ);
    expect(railZ).toBeGreaterThan(mainZ);
    expect(tools).toMatch(/position:\s*relative/);
    expect(toolsZ).toBeGreaterThan(0);
    expect(scrub).toMatch(/pointer-events:\s*none/);
  });

  test("uses WCAG AA pink text for tooltip bill amounts on the white readout", () => {
    const css = zeroChromeCss();
    const bills = selectorBlock(css, ".zc-scrub ul {");
    expect(bills).toMatch(/color:\s*#B81256/i);
    expect(meetsContrastAA("#B81256", "#FFFFFF")).toBe(true);
    expect(contrastRatio("#B81256", "#FFFFFF")).toBeGreaterThanOrEqual(4.5);
    expect(contrastRatio("#FD2F80", "#FFFFFF")).toBeLessThan(4.5);
  });

  test("Below floor pill text on soft blush stays at or above 4.5:1", () => {
    const css = zeroChromeCss();
    expect(css).toContain("--floor-bg: #FDE5EE");
    expect(css).toContain("--floor-fg: #980C46");
    expect(meetsContrastAA("#980C46", "#FDE5EE")).toBe(true);
    expect(contrastRatio("#980C46", "#FDE5EE")).toBeGreaterThanOrEqual(4.5);
  });
});

describe("desktop left gutter stays clear of the rail at common widths (NMR-UI-043)", () => {
  test.each([900, 1024, 1200, 1440])("plot left edge sits past the rail safe boundary at %ipx", (width) => {
    const insets = computeRunwayPlotInsets({ width });
    expect(insets.left).toBeGreaterThan(runwayRailSafeLeft(width));
    const todayTip = computeScrubTooltipPlacement({
      cursorX: insets.left,
      cursorY: 360,
      tooltipWidth: 196,
      tooltipHeight: 88,
      viewportWidth: width,
      viewportHeight: 800,
      safeLeft: runwayRailSafeLeft(width),
      safeRight: width - 12,
    });
    expect(todayTip.anchor).toBe("right");
    expect(todayTip.left).toBeGreaterThan(insets.left);
  });
});
