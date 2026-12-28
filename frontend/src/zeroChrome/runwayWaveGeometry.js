/**
 * Monotone cubic Hermite interpolation (Fritsch–Carlson / D3 curveMonotoneX)
 * and collision-free payday label placement for the Runway Wave Chart.
 *
 * Mathematical invariant: for every consecutive pair (x_i, y_i) and (x_{i+1}, y_{i+1}),
 * every interpolated y(t) for t in [0, 1] satisfies:
 *   min(y_i, y_{i+1}) <= y(t) <= max(y_i, y_{i+1}).
 */

function clamp(value, lo, hi) {
  return Math.max(lo, Math.min(hi, value));
}

export function monotoneCubicSegments(pts) {
  if (!Array.isArray(pts) || pts.length < 2) {
    return [];
  }
  const n = pts.length;
  const h = new Array(n - 1);
  const s = new Array(n - 1);
  for (let i = 0; i < n - 1; i += 1) {
    const dx = pts[i + 1][0] - pts[i][0];
    const dy = pts[i + 1][1] - pts[i][1];
    h[i] = dx;
    s[i] = dx === 0 ? 0 : dy / dx;
  }

  const m = new Array(n).fill(0);
  if (n === 2) {
    m[0] = s[0];
    m[1] = s[0];
  } else {
    // Weighted harmonic mean tangents at interior knots (zero at local extrema / flats)
    for (let i = 1; i < n - 1; i += 1) {
      if (s[i - 1] * s[i] <= 0) {
        m[i] = 0;
      } else {
        const w1 = 2 * h[i] + h[i - 1];
        const w2 = h[i] + 2 * h[i - 1];
        m[i] = (w1 + w2) / (w1 / s[i - 1] + w2 / s[i]);
      }
    }

    // Clamped one-sided three-point finite differences at endpoints (Fritsch–Carlson / PCHIP)
    const d0 = h[0] + h[1] !== 0
      ? ((2 * h[0] + h[1]) * s[0] - h[0] * s[1]) / (h[0] + h[1])
      : s[0];
    if (d0 * s[0] <= 0) {
      m[0] = 0;
    } else if (s[0] * s[1] <= 0 && Math.abs(d0) > 3 * Math.abs(s[0])) {
      m[0] = 3 * s[0];
    } else {
      m[0] = d0;
    }

    const dn = h[n - 2] + h[n - 3] !== 0
      ? ((2 * h[n - 2] + h[n - 3]) * s[n - 2] - h[n - 2] * s[n - 3]) / (h[n - 2] + h[n - 3])
      : s[n - 2];
    if (dn * s[n - 2] <= 0) {
      m[n - 1] = 0;
    } else if (s[n - 2] * s[n - 3] <= 0 && Math.abs(dn) > 3 * Math.abs(s[n - 2])) {
      m[n - 1] = 3 * s[n - 2];
    } else {
      m[n - 1] = dn;
    }
  }

  // Fritsch–Carlson monotonicity enforcement: alpha >= 0, beta >= 0, alpha^2 + beta^2 <= 9
  for (let i = 0; i < n - 1; i += 1) {
    if (s[i] === 0) {
      m[i] = 0;
      m[i + 1] = 0;
      continue;
    }
    let alpha = m[i] / s[i];
    let beta = m[i + 1] / s[i];
    if (alpha < 0) {
      m[i] = 0;
      alpha = 0;
    }
    if (beta < 0) {
      m[i + 1] = 0;
      beta = 0;
    }
    const sq = alpha * alpha + beta * beta;
    if (sq > 9) {
      const tau = 3 / Math.sqrt(sq);
      m[i] = tau * alpha * s[i];
      m[i + 1] = tau * beta * s[i];
    }
  }

  const segments = new Array(n - 1);
  for (let i = 0; i < n - 1; i += 1) {
    const p1 = pts[i];
    const p2 = pts[i + 1];
    const dx = h[i];
    const yMin = Math.min(p1[1], p2[1]);
    const yMax = Math.max(p1[1], p2[1]);
    const cp1 = [p1[0] + dx / 3, clamp(p1[1] + (m[i] * dx) / 3, yMin, yMax)];
    const cp2 = [p2[0] - dx / 3, clamp(p2[1] - (m[i + 1] * dx) / 3, yMin, yMax)];
    segments[i] = { p1, cp1, cp2, p2 };
  }
  return segments;
}

export function evaluateCubicBezierY(seg, t) {
  const u = 1 - t;
  return (
    u * u * u * seg.p1[1]
    + 3 * u * u * t * seg.cp1[1]
    + 3 * u * t * t * seg.cp2[1]
    + t * t * t * seg.p2[1]
  );
}

export function sampleMonotoneCurveY(segments, x) {
  if (!Array.isArray(segments) || segments.length === 0) {
    return null;
  }
  const first = segments[0];
  if (x <= first.p1[0]) {
    return first.p1[1];
  }
  const last = segments[segments.length - 1];
  if (x >= last.p2[0]) {
    return last.p2[1];
  }
  let lo = 0;
  let hi = segments.length - 1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    const seg = segments[mid];
    if (x < seg.p1[0]) {
      hi = mid - 1;
    } else if (x > seg.p2[0]) {
      lo = mid + 1;
    } else {
      const dx = seg.p2[0] - seg.p1[0];
      const t = dx === 0 ? 0 : (x - seg.p1[0]) / dx;
      return evaluateCubicBezierY(seg, t);
    }
  }
  return last.p2[1];
}

export function drawMonotoneCurve(ctx, pts, precomputedSegments = null) {
  if (!pts || !pts.length) {
    return;
  }
  ctx.moveTo(pts[0][0], pts[0][1]);
  if (pts.length === 1) {
    return;
  }
  const segments = precomputedSegments || monotoneCubicSegments(pts);
  for (let i = 0; i < segments.length; i += 1) {
    const { cp1, cp2, p2 } = segments[i];
    ctx.bezierCurveTo(cp1[0], cp1[1], cp2[0], cp2[1], p2[0], p2[1]);
  }
}

function sampleWaveRange(segments, xStart, xEnd, fallbackY) {
  let minY = fallbackY;
  let maxY = fallbackY;
  const steps = 20;
  for (let s = 0; s <= steps; s += 1) {
    const sx = xStart + ((xEnd - xStart) * s) / steps;
    const sy = sampleMonotoneCurveY(segments, sx);
    if (sy != null) {
      if (sy < minY) minY = sy;
      if (sy > maxY) maxY = sy;
    }
  }
  // Include any segment endpoints falling strictly inside [xStart, xEnd]
  for (let i = 0; i < segments.length; i += 1) {
    const seg = segments[i];
    if (seg.p1[0] >= xStart && seg.p1[0] <= xEnd) {
      if (seg.p1[1] < minY) minY = seg.p1[1];
      if (seg.p1[1] > maxY) maxY = seg.p1[1];
    }
    if (seg.p2[0] >= xStart && seg.p2[0] <= xEnd) {
      if (seg.p2[1] < minY) minY = seg.p2[1];
      if (seg.p2[1] > maxY) maxY = seg.p2[1];
    }
  }
  return { minY, maxY };
}

function rectsOverlap(a, b, padX = 0, padY = 0) {
  return (
    a.pillX - padX < b.pillX + b.pillW
    && a.pillX + a.pillW + padX > b.pillX
    && a.pillY - padY < b.pillY + b.pillH
    && a.pillY + a.pillH + padY > b.pillY
  );
}

function pillClearsWaveAndDot(pillX, pillY, pillW, pillH, dotX, dotY, dotRadius, segments, strokeHalf) {
  const dotTop = dotY - dotRadius - 2;
  const dotBot = dotY + dotRadius + 2;
  const dotLeft = dotX - dotRadius - 2;
  const dotRight = dotX + dotRadius + 2;
  if (pillX < dotRight && pillX + pillW > dotLeft && pillY < dotBot && pillY + pillH > dotTop) {
    return false;
  }
  const steps = 16;
  for (let s = 0; s <= steps; s += 1) {
    const sx = pillX + (pillW * s) / steps;
    const wy = sampleMonotoneCurveY(segments, sx);
    if (wy == null) continue;
    if (pillY < wy + strokeHalf + 1 && pillY + pillH > wy - strokeHalf - 1) {
      return false;
    }
  }
  return true;
}

export function computePaydayLabelLayout({
  candidates = [],
  segments = [],
  bounds,
  pillHeight = 20,
  pillPadX = 8,
  minGapFromDot = 10,
  minGapFromCurve = 8,
  strokeHalf = 2,
  minHorizontalGap = 8,
}) {
  if (!candidates.length || !bounds) {
    return [];
  }
  const leftEdge = bounds.left + 6;
  const rightEdge = bounds.right - 6;
  const minPillTop = bounds.minPillTop ?? bounds.top - 26;
  const maxPillBottom = bounds.maxPillBottom ?? bounds.bot - 6;
  const placed = [];

  for (const cand of candidates) {
    const dotRadius = cand.dotRadius ?? 7;
    const pillW = Math.min(Math.ceil((cand.textWidth || 60) + pillPadX * 2), Math.max(40, rightEdge - leftEdge));
    const pillH = pillHeight;
    const centeredX = clamp(cand.x - pillW / 2, leftEdge, Math.max(leftEdge, rightEdge - pillW));

    const tryHorizontalPositions = [
      centeredX,
      clamp(cand.x + dotRadius + 8, leftEdge, Math.max(leftEdge, rightEdge - pillW)),
      clamp(cand.x - pillW - dotRadius - 8, leftEdge, Math.max(leftEdge, rightEdge - pillW)),
    ];

    let chosen = null;

    for (const pillX of tryHorizontalPositions) {
      const { minY, maxY } = sampleWaveRange(segments, pillX - 3, pillX + pillW + 3, cand.y);
      const aboveY = Math.min(cand.y - dotRadius - minGapFromDot, minY - strokeHalf - minGapFromCurve) - pillH;
      const belowY = Math.max(cand.y + dotRadius + minGapFromDot, maxY + strokeHalf + minGapFromCurve);

      const options = [];
      if (aboveY >= minPillTop) {
        options.push({ side: "above", pillY: aboveY });
      }
      if (belowY + pillH <= maxPillBottom) {
        options.push({ side: "below", pillY: belowY });
      }
      // If neither raw option fit bounds, try tight vertical clearance directly above/below the dot
      if (!options.length) {
        const tightAboveY = Math.min(cand.y - dotRadius - 6, minY - strokeHalf - 4) - pillH;
        const tightBelowY = Math.max(cand.y + dotRadius + 6, maxY + strokeHalf + 4);
        if (tightAboveY >= minPillTop) {
          options.push({ side: "above", pillY: tightAboveY });
        }
        if (tightBelowY + pillH <= maxPillBottom) {
          options.push({ side: "below", pillY: tightBelowY });
        }
      }

      for (const opt of options) {
        if (!pillClearsWaveAndDot(pillX, opt.pillY, pillW, pillH, cand.x, cand.y, dotRadius, segments, strokeHalf)) {
          continue;
        }
        const rect = {
          d: cand.d,
          text: cand.text,
          side: opt.side,
          pillX,
          pillY: opt.pillY,
          pillW,
          pillH,
          textX: pillX + pillW / 2,
          textY: opt.pillY + pillH / 2 + 0.5,
          dotX: cand.x,
          dotY: cand.y,
          dotRadius,
          leaderX: clamp(cand.x, pillX + 6, pillX + pillW - 6),
          leaderFromY: opt.side === "above" ? opt.pillY + pillH : opt.pillY,
          leaderToY: opt.side === "above" ? cand.y - dotRadius - 2 : cand.y + dotRadius + 2,
        };
        const hitsPlaced = placed.some((prev) => rectsOverlap(rect, prev, minHorizontalGap, 4));
        if (!hitsPlaced) {
          chosen = rect;
          break;
        }
      }
      if (chosen) {
        break;
      }
    }

    if (chosen) {
      placed.push(chosen);
    }
  }

  return placed;
}

/** Desktop floating rail: left 22 + pad 8 + 46px button + pad 8. */
export const RUNWAY_DESKTOP_RAIL_RIGHT = 84;
export const RUNWAY_RAIL_BREATHING_ROOM = 16;
export const RUNWAY_MOBILE_BREAKPOINT = 760;

export function runwayRailSafeLeft(viewportWidth) {
  if (viewportWidth <= RUNWAY_MOBILE_BREAKPOINT) {
    return 8;
  }
  return RUNWAY_DESKTOP_RAIL_RIGHT + RUNWAY_RAIL_BREATHING_ROOM;
}

export function computeRunwayPlotInsets({ width }) {
  const narrow = width < RUNWAY_MOBILE_BREAKPOINT;
  if (narrow) {
    return {
      narrow: true,
      left: 52,
      right: width - 18,
    };
  }
  const yLabelReserve = 44;
  const left = runwayRailSafeLeft(width) + yLabelReserve;
  const rightInset = 52;
  return {
    narrow: false,
    left,
    right: width - rightInset,
  };
}

export function clampAxisLabelX(x, halfWidth, viewportWidth, pad = 8) {
  const minX = pad + halfWidth;
  const maxX = viewportWidth - pad - halfWidth;
  if (maxX < minX) {
    return viewportWidth / 2;
  }
  return clamp(x, minX, maxX);
}

function tooltipTransform(anchor, below) {
  const y = below ? "0" : "-100%";
  if (anchor === "right") {
    return `translate(0, ${y})`;
  }
  if (anchor === "left") {
    return `translate(-100%, ${y})`;
  }
  return `translate(-50%, ${y})`;
}

export function computeScrubTooltipPlacement({
  cursorX,
  cursorY,
  tooltipWidth,
  tooltipHeight = 88,
  viewportWidth,
  viewportHeight,
  safeLeft,
  safeRight,
  safeTop = 8,
  gap = 12,
}) {
  const width = Math.max(1, tooltipWidth);
  const rightBound = safeRight ?? viewportWidth - 12;
  const leftBound = safeLeft ?? 8;
  const half = width / 2;
  const centeredLeft = cursorX - half;
  const centeredRight = cursorX + half;
  const floorTop = Math.max(8, safeTop);

  let anchor = "center";
  let left = cursorX;

  if (centeredLeft < leftBound) {
    anchor = "right";
    left = cursorX + gap;
    if (left + width > rightBound) {
      left = Math.max(leftBound, rightBound - width);
    }
  } else if (centeredRight > rightBound) {
    anchor = "left";
    left = cursorX - gap;
    if (left - width < leftBound) {
      left = Math.min(rightBound, leftBound + width);
    }
  }

  let below = false;
  let top = Math.min(viewportHeight - 12, cursorY - 18);
  if (top - tooltipHeight < floorTop) {
    below = true;
    top = Math.max(floorTop, cursorY + 18);
    if (top + tooltipHeight > viewportHeight - 12) {
      top = Math.max(floorTop, viewportHeight - 12 - tooltipHeight);
    }
  } else {
    top = Math.max(tooltipHeight + 8, top);
  }
  return { left, top, anchor, transform: tooltipTransform(anchor, below) };
}
