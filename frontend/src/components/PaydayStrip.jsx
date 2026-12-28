import { Box } from "@mui/material";
import { formatMoney } from "../formatMoney.js";
import { formatFriendlyDate } from "../leftoverCaptions.js";
import { bandKind, verdictBands } from "../round4/pulse.js";

function zoneOf(amount, floor) {
  return bandKind(amount, floor);
}

function pushZone(zones, kind) {
  const last = zones[zones.length - 1];
  if (last && last.kind === kind) {
    last.count += 1;
  } else {
    zones.push({ kind, count: 1 });
  }
}

function zoneLabel(kind, floor) {
  return verdictBands(floor).find((band) => band.kind === kind)?.label || "";
}

function zoneTone(kind) {
  if (kind === "under") {
    return { bgcolor: "var(--nmr-warn-wash)", color: "var(--nmr-warn)" };
  }
  return { bgcolor: "color-mix(in srgb, var(--nmr-pos) 18%, transparent)", color: "var(--nmr-pos)" };
}

function ZoneBand({ zone, total }) {
  const share = `${(zone.count / total) * 100}%`;
  return (
    <Box
      data-zone={zone.kind}
      sx={{
        width: share,
        minWidth: 0,
        flex: "none",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        overflow: "hidden",
        ...zoneTone(zone.kind),
      }}
    />
  );
}

function LegendSwatch({ kind, floor }) {
  const above = kind !== "under";
  return (
    <Box component="span" sx={{ display: "inline-flex", alignItems: "center", gap: 0.75 }}>
      <Box
        aria-hidden="true"
        sx={{
          width: 14,
          height: 14,
          borderRadius: "4px",
          boxSizing: "border-box",
          display: "inline-flex",
          alignItems: "center",
          justifyContent: "center",
          ...zoneTone(kind),
          border: above ? "1px solid var(--nmr-pos)" : "1px solid var(--nmr-warn)",
          fontSize: 9,
          lineHeight: 1,
          fontWeight: 700,
        }}
      >
        {above ? "" : "▲"}
      </Box>
      {zoneLabel(kind, floor)}
    </Box>
  );
}

export default function PaydayStrip({ points, today, payday, low, opening, floor }) {
  const windowPoints = (points || []).filter((point) => {
    if (!point?.date) {
      return false;
    }
    if (today && point.date < today) {
      return false;
    }
    if (payday && point.date > payday) {
      return false;
    }
    return true;
  });
  const zones = [];
  for (const point of windowPoints) {
    pushZone(zones, zoneOf(point.projected, floor));
  }
  if (!zones.length) {
    const openingAmount = Number(opening);
    zones.push({ kind: Number.isFinite(openingAmount) ? zoneOf(openingAmount, floor) : "unknown", count: 1 });
  }
  const total = zones.reduce((sum, zone) => sum + zone.count, 0);
  const lowInWindow = Boolean(
    low?.date
    && (!today || low.date >= today)
    && (!payday || low.date <= payday),
  );
  const lowIndex = lowInWindow
    ? windowPoints.findIndex((point) => point.date === low.date)
    : -1;
  const rawLowPct = lowIndex >= 0 && windowPoints.length > 1
    ? (lowIndex / (windowPoints.length - 1)) * 100
    : 50;
  const clampedLabelPct = Math.min(82, Math.max(18, rawLowPct));
  const tickCount = Math.min(8, Math.max(3, windowPoints.length));
  const ticks = Array.from({ length: tickCount }, (_, index) => index);
  const legendKinds = [...new Set(zones.map((zone) => zone.kind))].filter((kind) => zoneLabel(kind, floor));

  return (
    <Box data-testid="payday-strip" sx={{ mt: 2.5 }}>
      {lowInWindow ? (
        <Box sx={{ position: "relative", height: 34, mb: 0.25 }}>
          <Box
            data-testid="payday-strip-low-callout"
            sx={{
              position: "absolute",
              left: `${clampedLabelPct}%`,
              transform: "translateX(-50%)",
              top: 0,
              whiteSpace: "nowrap",
              fontSize: 12,
              fontWeight: 700,
              color: "var(--nmr-ink)",
            }}
          >
            Low {formatMoney(low.projected)} · {formatFriendlyDate(low.date)}
          </Box>
          <Box
            aria-hidden="true"
            data-testid="payday-strip-low-pointer"
            sx={{
              position: "absolute",
              left: `${Math.min(98, Math.max(2, rawLowPct))}%`,
              top: 18,
              bottom: 0,
              width: "2px",
              transform: "translateX(-50%)",
              bgcolor: "var(--nmr-ink)",
            }}
          />
        </Box>
      ) : null}
      <Box
        sx={{
          position: "relative",
          display: "flex",
          height: 28,
          borderRadius: "8px",
          overflow: "hidden",
          border: "1px solid var(--nmr-disabled-border)",
          bgcolor: "var(--nmr-floor-track)",
        }}
      >
        {zones.map((zone, index) => (
          <ZoneBand key={`${zone.kind}-${index}`} zone={zone} total={total} />
        ))}
        {lowInWindow ? (
          <Box
            aria-hidden="true"
            sx={{
              position: "absolute",
              left: `${Math.min(98, Math.max(2, rawLowPct))}%`,
              top: "50%",
              width: 8,
              height: 8,
              borderRadius: "50%",
              transform: "translate(-50%, -50%)",
              bgcolor: "var(--nmr-ink)",
              border: "2px solid var(--nmr-surface)",
            }}
          />
        ) : null}
      </Box>
      <Box aria-hidden="true" sx={{ display: "flex", justifyContent: "space-between", height: 7, px: "1px" }}>
        {ticks.map((tick) => (
          <Box key={`tick-${tick}`} sx={{ width: "1px", height: "100%", bgcolor: "var(--nmr-disabled-border)" }} />
        ))}
      </Box>
      <Box sx={{ display: "flex", justifyContent: "space-between", gap: 1, mt: 0.5, color: "var(--nmr-muted)", fontSize: 13, fontWeight: 500 }}>
        <span>Today</span>
        <span>{payday ? `Payday ${formatFriendlyDate(payday)}` : "Payday"}</span>
      </Box>
      {legendKinds.length ? (
        <Box sx={{ display: "flex", flexWrap: "wrap", gap: 1.5, mt: 1, color: "var(--nmr-ink)", fontSize: 13, fontWeight: 600 }}>
          {legendKinds.map((kind) => (
            <LegendSwatch key={kind} kind={kind} floor={floor} />
          ))}
        </Box>
      ) : null}
    </Box>
  );
}
