import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { useThemeMode } from "../ThemeModeContext.jsx";
import {
  formatAxisTick,
  formatCashFloor,
  formatExactMoney,
  formatIsoMonthShort,
  formatIsoShort,
  formatIsoWeekday,
  formatWholeMoney,
  niceYAxis,
} from "../runwayMath.js";
import { formatWhatIfLabel, useRunway } from "./RunwayContext.jsx";
import {
  clampAxisLabelX,
  computePaydayLabelLayout,
  computeRunwayPlotInsets,
  computeScrubTooltipPlacement,
  drawMonotoneCurve,
  monotoneCubicSegments,
  runwayRailSafeLeft,
} from "./runwayWaveGeometry.js";

function fitCanvas(canvas) {
  const rect = canvas.getBoundingClientRect();
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const targetW = Math.max(1, Math.round(rect.width * dpr));
  const targetH = Math.max(1, Math.round(rect.height * dpr));
  if (canvas.width !== targetW || canvas.height !== targetH) {
    canvas.width = targetW;
    canvas.height = targetH;
  }
  const ctx = canvas.getContext("2d");
  if (!ctx) {
    return null;
  }
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  return { ctx, w: rect.width, h: rect.height };
}

function traceRoundedRect(ctx, x, y, w, h, radius) {
  const rad = Math.min(radius, w / 2, h / 2);
  ctx.beginPath();
  ctx.moveTo(x + rad, y);
  ctx.arcTo(x + w, y, x + w, y + h, rad);
  ctx.arcTo(x + w, y + h, x, y + h, rad);
  ctx.arcTo(x, y + h, x, y, rad);
  ctx.arcTo(x, y, x + w, y, rad);
  ctx.closePath();
}

function overInteractiveUI(target) {
  return Boolean(
    target
      && typeof target.closest === "function"
      && target.closest(
        "button,input,select,a,label,.zc-rail,.zc-strip,.zc-brand,.zc-bottom,.zc-drawer,.zc-fader,.zc-backdrop,.zc-scrub,.zc-wisum",
      ),
  );
}

export default function RunwayWaveCanvas({ isRunway }) {
  const { mood } = useThemeMode();
  const { runwayModel, openDrawer } = useRunway();
  const canvasRef = useRef(null);
  const geomRef = useRef(null);
  const shownRef = useRef(null);
  const animFromRef = useRef(null);
  const animStartRef = useRef(0);
  const animFrameRef = useRef(0);
  const [scrubDay, setScrubDay] = useState(null);
  const [scrubPos, setScrubPos] = useState({
    left: 0,
    top: 0,
    anchor: "center",
    transform: "translate(-50%, -100%)",
  });
  const scrubRef = useRef(null);

  const renderWave = useCallback(
    (ts = performance.now()) => {
      const canvas = canvasRef.current;
      if (!canvas) {
        return;
      }
      const fitted = fitCanvas(canvas);
      if (!fitted) {
        return;
      }
      const { ctx, w, h } = fitted;
      ctx.clearRect(0, 0, w, h);

      const { series, baselineSeries, floor, hasWhatIf, horizonDays } = runwayModel;
      if (!series || series.length < 2) {
        return;
      }

      const target = series.map((item) => item.bal);
      if (!shownRef.current || shownRef.current.length !== target.length) {
        shownRef.current = target.slice();
        animFromRef.current = null;
      }

      let animT = 1;
      if (animFromRef.current && animFromRef.current.length === target.length) {
        animT = Math.min(1, (ts - animStartRef.current) / 650);
        const eased = 1 - (1 - animT) ** 3;
        shownRef.current = target.map(
          (val, idx) => animFromRef.current[idx] + (val - animFromRef.current[idx]) * eased,
        );
        if (animT >= 1) {
          animFromRef.current = null;
        }
      }

      const shown = shownRef.current;
      const days = shown.length - 1;
      const insets = computeRunwayPlotInsets({ width: w });
      const narrow = insets.narrow;
      const left = insets.left;
      const right = insets.right;
      let top = narrow ? h * 0.62 : h * 0.50;
      let bot = h - (narrow ? 160 : 116);

      if (narrow && isRunway) {
        const slot = document.getElementById("runwayWaveSlot");
        if (slot) {
          const rect = slot.getBoundingClientRect();
          if (rect.height >= 160) {
            top = rect.top + 16;
            bot = rect.bottom - 28;
          }
        }
      } else if (isRunway) {
        let contentBottom = 0;
        const selectors = window.innerWidth > 1100 ? ["#s-runway .zc-tools"] : ["#s-runway .zc-tools", "#whatifPanel"];
        for (const sel of selectors) {
          const el = document.querySelector(sel);
          if (el && getComputedStyle(el).display !== "none") {
            contentBottom = Math.max(contentBottom, el.getBoundingClientRect().bottom);
          }
        }
        if (contentBottom > 0) {
          top = Math.max(top, contentBottom + 44);
        }
        if (bot - top < 140) {
          top = Math.max(contentBottom + 20, bot - 160);
        }
      }

      const baseValues = hasWhatIf ? baselineSeries.map((item) => item.bal) : null;
      const allVals = shown.concat([floor], baseValues || []);
      const axis = niceYAxis(Math.min(...allVals), Math.max(...allVals), narrow);
      const { min: mn, max: mx, ticks } = axis;
      const X = (d) => left + ((right - left) * d) / days;
      const Y = (v) => bot - ((bot - top) * (v - mn)) / (mx - mn);
      const pts = shown.map((v, i) => [X(i), Y(v)]);
      const segments = monotoneCubicSegments(pts);

      const sunset = mood === "sunset";
      const lineColor = sunset ? "#D9622B" : "#066C6C";
      const paperPill = sunset ? "rgba(255, 248, 239, 0.92)" : "rgba(255, 253, 248, 0.92)";

      // X-axis date labels adapted to each horizon (14D..1Y) — Runway only
      if (isRunway) {
        ctx.font = "600 11px Rubik, Inter, sans-serif";
        ctx.textAlign = "center";
        ctx.fillStyle = "#425466";
        const xLabels = [];
        if (days <= 30) {
          const step = days > 14 ? 3 : narrow ? 2 : 1;
          for (let d = 0; d <= days; d += step) {
            xLabels.push([d, d === 0 ? "Today" : formatIsoShort(series[d].date)]);
          }
        } else if (days <= 90) {
          const step = days > 60 || narrow ? 14 : 7;
          for (let d = 0; d <= days; d += step) {
            xLabels.push([d, d === 0 ? "Today" : formatIsoShort(series[d].date)]);
          }
        } else {
          xLabels.push([0, "Today"]);
          for (let d = 1; d <= days; d += 1) {
            const iso = series[d].date;
            if (iso.endsWith("-01")) {
              const monthNum = Number(iso.slice(5, 7));
              if (narrow && days > 182 && monthNum % 2 === 0) {
                continue;
              }
              xLabels.push([d, formatIsoMonthShort(iso)]);
            }
          }
        }
        let lastRight = -1e9;
        const minGap = narrow ? 14 : 8;
        for (const [d, text] of xLabels) {
          const hw = ctx.measureText(text).width / 2;
          const x = clampAxisLabelX(X(d), hw, w, 8);
          if (x - hw < lastRight + minGap) {
            continue;
          }
          lastRight = x + hw;
          ctx.fillText(text, x, bot + 24);
        }
      }

      // Quiet Y-axis dollar ticks ($2k, $4k, ...) — >= 4.5:1 contrast on #FFFDF8, labels Runway only
      ctx.font = `600 ${narrow ? 10.5 : 11}px Rubik, Inter, sans-serif`;
      ctx.textAlign = "right";
      for (const v of ticks) {
        const y = Y(v);
        if (y < top - 50 || y > bot + 10) {
          continue;
        }
        ctx.strokeStyle = "rgba(0, 9, 43, .05)";
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(left, y);
        ctx.lineTo(right, y);
        ctx.stroke();
        if (isRunway) {
          ctx.fillStyle = "#526071";
          ctx.fillText(formatAxisTick(v), left - (narrow ? 7 : 10), y + 4);
        }
      }

      // Bottom hairline
      ctx.strokeStyle = "rgba(0, 9, 43, .08)";
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(left, bot + 10);
      ctx.lineTo(right, bot + 10);
      ctx.stroke();

      // Gradient fill under wave
      const grad = ctx.createLinearGradient(0, top, 0, bot + 10);
      grad.addColorStop(0, sunset ? "rgba(240, 140, 70, .30)" : "rgba(14, 154, 167, .26)");
      grad.addColorStop(1, sunset ? "rgba(240, 140, 70, .02)" : "rgba(14, 154, 167, .01)");
      ctx.beginPath();
      drawMonotoneCurve(ctx, pts, segments);
      ctx.lineTo(right, bot + 10);
      ctx.lineTo(left, bot + 10);
      ctx.closePath();
      ctx.fillStyle = grad;
      ctx.fill();

      // Soft pink wash below $0 + stronger blush where curve dips negative + distinct slate $0 baseline
      const zy = Y(0);
      ctx.save();
      ctx.fillStyle = "rgba(220, 26, 106, .07)";
      ctx.fillRect(left, zy, right - left, Math.max(0, bot + 10 - zy));
      ctx.restore();

      if (shown.some((v) => v < 0) || (baseValues && baseValues.some((v) => v < 0))) {
        ctx.save();
        ctx.beginPath();
        ctx.rect(0, zy, w, h - zy);
        ctx.clip();
        ctx.beginPath();
        drawMonotoneCurve(ctx, pts, segments);
        ctx.lineTo(right, bot + 10);
        ctx.lineTo(left, bot + 10);
        ctx.closePath();
        ctx.fillStyle = "rgba(220, 26, 106, .18)";
        ctx.fill();
        ctx.restore();
      }

      ctx.save();
      ctx.strokeStyle = "rgba(0, 9, 43, .42)";
      ctx.lineWidth = 1.2;
      ctx.beginPath();
      ctx.moveTo(left, zy);
      ctx.lineTo(right, zy);
      ctx.stroke();
      ctx.restore();

      if (isRunway) {
        ctx.font = `650 ${narrow ? 10.5 : 11}px Rubik, Inter, sans-serif`;
        ctx.textAlign = "right";
        ctx.fillStyle = "#00092B";
        ctx.fillText("$0", left - (narrow ? 7 : 10), zy + 4);
      }

      // Below-floor hibiscus shading
      const fy = Y(floor);
      if (shown.some((v) => v < floor)) {
        ctx.save();
        ctx.beginPath();
        ctx.rect(0, fy, w, h - fy);
        ctx.clip();
        ctx.beginPath();
        drawMonotoneCurve(ctx, pts, segments);
        ctx.lineTo(right, bot + 10);
        ctx.lineTo(left, bot + 10);
        ctx.closePath();
        ctx.fillStyle = "rgba(220, 26, 106, .15)";
        ctx.fill();
        ctx.restore();
      }

      // What-If dashed baseline ("Before · dashed") — monotone spline matching primary wave
      if (baseValues) {
        const basePts = baseValues.map((v, i) => [X(i), Y(v)]);
        ctx.save();
        ctx.setLineDash([4, 6]);
        ctx.strokeStyle = "rgba(0, 9, 43, .42)";
        ctx.lineWidth = 1.8;
        ctx.beginPath();
        drawMonotoneCurve(ctx, basePts);
        ctx.stroke();
        ctx.restore();
        if (isRunway && !narrow) {
          ctx.font = "650 11px Rubik, Inter, sans-serif";
          ctx.textAlign = "right";
          ctx.fillStyle = "#425466";
          ctx.fillText("Before · dashed", right - 4, Y(baseValues[days]) - 12);
        }
      }

      // Dashed Cash Floor line + right-aligned label avoiding $0 collision (label Runway only)
      ctx.save();
      ctx.setLineDash([7, 7]);
      ctx.strokeStyle = "#DC1A6A";
      ctx.lineWidth = 1.6;
      ctx.beginPath();
      ctx.moveTo(left, fy);
      ctx.lineTo(right, fy);
      ctx.stroke();
      ctx.restore();

      if (isRunway) {
        ctx.font = "650 11.5px Rubik, Inter, sans-serif";
        ctx.textAlign = "right";
        ctx.fillStyle = "#980C46";
        const floorText = `Cash floor ${formatCashFloor(floor)}`;
        const floorWidth = ctx.measureText(floorText).width;
        let floorLabelY = fy - 8;
        if (Math.abs(floorLabelY - (zy + 4)) < 14 || Math.abs(fy - zy) < 16) {
          floorLabelY = fy <= zy ? zy - 18 : zy + 22;
        }
        ctx.save();
        ctx.fillStyle = paperPill;
        ctx.fillRect(right - floorWidth - 6, floorLabelY - 11, floorWidth + 10, 15);
        ctx.restore();
        ctx.fillText(floorText, right, floorLabelY);
      }

      // Solid simulated/projected wave curve
      ctx.save();
      ctx.shadowColor = sunset ? "rgba(217, 98, 43, .28)" : "rgba(6, 108, 108, .30)";
      ctx.shadowBlur = 14;
      ctx.shadowOffsetY = 6;
      ctx.strokeStyle = lineColor;
      ctx.lineWidth = 3;
      ctx.lineJoin = "round";
      ctx.beginPath();
      drawMonotoneCurve(ctx, pts, segments);
      ctx.stroke();
      ctx.restore();

      // Payday markers (Runway only; omit crowded circles on 6M/1Y mobile)
      const showPaydayDots = isRunway && !(narrow && days > 90);
      const paydayCandidates = [];
      let firstPaydayQueued = false;
      if (showPaydayDots) {
        const dotRadius = days > 90 ? 4 : 7;
        for (let d = 1; d <= days; d += 1) {
          const pt = series[d];
          if (!pt.isPayday) {
            continue;
          }
          ctx.save();
          ctx.setLineDash([2, 5]);
          ctx.strokeStyle = "rgba(6, 108, 108, .45)";
          ctx.lineWidth = 1.2;
          ctx.beginPath();
          ctx.moveTo(X(d), pts[d][1] + dotRadius);
          ctx.lineTo(X(d), bot + 10);
          ctx.stroke();
          ctx.restore();

          ctx.beginPath();
          ctx.arc(X(d), pts[d][1], dotRadius, 0, Math.PI * 2);
          ctx.fillStyle = "#fff";
          ctx.fill();
          ctx.lineWidth = days > 90 ? 2 : 3;
          ctx.strokeStyle = "#066C6C";
          ctx.stroke();

          const shouldLabel = days <= 30 || !firstPaydayQueued;
          if (shouldLabel) {
            firstPaydayQueued = true;
            const paydayAmt = pt.paydayIncome > 0 ? pt.paydayIncome : pt.income;
            const payAmt = paydayAmt > 0 ? ` +${formatExactMoney(paydayAmt)}` : "";
            const labelText = narrow ? "PAYDAY" : `PAYDAY${payAmt}`;
            ctx.font = "700 11px Rubik, Inter, sans-serif";
            paydayCandidates.push({
              d,
              x: X(d),
              y: pts[d][1],
              text: labelText,
              textWidth: ctx.measureText(labelText).width,
              dotRadius,
            });
          }
        }
      }

      const placedPaydayLabels = computePaydayLabelLayout({
        candidates: paydayCandidates,
        segments,
        bounds: {
          left,
          right,
          top,
          bot,
          minPillTop: narrow ? Math.max(12, top - 16) : Math.max(24, top - 28),
          maxPillBottom: bot - 6,
        },
      });

      for (const label of placedPaydayLabels) {
        // Short vertical hairline leader connecting pill cleanly to the payday dot
        ctx.save();
        ctx.strokeStyle = "rgba(6, 108, 108, 0.45)";
        ctx.lineWidth = 1.2;
        ctx.beginPath();
        ctx.moveTo(label.leaderX, label.leaderFromY);
        ctx.lineTo(label.leaderX, label.leaderToY);
        ctx.stroke();

        // Translucent Sunlit Paper pill backing
        traceRoundedRect(ctx, label.pillX, label.pillY, label.pillW, label.pillH, 6);
        ctx.fillStyle = paperPill;
        ctx.fill();
        ctx.strokeStyle = "rgba(6, 108, 108, 0.18)";
        ctx.lineWidth = 1;
        ctx.stroke();

        ctx.font = "700 11px Rubik, Inter, sans-serif";
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.fillStyle = "#075B56";
        ctx.fillText(label.text, label.textX, label.textY);
        ctx.restore();
      }

      // Bill dots (Runway only; major bills only on 6M/1Y)
      const allMarks = [];
      for (const p of series) {
        for (const b of p.bills) {
          allMarks.push({ b, x: X(p.d), y: pts[p.d][1], d: p.d });
        }
      }
      const majorOnly = days > 90;
      const shownMarks = isRunway
        ? majorOnly
          ? allMarks.filter((m) => m.b.amt >= 500)
          : allMarks
        : [];

      for (const m of shownMarks) {
        ctx.beginPath();
        ctx.arc(m.x, m.y, majorOnly ? 4 : 5.5, 0, Math.PI * 2);
        ctx.fillStyle = "#FD2F80";
        ctx.fill();
        ctx.lineWidth = narrow && majorOnly ? 1.5 : 2;
        ctx.strokeStyle = "#fff";
        ctx.stroke();
      }

      // Labels for major bills on desktop (60D..1Y) with translucent Sunlit Paper pill backing
      if (isRunway && !narrow && horizonDays >= 60) {
        let lastLabelRight = -1e9;
        for (const m of shownMarks) {
          if (m.b.amt < 500) {
            continue;
          }
          const txt = `${m.b.name} ${formatWholeMoney(m.b.amt)}`;
          ctx.font = "600 11.5px Rubik, Inter, sans-serif";
          const tw = ctx.measureText(txt).width;
          const cx = Math.max(left + tw / 2 + 6, Math.min(m.x, right - tw / 2 - 8));
          if (cx - tw / 2 < lastLabelRight + 16) {
            continue;
          }
          const fitsBelow = m.y + 24 < Math.min(fy, zy) - 10;
          const ly = fitsBelow ? m.y + 22 : m.y - 16;
          const px = cx - tw / 2 - 5;
          const py = ly - 11;
          const pw = tw + 10;
          const ph = 15;
          const hitsPaydayPill = placedPaydayLabels.some(
            (p) =>
              px < p.pillX + p.pillW + 4
              && px + pw > p.pillX - 4
              && py < p.pillY + p.pillH + 4
              && py + ph > p.pillY - 4,
          );
          if (hitsPaydayPill) {
            continue;
          }
          lastLabelRight = cx + tw / 2;

          ctx.save();
          ctx.fillStyle = paperPill;
          traceRoundedRect(ctx, px, py, pw, ph, 5);
          ctx.fill();
          ctx.restore();

          ctx.textAlign = "center";
          ctx.fillStyle = "#980C46";
          ctx.fillText(txt, cx, ly);
        }
      }

      // Active scrub crosshair & handle
      if (scrubDay !== null && isRunway) {
        const d = Math.max(0, Math.min(days, scrubDay));
        ctx.save();
        ctx.strokeStyle = "rgba(0, 9, 43, .22)";
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(X(d), top - 60);
        ctx.lineTo(X(d), bot + 10);
        ctx.stroke();
        ctx.restore();

        ctx.beginPath();
        ctx.arc(X(d), pts[d][1], 8, 0, Math.PI * 2);
        ctx.fillStyle = lineColor;
        ctx.fill();
        ctx.lineWidth = 3;
        ctx.strokeStyle = "#fff";
        ctx.stroke();
      }

      geomRef.current = {
        X,
        Y,
        pts,
        segments,
        paydayLabels: placedPaydayLabels,
        days,
        left,
        right,
        marks: shownMarks,
        series,
        top,
        bot,
      };

      if (animFromRef.current || animT < 1) {
        animFrameRef.current = window.requestAnimationFrame(renderWave);
      }
    },
    [runwayModel, mood, isRunway, scrubDay],
  );

  // Trigger smooth animation whenever target series changes
  useEffect(() => {
    const nextLen = runwayModel.series.length;
    if (shownRef.current && shownRef.current.length === nextLen) {
      animFromRef.current = shownRef.current.slice();
      animStartRef.current = performance.now();
    } else {
      animFromRef.current = null;
      shownRef.current = null;
    }
    window.cancelAnimationFrame(animFrameRef.current);
    animFrameRef.current = window.requestAnimationFrame(renderWave);
    return () => window.cancelAnimationFrame(animFrameRef.current);
  }, [runwayModel, mood, isRunway, renderWave]);

  useEffect(() => {
    const onResizeOrScroll = () => {
      window.cancelAnimationFrame(animFrameRef.current);
      animFrameRef.current = window.requestAnimationFrame(renderWave);
    };
    window.addEventListener("resize", onResizeOrScroll);
    const mainEl = document.getElementById("main");
    if (mainEl) {
      mainEl.addEventListener("scroll", onResizeOrScroll, { passive: true });
    }
    return () => {
      window.removeEventListener("resize", onResizeOrScroll);
      if (mainEl) {
        mainEl.removeEventListener("scroll", onResizeOrScroll);
      }
    };
  }, [renderWave]);

  useEffect(() => {
    if (!isRunway) {
      setScrubDay(null);
    }
  }, [isRunway, runwayModel.horizonDays]);

  const scrubPoint =
    scrubDay !== null && runwayModel.series[scrubDay] ? runwayModel.series[scrubDay] : null;

  const placeScrub = useCallback((day) => {
    const g = geomRef.current;
    if (!g || !isRunway || day === null || !g.pts[day]) {
      return;
    }
    const tooltipWidth = Math.max(175, scrubRef.current?.offsetWidth || 196);
    const tooltipHeight = Math.max(72, scrubRef.current?.offsetHeight || 88);
    const tools = document.querySelector("#s-runway .zc-tools");
    const toolsBottom = tools ? tools.getBoundingClientRect().bottom : 0;
    const next = computeScrubTooltipPlacement({
      cursorX: g.X(day),
      cursorY: g.pts[day][1],
      tooltipWidth,
      tooltipHeight,
      viewportWidth: window.innerWidth,
      viewportHeight: window.innerHeight,
      safeLeft: runwayRailSafeLeft(window.innerWidth),
      safeRight: window.innerWidth - 12,
      safeTop: toolsBottom > 0 ? toolsBottom + 8 : 8,
    });
    setScrubPos((prev) => (
      prev.left === next.left
      && prev.top === next.top
      && prev.anchor === next.anchor
      && prev.transform === next.transform
        ? prev
        : next
    ));
  }, [isRunway]);

  const scrubAt = useCallback((clientX) => {
    const g = geomRef.current;
    if (!g || !isRunway) {
      return;
    }
    const t = (clientX - g.left) / (g.right - g.left);
    const d = Math.max(0, Math.min(g.days, Math.round(t * g.days)));
    setScrubDay(d);
    placeScrub(d);
  }, [isRunway, placeScrub]);

  useLayoutEffect(() => {
    if (!isRunway || scrubDay === null) {
      return;
    }
    // Remeasure after the day's bills render. The first pass can use a stale
    // height, and a taller readout then grows upward into the duration chooser.
    placeScrub(scrubDay);
  }, [isRunway, scrubDay, scrubPoint, placeScrub]);

  useEffect(() => {
    if (!isRunway) {
      return undefined;
    }
    const onPointerMove = (event) => {
      if (overInteractiveUI(event.target)) {
        return;
      }
      scrubAt(event.clientX);
    };
    const onClick = (event) => {
      const g = geomRef.current;
      const canvas = canvasRef.current;
      if (!g || !canvas || overInteractiveUI(event.target)) {
        return;
      }
      const rect = canvas.getBoundingClientRect();
      const x = event.clientX - rect.left;
      const y = event.clientY - rect.top;
      const hit = g.marks.find((m) => Math.hypot(m.x - x, m.y - y) < 16);
      if (hit) {
        openDrawer({ type: "bill", bill: hit.b });
      }
    };
    window.addEventListener("pointermove", onPointerMove);
    window.addEventListener("click", onClick);
    return () => {
      window.removeEventListener("pointermove", onPointerMove);
      window.removeEventListener("click", onClick);
    };
  }, [isRunway, scrubAt, openDrawer]);

  return (
    <>
      <canvas
        ref={canvasRef}
        id="wave"
        data-testid="runway-wave-canvas"
        aria-label="Payday runway wave. Use left and right arrow keys to scrub days."
        tabIndex={isRunway ? 0 : -1}
        onPointerLeave={() => setScrubDay(null)}
        onKeyDown={(event) => {
          const g = geomRef.current;
          if (!isRunway || !g) {
            return;
          }
          if (event.key === "ArrowRight" || event.key === "ArrowLeft") {
            event.preventDefault();
            const current = scrubDay === null ? 0 : scrubDay;
            const next = Math.max(0, Math.min(g.days, current + (event.key === "ArrowRight" ? 1 : -1)));
            scrubAt(g.X(next));
          } else if (event.key === "Escape") {
            setScrubDay(null);
          }
        }}
      />
      <div
        ref={scrubRef}
        className="zc-scrub"
        id="scrub"
        data-anchor={scrubPos.anchor}
        style={{
          opacity: scrubPoint && isRunway ? 1 : 0,
          left: `${scrubPos.left}px`,
          top: `${scrubPos.top}px`,
          transform: scrubPos.transform,
        }}
        aria-hidden={!scrubPoint || !isRunway}
      >
        {scrubPoint ? (
          <>
            <span className="zc-d">
              {scrubPoint.d === 0 ? "Today · " : `Day ${scrubPoint.d} · `}
              {formatIsoWeekday(scrubPoint.date)}
            </span>
            <b className="zc-num">{formatExactMoney(scrubPoint.bal)}</b>
            <span className="zc-num">
              {scrubPoint.bal >= runwayModel.floor ? (
                `${formatExactMoney(scrubPoint.bal - runwayModel.floor)} above floor`
              ) : (
                <span className="zc-hib">
                  {formatExactMoney(runwayModel.floor - scrubPoint.bal)} below floor
                </span>
              )}
            </span>
            {scrubPoint.income > 0 ? (
              <ul className="inflow zc-num">
                <li>
                  {scrubPoint.isPayday ? "Payday" : "Inflow"} +{formatExactMoney(scrubPoint.income)}
                </li>
              </ul>
            ) : null}
            {scrubPoint.bills.length > 0 ? (
              <ul className="zc-num">
                {scrubPoint.bills.map((b) => (
                  <li key={b.id}>
                    {b.name} {"\u2212"}
                    {formatExactMoney(b.amt)}
                  </li>
                ))}
              </ul>
            ) : null}
            {scrubPoint.wi.length > 0 ? (
              <ul>
                {scrubPoint.wi.map((s) => (
                  <li key={s.id}>What-If · {formatWhatIfLabel(s, runwayModel.bills)}</li>
                ))}
              </ul>
            ) : null}
          </>
        ) : null}
      </div>
    </>
  );
}
