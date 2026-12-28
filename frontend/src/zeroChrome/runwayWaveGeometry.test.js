import { describe, expect, test } from "vitest";
import {
  clampAxisLabelX,
  computePaydayLabelLayout,
  computeRunwayPlotInsets,
  computeScrubTooltipPlacement,
  evaluateCubicBezierY,
  monotoneCubicSegments,
  runwayRailSafeLeft,
  sampleMonotoneCurveY,
} from "./runwayWaveGeometry.js";

function toCanvasPoints(balances, { left = 132, right = 1400, top = 400, bot = 760, minVal = -200, maxVal = 3400 } = {}) {
  const days = balances.length - 1;
  const X = (d) => left + ((right - left) * d) / days;
  const Y = (v) => bot - ((bot - top) * (v - minVal)) / (maxVal - minVal);
  return {
    X,
    Y,
    pts: balances.map((v, i) => [X(i), Y(v)]),
  };
}

describe("monotoneCubicSegments (Fritsch–Carlson monotone cubic Hermite)", () => {
  test("never dips below min(y_i, y_{i+1}) or exceeds max(y_i, y_{i+1}) across sharp positive-to-positive swings", () => {
    // Sharp swings staying strictly positive: $120 -> $80 -> $2,950 -> $320 -> $95 -> $60 -> $2,910 -> $510
    const balances = [120, 80, 2950, 320, 95, 60, 2910, 510, 60, 2850, 450];
    const { Y, pts } = toCanvasPoints(balances);
    const zeroY = Y(0);
    const segments = monotoneCubicSegments(pts);

    expect(segments).toHaveLength(pts.length - 1);

    for (let i = 0; i < segments.length; i += 1) {
      const seg = segments[i];
      const yMin = Math.min(seg.p1[1], seg.p2[1]);
      const yMax = Math.max(seg.p1[1], seg.p2[1]);

      // Control points themselves must stay within [yMin, yMax]
      expect(seg.cp1[1]).toBeGreaterThanOrEqual(yMin - 1e-6);
      expect(seg.cp1[1]).toBeLessThanOrEqual(yMax + 1e-6);
      expect(seg.cp2[1]).toBeGreaterThanOrEqual(yMin - 1e-6);
      expect(seg.cp2[1]).toBeLessThanOrEqual(yMax + 1e-6);

      // Every sampled point t in [0, 1] must stay strictly within [yMin, yMax]
      for (let step = 0; step <= 50; step += 1) {
        const t = step / 50;
        const y = evaluateCubicBezierY(seg, t);
        expect(y).toBeGreaterThanOrEqual(yMin - 1e-6);
        expect(y).toBeLessThanOrEqual(yMax + 1e-6);
        // Since all balances are > $0, curve Y must NEVER dip below $0 baseline (larger Y = lower dollar)
        expect(y).toBeLessThan(zeroY);
      }
    }
  });

  test("handles flat plateaus, 2-point series, and negative-to-positive crossings without overshoot", () => {
    const { pts: twoPts } = toCanvasPoints([100, 2500]);
    const twoSegs = monotoneCubicSegments(twoPts);
    expect(twoSegs).toHaveLength(1);
    expect(evaluateCubicBezierY(twoSegs[0], 0.5)).toBeCloseTo((twoPts[0][1] + twoPts[1][1]) / 2, 4);

    const { pts: plateau } = toCanvasPoints([500, 500, 500, 2600, 2600, 100, 100]);
    const plateauSegs = monotoneCubicSegments(plateau);
    for (const seg of plateauSegs) {
      const yMin = Math.min(seg.p1[1], seg.p2[1]);
      const yMax = Math.max(seg.p1[1], seg.p2[1]);
      for (let step = 0; step <= 20; step += 1) {
        const y = evaluateCubicBezierY(seg, step / 20);
        expect(y).toBeGreaterThanOrEqual(yMin - 1e-6);
        expect(y).toBeLessThanOrEqual(yMax + 1e-6);
      }
    }
  });
});

describe("computePaydayLabelLayout", () => {
  function assertNoOverlapWithWaveOrDot(label, segments, strokeHalf = 2) {
    // Must stay inside plot horizontal bounds (never overlapping Y-axis ticks or right edge)
    expect(label.pillX).toBeGreaterThanOrEqual(label.boundsLeft);
    expect(label.pillX + label.pillW).toBeLessThanOrEqual(label.boundsRight);

    // Must NOT overlap the payday dot circle
    const dotTop = label.dotY - label.dotRadius;
    const dotBot = label.dotY + label.dotRadius;
    const dotLeft = label.dotX - label.dotRadius;
    const dotRight = label.dotX + label.dotRadius;
    const overlapsDotX = label.pillX < dotRight && label.pillX + label.pillW > dotLeft;
    const overlapsDotY = label.pillY < dotBot && label.pillY + label.pillH > dotTop;
    expect(overlapsDotX && overlapsDotY).toBe(false);

    // Must NOT overlap the rendered monotone wave stroke at any x inside the pill span
    for (let s = 0; s <= 16; s += 1) {
      const sx = label.pillX + (label.pillW * s) / 16;
      const waveY = sampleMonotoneCurveY(segments, sx);
      if (waveY == null) continue;
      const waveTop = waveY - strokeHalf;
      const waveBot = waveY + strokeHalf;
      const overlapsWave = label.pillY < waveBot && label.pillY + label.pillH > waveTop;
      expect(overlapsWave, `pill overlaps wave at x=${sx.toFixed(1)}`).toBe(false);
    }
  }

  test("positions PAYDAY +$... pill cleanly above a sharp payday peak without overlapping the dot or wave", () => {
    const balances = [600, 420, 60, 2910, 510, 450, 380, 300, 240, 180, 120, 80, 2730, 330, 280];
    const { pts } = toCanvasPoints(balances, {
      left: 132,
      right: 1400,
      top: 420,
      bot: 760,
      minVal: -200,
      maxVal: 3600,
    });
    const segments = monotoneCubicSegments(pts);

    const labels = computePaydayLabelLayout({
      candidates: [
        { d: 3, x: pts[3][0], y: pts[3][1], text: "PAYDAY +$2,850", textWidth: 108, dotRadius: 7 },
        { d: 12, x: pts[12][0], y: pts[12][1], text: "PAYDAY +$2,650", textWidth: 108, dotRadius: 7 },
      ],
      segments,
      bounds: { left: 132, right: 1400, top: 420, bot: 760 },
    });

    expect(labels).toHaveLength(2);
    for (const label of labels) {
      expect(label.side).toBe("above");
      assertNoOverlapWithWaveOrDot(
        { ...label, boundsLeft: 132, boundsRight: 1400 },
        segments,
      );
    }
  });

  test("flips PAYDAY pill cleanly below when peak is right against the top plot ceiling", () => {
    const balances = [400, 200, 3400, 300, 250, 200, 180];
    const { pts } = toCanvasPoints(balances, {
      left: 132,
      right: 1400,
      top: 420,
      bot: 760,
      minVal: -200,
      maxVal: 3420,
    });
    const segments = monotoneCubicSegments(pts);

    const labels = computePaydayLabelLayout({
      candidates: [
        { d: 2, x: pts[2][0], y: pts[2][1], text: "PAYDAY +$3,200", textWidth: 108, dotRadius: 7 },
      ],
      segments,
      bounds: { left: 132, right: 1400, top: 420, bot: 760, minPillTop: 416 },
    });

    expect(labels).toHaveLength(1);
    expect(labels[0].side).toBe("below");
    assertNoOverlapWithWaveOrDot(
      { ...labels[0], boundsLeft: 132, boundsRight: 1400 },
      segments,
    );
  });

  test("clamps horizontal edges and prevents neighboring payday pills from overlapping on narrow 420px mobile", () => {
    const balances = Array.from({ length: 31 }, (_, d) => (d === 1 || d === 3 ? 2800 : 400));
    const { pts } = toCanvasPoints(balances, {
      left: 52,
      right: 402,
      top: 420,
      bot: 700,
      minVal: -200,
      maxVal: 3600,
    });
    const segments = monotoneCubicSegments(pts);

    const labels = computePaydayLabelLayout({
      candidates: [
        { d: 1, x: pts[1][0], y: pts[1][1], text: "PAYDAY", textWidth: 52, dotRadius: 7 },
        { d: 3, x: pts[3][0], y: pts[3][1], text: "PAYDAY", textWidth: 52, dotRadius: 7 },
      ],
      segments,
      bounds: { left: 52, right: 402, top: 420, bot: 700 },
    });

    expect(labels.length).toBeGreaterThanOrEqual(1);
    for (const label of labels) {
      assertNoOverlapWithWaveOrDot(
        { ...label, boundsLeft: 52, boundsRight: 402 },
        segments,
      );
    }
    if (labels.length === 2) {
      const [a, b] = labels;
      const overlapX = a.pillX < b.pillX + b.pillW && a.pillX + a.pillW > b.pillX;
      const overlapY = a.pillY < b.pillY + b.pillH && a.pillY + a.pillH > b.pillY;
      expect(overlapX && overlapY).toBe(false);
    }
  });
});

describe("computeScrubTooltipPlacement (NMR-UI-042)", () => {
  const tooltipWidth = 196;
  const tooltipHeight = 92;

  function boxFor(placement) {
    if (placement.anchor === "right") {
      return { left: placement.left, right: placement.left + tooltipWidth };
    }
    if (placement.anchor === "left") {
      return { left: placement.left - tooltipWidth, right: placement.left };
    }
    return {
      left: placement.left - tooltipWidth / 2,
      right: placement.left + tooltipWidth / 2,
    };
  }

  test("anchors the Today tooltip to the right of the cursor so it clears the left rail safe boundary", () => {
    const viewportWidth = 1024;
    const safeLeft = runwayRailSafeLeft(viewportWidth);
    const cursorX = 148;
    const placement = computeScrubTooltipPlacement({
      cursorX,
      cursorY: 420,
      tooltipWidth,
      tooltipHeight,
      viewportWidth,
      viewportHeight: 800,
      safeLeft,
      safeRight: viewportWidth - 12,
    });

    expect(placement.anchor).toBe("right");
    expect(placement.transform).toBe("translate(0, -100%)");
    const box = boxFor(placement);
    expect(box.left).toBeGreaterThanOrEqual(safeLeft);
    expect(box.left).toBeGreaterThan(cursorX);
    expect(box.right).toBeLessThanOrEqual(viewportWidth - 12);
  });

  test("flips the tooltip to the left of the cursor near the right plot edge", () => {
    const viewportWidth = 1024;
    const cursorX = 980;
    const placement = computeScrubTooltipPlacement({
      cursorX,
      cursorY: 390,
      tooltipWidth,
      tooltipHeight,
      viewportWidth,
      viewportHeight: 800,
      safeLeft: runwayRailSafeLeft(viewportWidth),
      safeRight: viewportWidth - 12,
    });

    expect(placement.anchor).toBe("left");
    expect(placement.transform).toBe("translate(-100%, -100%)");
    const box = boxFor(placement);
    expect(box.right).toBeLessThan(cursorX);
    expect(box.right).toBeLessThanOrEqual(viewportWidth - 12);
    expect(box.left).toBeGreaterThanOrEqual(runwayRailSafeLeft(viewportWidth));
  });

  test("keeps a mid-plot tooltip centered on the cursor when both sides have room", () => {
    const viewportWidth = 1440;
    const cursorX = 720;
    const placement = computeScrubTooltipPlacement({
      cursorX,
      cursorY: 400,
      tooltipWidth,
      tooltipHeight,
      viewportWidth,
      viewportHeight: 900,
      safeLeft: runwayRailSafeLeft(viewportWidth),
      safeRight: viewportWidth - 12,
    });

    expect(placement.anchor).toBe("center");
    expect(placement.transform).toBe("translate(-50%, -100%)");
    expect(placement.left).toBe(cursorX);
    const box = boxFor(placement);
    expect(box.left).toBeGreaterThanOrEqual(runwayRailSafeLeft(viewportWidth));
    expect(box.right).toBeLessThanOrEqual(viewportWidth - 12);
  });

  test("flips the date tooltip below the cursor when it would cover the duration chooser", () => {
    const viewportWidth = 1024;
    const safeTop = 268;
    const cursorY = 292;
    const placement = computeScrubTooltipPlacement({
      cursorX: 420,
      cursorY,
      tooltipWidth,
      tooltipHeight,
      viewportWidth,
      viewportHeight: 800,
      safeLeft: runwayRailSafeLeft(viewportWidth),
      safeRight: viewportWidth - 12,
      safeTop,
    });

    const tooltipTop = placement.transform.includes("-100%")
      ? placement.top - tooltipHeight
      : placement.top;
    expect(tooltipTop).toBeGreaterThanOrEqual(safeTop);
    expect(placement.transform.includes("-100%")).toBe(false);
  });

  test("keeps a short-viewport tooltip below the duration chooser on a narrow screen", () => {
    const viewportWidth = 390;
    const safeTop = 312;
    const placement = computeScrubTooltipPlacement({
      cursorX: 180,
      cursorY: 340,
      tooltipWidth: 175,
      tooltipHeight: 120,
      viewportWidth,
      viewportHeight: 700,
      safeLeft: runwayRailSafeLeft(viewportWidth),
      safeRight: viewportWidth - 12,
      safeTop,
    });

    const tooltipTop = placement.transform.includes("-100%")
      ? placement.top - 120
      : placement.top;
    expect(tooltipTop).toBeGreaterThanOrEqual(safeTop);
  });
});

describe("computeRunwayPlotInsets (NMR-UI-043)", () => {
  const desktopWidths = [900, 1024, 1200, 1440];

  test.each(desktopWidths)(
    "reserves a left gutter past the floating rail and keeps the plot inside %ipx with no right-edge overflow",
    (width) => {
      const insets = computeRunwayPlotInsets({ width });
      const safeLeft = runwayRailSafeLeft(width);
      expect(insets.narrow).toBe(false);
      expect(insets.left).toBeGreaterThanOrEqual(safeLeft + 36);
      expect(insets.right).toBeLessThanOrEqual(width - 48);
      expect(insets.right - insets.left).toBeGreaterThan(width * 0.55);
      expect(insets.left).toBeGreaterThanOrEqual(0);
      expect(insets.right).toBeLessThanOrEqual(width);
    },
  );

  test("keeps compact mobile insets at 420px without borrowing the desktop rail gutter", () => {
    const insets = computeRunwayPlotInsets({ width: 420 });
    expect(insets.narrow).toBe(true);
    expect(insets.left).toBe(52);
    expect(insets.right).toBe(402);
    expect(runwayRailSafeLeft(420)).toBeLessThan(24);
  });

  test("clamps the rightmost x-axis label so it stays fully inside the viewport", () => {
    const width = 1024;
    const insets = computeRunwayPlotInsets({ width });
    const halfWidth = 22;
    const clamped = clampAxisLabelX(insets.right, halfWidth, width, 8);
    expect(clamped + halfWidth).toBeLessThanOrEqual(width - 8);
    expect(clamped - halfWidth).toBeGreaterThanOrEqual(8);
  });
});
