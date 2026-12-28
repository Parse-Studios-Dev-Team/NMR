import { Box, Card, CardContent, Typography } from "@mui/material";
import { CategoryIcon, EmptyIcon, ICON_SIZE } from "../icons.jsx";
import { leftInEnvelopeColumns, remainingBarPercent } from "../spentByEnvelope.js";
import { heroMoneySx, NMR, rowAmountSx } from "../theme.js";
import { formatMoney } from "../formatMoney.js";
import { KpiAmount } from "../kpiMoney.jsx";

function columnTone(tone) {
  switch (tone) {
    case "discretionary":
      return {
        ink: NMR.ink,
        fill: NMR.teal,
        track: "rgba(10, 168, 168, 0.16)",
        weight: 700,
      };
    case "fixed":
      return {
        ink: NMR.muted,
        fill: NMR.muted,
        track: "rgba(107, 115, 133, 0.16)",
        weight: 400,
      };
    default: {
      const unexpected = tone;
      throw new Error(`Unknown left column tone: ${unexpected}`);
    }
  }
}

function LeftColumn({ testId, title, rows, tone }) {
  const { ink, fill, track, weight } = columnTone(tone);

  return (
    <Box data-testid={testId} sx={{ display: "grid", gap: 1.25, alignContent: "start" }}>
      <Typography variant="overline">{title}</Typography>
      {rows.map((row) => {
        const fullyAssigned = row.remaining === 0;
        return (
          <Box key={row.category} data-testid={`left-bar-${row.category}`} sx={{ display: "grid", gap: 0.5 }}>
            <Box sx={{ display: "flex", justifyContent: "space-between", gap: 1, alignItems: "center" }}>
              <Box sx={{ display: "flex", alignItems: "center", gap: 0.75, minWidth: 0 }}>
                <Box className="nmr-icon" sx={{ color: ink, display: "inline-flex" }}>
                  <CategoryIcon category={row.category} size={ICON_SIZE.chart} />
                </Box>
                <Typography
                  sx={{
                    minWidth: 0,
                    overflow: "hidden",
                    textOverflow: "ellipsis",
                    color: ink,
                    fontWeight: weight,
                  }}
                >
                  {row.category}
                </Typography>
                {fullyAssigned ? (
                  <Typography variant="caption" sx={{ color: "var(--nmr-muted)", whiteSpace: "nowrap" }}>
                    Fully assigned
                  </Typography>
                ) : null}
              </Box>
              <Typography
                className="nmr-row-amount"
                sx={{ ...rowAmountSx, color: ink, fontWeight: weight }}
              >
                {formatMoney(row.remaining)}
              </Typography>
            </Box>
            <Box
              sx={{
                height: 8,
                borderRadius: 99,
                overflow: "hidden",
                bgcolor: track,
              }}
            >
              <Box
                data-testid={`left-fill-${row.category}`}
                sx={{
                  width: `${remainingBarPercent(row.remaining, row.assigned)}%`,
                  height: "100%",
                  bgcolor: fill,
                }}
              />
            </Box>
          </Box>
        );
      })}
    </Box>
  );
}

export default function SpentByEnvelopeChart({ envelopes }) {
  const columns = leftInEnvelopeColumns(envelopes);
  const hasRows = columns.discretionary.length + columns.fixed.length > 0;

  return (
    <Card className="nmr-theme-paper" data-testid="left-in-envelopes">
      <CardContent sx={{ display: "grid", gap: 1.5 }}>
        <Box>
          <Typography variant="overline">Left in envelopes</Typography>
          {hasRows ? (
            <>
              <Typography
                data-testid="left-in-envelopes-total"
                className="nmr-hero-money nmr-kpi-total"
                sx={heroMoneySx}
              >
                <KpiAmount value={columns.total} />{" "}
                <Box
                  component="span"
                  className="nmr-kpi-suffix"
                  sx={{
                    fontFamily: "inherit",
                    fontSize: 22,
                    lineHeight: "48px",
                    fontWeight: 500,
                  }}
                >
                  left
                </Box>
              </Typography>
              <Typography
                data-testid="left-in-envelopes-caption"
                variant="caption"
                component="p"
                sx={{ color: "var(--nmr-muted)" }}
              >
                Tightest first · cleared month
              </Typography>
            </>
          ) : null}
        </Box>
        {!hasRows ? (
          <Box sx={{ display: "grid", justifyItems: "start", gap: 1 }}>
            <Box className="nmr-icon" sx={{ color: "var(--nmr-ink)", display: "inline-flex" }}>
              <EmptyIcon kind="tray" />
            </Box>
            <Typography data-testid="left-in-envelopes-empty" variant="body2" sx={{ color: "var(--nmr-muted)" }}>
              No envelopes this month.
            </Typography>
          </Box>
        ) : (
          <Box
            role="img"
            aria-label="Left in envelopes"
            sx={{
              display: "grid",
              gap: { xs: 2.5, sm: 4 },
              gridTemplateColumns: { xs: "1fr", sm: "1fr 1fr" },
              alignItems: "start",
            }}
          >
            <LeftColumn
              testId="left-column-discretionary"
              title="Discretionary"
              rows={columns.discretionary}
              tone="discretionary"
            />
            <LeftColumn
              testId="left-column-fixed"
              title="Fixed / scheduled"
              rows={columns.fixed}
              tone="fixed"
            />
          </Box>
        )}
      </CardContent>
    </Card>
  );
}
