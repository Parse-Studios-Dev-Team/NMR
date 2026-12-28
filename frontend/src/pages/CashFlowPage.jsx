import { useEffect, useMemo, useRef, useState } from "react";
import useSWR from "swr";
import { useThemeMode } from "../ThemeModeContext.jsx";
import { addUtcDays, todayIso } from "../projectionRange.js";
import {
  buildRunwaySeries,
  formatIsoShort,
  formatIsoWeekday,
  formatWholeMoney,
} from "../runwayMath.js";
import { swrAuthFetcher } from "../utils/apiClient.js";
import { EnsureRunwayProvider, useRunway } from "../zeroChrome/RunwayContext.jsx";
import { drawMonotoneCurve } from "../zeroChrome/runwayWaveGeometry.js";

const CF_RANGES = [
  { days: 14, label: "14d" },
  { days: 30, label: "30d" },
  { days: 60, label: "60d" },
  { days: 90, label: "90d" },
];

function drawRoundedRect(ctx, x, y, w, h, r) {
  const rad = Math.min(r, w / 2, h / 2);
  ctx.beginPath();
  ctx.moveTo(x + rad, y);
  ctx.arcTo(x + w, y, x + w, y + h, rad);
  ctx.arcTo(x + w, y + h, x, y + h, rad);
  ctx.arcTo(x, y + h, x, y, rad);
  ctx.arcTo(x, y, x + w, y, rad);
  ctx.closePath();
}

function CashFlowScreenInner() {
  const { mood } = useThemeMode();
  const { account, balance, cashFloor, runwayData, whatIfScenarios, previewPaidIds } = useRunway();
  const [cfDays, setCfDays] = useState(14);
  const [processingOpen, setProcessingOpen] = useState(false);
  const canvasRef = useRef(null);

  const requestedToday = todayIso();
  const toIso = addUtcDays(requestedToday, cfDays);
  const { data: projection } = useSWR(
    account?.id
      ? `/api/projection?account_id=${account.id}&from=${requestedToday}&to=${toIso}&today=${requestedToday}`
      : null,
    swrAuthFetcher,
  );

  const model = useMemo(
    () =>
      buildRunwaySeries({
        points: projection?.points || [],
        upcoming: projection?.upcoming || [],
        projectedOccurrences: projection?.projected_occurrences || [],
        today: projection?.today || requestedToday,
        horizonDays: cfDays,
        available: balance?.available != null ? Number(balance.available) : null,
        paydayDates: [
          ...(runwayData?.payday?.next_payday ? [runwayData.payday.next_payday] : []),
          ...(runwayData?.payday_dates || []),
        ],
        floor: cashFloor,
        whatIfScenarios,
        previewPaidIds,
      }),
    [
      projection,
      requestedToday,
      cfDays,
      balance?.available,
      runwayData?.payday?.next_payday,
      runwayData?.payday_dates,
      cashFloor,
      whatIfScenarios,
      previewPaidIds,
    ],
  );

  const summary = useMemo(() => {
    let incoming = 0;
    let outflows = 0;
    let pinch = model.series[0] || null;
    for (let d = 1; d < model.series.length; d += 1) {
      const pt = model.series[d];
      incoming += pt.income;
      outflows += pt.spend;
      if (!pinch || pt.bal < pinch.bal) {
        pinch = pt;
      }
    }
    return {
      incoming,
      outflows,
      net: incoming - outflows,
      pinch,
    };
  }, [model.series]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return undefined;
    const draw = () => {
      const rect = canvas.getBoundingClientRect();
      if (!rect.width || !rect.height) return;
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = Math.round(rect.width * dpr);
      canvas.height = Math.round(rect.height * dpr);
      const ctx = canvas.getContext("2d");
      if (!ctx) return;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      const w = rect.width;
      const h = rect.height;
      ctx.clearRect(0, 0, w, h);

      const p = model.series;
      const days = p.length - 1;
      if (days < 1) return;

      const narrow = w < 600;
      const L = 8;
      const R = w - 8;
      const mid = h * 0.4;
      const X = (d) => L + ((R - L) * (d - 0.5)) / days;
      const bw = Math.max(3, ((R - L) / days) * 0.34);
      const maxFlow =
        Math.max(
          500,
          ...p.map((q) => Math.max(q.income, q.spend)),
        ) * 1.15;
      const H = mid - 40;

      // Center zero axis
      ctx.strokeStyle = "rgba(0, 9, 43, .10)";
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(L, mid);
      ctx.lineTo(R, mid);
      ctx.stroke();

      for (let d = 1; d <= days; d += 1) {
        const q = p[d];
        if (q.income > 0) {
          const bh = Math.max(4, (q.income / maxFlow) * H);
          const g = ctx.createLinearGradient(0, mid - bh, 0, mid);
          g.addColorStop(0, "#0E9AA7");
          g.addColorStop(1, "#066C6C");
          ctx.fillStyle = g;
          drawRoundedRect(ctx, X(d) - bw - 1, mid - bh, bw * 2 + 2, bh, 5);
          ctx.fill();
          ctx.font = "700 11px Rubik, Inter, sans-serif";
          ctx.fillStyle = "#075B56";
          ctx.textAlign = "center";
          ctx.fillText(`+${formatWholeMoney(q.income)}`, X(d), mid - bh - 8);
        }
        if (q.spend > 0) {
          const oh = Math.max(4, (q.spend / maxFlow) * H);
          const big = q.bills.some((b) => b.amt >= 500) || q.spend >= 500;
          ctx.fillStyle = big ? "rgba(220, 26, 106, .78)" : "rgba(224, 109, 6, .58)";
          drawRoundedRect(ctx, X(d) - bw, mid + 1, bw * 2, oh, 4);
          ctx.fill();
          if (big && (!narrow || d % 2 === 1)) {
            ctx.font = "600 11px Rubik, Inter, sans-serif";
            ctx.fillStyle = "#980C46";
            ctx.textAlign = "center";
            ctx.fillText(formatWholeMoney(q.spend), X(d), mid + oh + 14);
          }
        }
        const step = days >= 90 ? 15 : days >= 60 ? 10 : days >= 30 ? 5 : narrow ? 2 : 1;
        if ((d - 1) % step === 0) {
          ctx.font = "600 11px Rubik, Inter, sans-serif";
          ctx.fillStyle = "#425466";
          ctx.textAlign = "center";
          ctx.fillText(formatIsoShort(q.date), X(d), h - 6);
        }
      }

      // Projected balance ribbon underneath
      const top = h * 0.74;
      const bot = h - 28;
      const vals = p.map((q) => q.bal).concat([cashFloor, 0]);
      let mn = Math.min(...vals);
      let mx = Math.max(...vals);
      mn -= 250;
      mx += 250;
      const Y = (v) => bot - ((bot - top) * (v - mn)) / (mx - mn);
      const pts = p.map((q) => [X(q.d), Y(q.bal)]);
      pts[0][0] = L;
      pts[pts.length - 1][0] = R;

      const sunset = mood === "sunset";
      const g = ctx.createLinearGradient(0, top, 0, bot);
      g.addColorStop(0, sunset ? "rgba(240, 140, 70, .28)" : "rgba(14, 154, 167, .22)");
      g.addColorStop(1, "rgba(14, 154, 167, 0)");
      ctx.beginPath();
      drawMonotoneCurve(ctx, pts);
      ctx.lineTo(R, bot);
      ctx.lineTo(L, bot);
      ctx.closePath();
      ctx.fillStyle = g;
      ctx.fill();

      ctx.strokeStyle = sunset ? "#D9622B" : "#066C6C";
      ctx.lineWidth = 2.5;
      ctx.beginPath();
      drawMonotoneCurve(ctx, pts);
      ctx.stroke();

      // Cash floor dashed line
      ctx.save();
      ctx.setLineDash([7, 7]);
      ctx.strokeStyle = "#DC1A6A";
      ctx.lineWidth = 1.4;
      ctx.beginPath();
      ctx.moveTo(L, Y(cashFloor));
      ctx.lineTo(R, Y(cashFloor));
      ctx.stroke();
      ctx.restore();

      ctx.font = "650 11.5px Rubik, Inter, sans-serif";
      ctx.textAlign = "left";
      ctx.fillStyle = "#980C46";
      ctx.fillText(`Cash floor ${formatWholeMoney(cashFloor)}`, L + 4, Y(cashFloor) - 6);

      if (summary.pinch) {
        const px = Math.max(L + 8, Math.min(R - 8, X(summary.pinch.d || 1)));
        const py = Y(summary.pinch.bal);
        ctx.beginPath();
        ctx.arc(px, py, 6, 0, Math.PI * 2);
        ctx.fillStyle = summary.pinch.bal < cashFloor ? "#DC1A6A" : "#E06D06";
        ctx.fill();
        ctx.strokeStyle = "#fff";
        ctx.lineWidth = 2.5;
        ctx.stroke();
        ctx.font = "700 11.5px Rubik, Inter, sans-serif";
        ctx.textAlign = "center";
        ctx.fillStyle = summary.pinch.bal < cashFloor ? "#980C46" : "#8E3B00";
        ctx.fillText(
          `Pinch · ${formatWholeMoney(summary.pinch.bal)}`,
          Math.max(56, Math.min(w - 56, px)),
          Math.min(bot - 2, py + 20),
        );
      }

      ctx.font = "700 10.5px Rubik, Inter, sans-serif";
      ctx.textAlign = "left";
      ctx.fillStyle = "#425466";
      ctx.fillText("PROJECTED BALANCE", L + 4, top - 14);
    };

    draw();
    window.addEventListener("resize", draw);
    return () => window.removeEventListener("resize", draw);
  }, [model.series, cashFloor, mood, summary.pinch]);

  const processingRows = projection?.processing || [];
  const processingTotal = processingRows.reduce((s, r) => s + Number(r.amount || 0), 0);

  return (
    <section className="zc-screen" id="s-cashflow" data-testid="cash-flow-page">
      <p className="zc-eyebrow">Cash Flow Horizon</p>
      <h2 className="zc-title">Paychecks in, bills out</h2>
      <p className="zc-lead">
        Incoming paychecks rise above the line, scheduled outflows fall below it. The ribbon underneath is your projected balance.
      </p>

      <div className="zc-tools">
        <div className="zc-seg" role="group" aria-label="Cash flow range">
          {CF_RANGES.map((r) => (
            <button
              key={r.days}
              type="button"
              aria-pressed={cfDays === r.days}
              onClick={() => setCfDays(r.days)}
            >
              {r.label}
            </button>
          ))}
        </div>
      </div>

      <div className="zc-hud">
        <div className="zc-m">
          <div className="zc-k">Incoming</div>
          <div className="zc-v zc-num zc-teal" data-testid="cash-in">
            {formatWholeMoney(summary.incoming)}
          </div>
        </div>
        <div className="zc-m">
          <div className="zc-k">Outflows</div>
          <div className="zc-v zc-num zc-hib" data-testid="cash-out">
            {formatWholeMoney(summary.outflows)}
          </div>
        </div>
        <div className="zc-m">
          <div className="zc-k">Net cushion</div>
          <div className="zc-v zc-num" data-testid="cash-left">
            {formatWholeMoney(summary.net)}
          </div>
        </div>
        <div className="zc-m">
          <div className="zc-k">Tightest pinch</div>
          <div
            className={`zc-v zc-num${summary.pinch && summary.pinch.bal < cashFloor ? " zc-hib" : ""}`}
            data-testid="cf-pinch"
          >
            {summary.pinch ? formatWholeMoney(summary.pinch.bal) : "—"}
          </div>
          <div className="zc-s">
            {summary.pinch
              ? `${formatIsoWeekday(summary.pinch.date)} · ${
                  summary.pinch.bal < cashFloor
                    ? "below floor"
                    : `${formatWholeMoney(summary.pinch.bal - cashFloor)} above floor`
                }`
              : "—"}
          </div>
        </div>
      </div>

      <div className="zc-cfwrap">
        <canvas ref={canvasRef} id="cfCanvas" aria-label="Cash flow chart" />
      </div>

      {processingRows.length > 0 ? (
        <div className="zc-glass-panel" data-testid="processing">
          <button
            type="button"
            aria-expanded={processingOpen}
            style={{
              display: "flex",
              justifyContent: "space-between",
              width: "100%",
              fontWeight: 650,
              fontSize: 15,
            }}
            onClick={() => setProcessingOpen((o) => !o)}
          >
            <span>
              Processing · {processingRows.length} pending · {formatWholeMoney(processingTotal, 2)}
            </span>
            <span className="zc-note" style={{ margin: 0 }}>
              {processingOpen ? "Hide" : "Show"}
            </span>
          </button>
          {processingOpen ? (
            <div style={{ marginTop: 12 }}>
              {processingRows.map((row, idx) => (
                <div key={row.id || idx} className="zc-txmini">
                  <div>
                    {row.payee}
                    <span>{formatIsoShort(row.date)}</span>
                  </div>
                  <b className="zc-num">{formatWholeMoney(Number(row.amount), 2)}</b>
                </div>
              ))}
            </div>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}

export default function CashFlowPage() {
  return (
    <EnsureRunwayProvider>
      <CashFlowScreenInner />
    </EnsureRunwayProvider>
  );
}
