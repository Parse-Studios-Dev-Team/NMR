import { Box, Card, CardContent, ToggleButton, ToggleButtonGroup, Typography } from "@mui/material";
import {
  cashFlowHonestyChip,
  cashFlowSolvencyLine,
  cashFlowStoryChips,
  formatFriendlyDate,
  forwardFirstNegative,
  inWindowLowPoint,
  roomPointFromToday,
  roomToSpend,
  SAFETY_FLOOR,
  scheduledClimb,
  unscheduledRemaining,
} from "../leftoverCaptions.js";
import { floorOnDate } from "../floorLine.js";
import { pastDueRows } from "../round4/pulse.js";
import {
  DEFAULT_PROJECTION_DIRECTION,
  DEFAULT_PROJECTION_RANGE,
  PROJECTION_DIRECTIONS,
  PROJECTION_RANGES,
  todayIso,
} from "../projectionRange.js";
import { isMonthUnstarted, monthRelation } from "../selectedMonth.js";
import { formatMoney } from "../formatMoney.js";
import { amountClass, amountColor, heroMoneySx, NMR, rowAmountSx } from "../theme.js";
import CashFlowChart from "./CashFlowChart.jsx";

const CHIP_ACCENT = {
  ink: NMR.ink,
  coral: NMR.coral,
  teal: NMR.teal,
  yellow: NMR.yellow,
};

const chipUnitSx = {
  whiteSpace: "nowrap",
  overflow: "visible",
};

const toggleSx = {
  display: "flex",
  flexWrap: "wrap",
  gap: 0.75,
  maxWidth: "100%",
  "& .MuiToggleButtonGroup-grouped": {
    border: "none",
    margin: 0,
    borderRadius: "999px",
  },
};

const chipButtonSx = {
  color: NMR.muted,
  border: "none",
  borderBottom: "3px solid transparent",
  borderRadius: "999px",
  textTransform: "none",
  bgcolor: NMR.paper,
  px: 1.25,
  py: 0.5,
  flexShrink: 0,
  overflow: "visible",
  whiteSpace: "nowrap",
  minWidth: "auto",
  "&:hover": { bgcolor: NMR.paper },
  "&.Mui-selected": {
    bgcolor: NMR.paper,
    color: NMR.ink,
    fontWeight: 700,
    borderBottom: `3px solid ${NMR.yellow}`,
    "&:hover": { bgcolor: NMR.paper },
  },
};

function chipValueColor(chip) {
  switch (chip.accent) {
    case "coral":
      return "var(--nmr-expense-text)";
    case "teal":
      return "var(--nmr-income-text)";
    case "ink":
    case "yellow":
      return "var(--nmr-ink)";
    default: {
      const unexpected = chip.accent;
      throw new Error(`Unknown story chip accent: ${unexpected}`);
    }
  }
}

function chipMoneyClass(text) {
  return String(text).includes("$") ? "nmr-chip-figure" : "nmr-chip-meta";
}

function StoryChip({ chip }) {
  const accent = CHIP_ACCENT[chip.accent] ?? NMR.ink;
  return (
    <Box
      className="nmr-theme-paper nmr-story-chip"
      data-testid={`story-chip-${chip.id}`}
      sx={{
        position: "relative",
        flex: "1 1 0",
        minWidth: 0,
        backgroundColor: "var(--nmr-card-bg)",
        borderRadius: 1,
        pl: 1.75,
        pr: 1.5,
        py: 1.25,
        overflow: "hidden",
        "&::before": {
          content: '""',
          position: "absolute",
          left: 0,
          top: 0,
          bottom: 0,
          width: 4,
          backgroundColor: accent,
        },
      }}
    >
      <Typography variant="overline" component="p">
        {chip.label}
      </Typography>
      <Typography
        className={chipMoneyClass(chip.value)}
        sx={{
          color: chipValueColor(chip),
          fontWeight: 700,
          fontSize: 16,
          lineHeight: "22px",
        }}
      >
        {chip.value}
      </Typography>
      <Typography variant="caption" component="p" className={chipMoneyClass(chip.detail)}>
        {chip.detail}
      </Typography>
    </Box>
  );
}

function ProjectionRow({ row }) {
  return (
    <Box
      sx={{
        display: "grid",
        gridTemplateColumns: "7.5rem minmax(0, 1fr) auto auto",
        gap: 1,
        alignItems: "baseline",
        "@media (max-width: 599px)": {
          gridTemplateColumns: "auto minmax(0, 1fr)",
        },
      }}
    >
      <Typography component="span">{formatFriendlyDate(row.date)}</Typography>
      <Typography component="span">{row.payee}</Typography>
      <Typography
        component="span"
        className={`${amountClass(row.amount)} nmr-row-amount`}
        sx={{ ...rowAmountSx, color: amountColor(row.amount) }}
      >
        {formatMoney(row.amount)}
      </Typography>
      <Typography component="span">after {formatMoney(row.projected)}</Typography>
    </Box>
  );
}

export default function CashFlowCard({
  projection,
  range = DEFAULT_PROJECTION_RANGE,
  direction = DEFAULT_PROJECTION_DIRECTION,
  onRangeChange,
  onDirectionChange,
  today = todayIso(),
  month,
  budget,
  errorMessage = "",
  floorLine = null,
}) {
  const points = projection?.points || [];
  const upcoming = projection?.upcoming || [];
  const summary = projection?.summary;
  const lookingBack = direction === "backward";
  const historyRows = projection?.history || [];
  const seenActivity = new Set(
    historyRows.map((row) => (row.id != null ? `id:${row.id}` : `${row.date}|${row.payee}|${row.amount}`)),
  );
  const lookback = [...historyRows];
  for (const row of upcoming) {
    if (today && String(row.date) > String(today)) {
      continue;
    }
    const key = row.id != null ? `id:${row.id}` : `${row.date}|${row.payee}|${row.amount}`;
    if (seenActivity.has(key)) {
      continue;
    }
    seenActivity.add(key);
    lookback.push(row);
  }
  const activity = lookingBack ? lookback : upcoming;
  const forecastFrom = !lookingBack && today && points.some((point) => point.date >= today) ? today : null;
  const sharedDip = budget?.payday?.next_dip;
  const lowPoint = sharedDip
    ? { date: sharedDip.date, projected: sharedDip.projected }
    : inWindowLowPoint(points, summary?.low_point, {
        lookingBack,
        notBefore: forecastFrom,
      });
  const firstNegative = lookingBack
    ? summary?.first_negative
    : forwardFirstNegative(
        forecastFrom ? points.filter((point) => point.date >= forecastFrom) : points,
        summary?.first_negative,
        forecastFrom,
      );
  const asOf = today ? new Date(`${today}T12:00:00`) : new Date();
  const futureMonth = month != null && monthRelation(month, asOf) === "future";
  const processing = lookingBack || futureMonth ? [] : projection?.processing || [];
  const overdue = lookingBack || futureMonth ? [] : pastDueRows(projection?.overdue || []);
  const roomPoint = lookingBack ? roomPointFromToday(points, today) : lowPoint;
  const headlineDip = lowPoint;
  const dipFloor = floorOnDate(lowPoint?.date, floorLine) ?? SAFETY_FLOOR;
  const sharedFloor = budget?.payday?.cash_floor;
  const chipFloor = sharedFloor != null && sharedFloor !== "" ? Number(sharedFloor) : dipFloor;
  const roomFloor = floorOnDate(roomPoint?.date, floorLine) ?? SAFETY_FLOOR;
  const roomLabel =
    lookingBack || !lowPoint ? null : `Room to spend · ${formatMoney(roomToSpend(lowPoint.projected, dipFloor))}`;
  const chips = cashFlowStoryChips({
    start: points[0],
    lowPoint: headlineDip,
    roomPoint: lookingBack ? roomPoint : undefined,
    firstNegative,
    lookingBack,
    floor: chipFloor,
    roomFloor,
  });
  const computed = unscheduledRemaining(budget?.envelopes || []);
  const leftover = computed.leftover > 0 ? computed.leftover : Number(summary?.unscheduled_remaining || 0);
  const highlight = computed.highlight || summary?.unscheduled_highlight || null;
  const unstarted = isMonthUnstarted(month, budget, asOf);
  const honesty = cashFlowHonestyChip({
    unstarted,
    climb: scheduledClimb(points),
    leftover,
    highlight,
  });
  const showUnderlay = Boolean(honesty?.kind === "leftover" && leftover > 0 && !lookingBack);

  return (
    <Card className="nmr-theme-chrome">
      <CardContent sx={{ display: "grid", gap: 2 }}>
        <Box
          sx={{
            display: "flex",
            flexDirection: { xs: "column", sm: "row" },
            justifyContent: "space-between",
            alignItems: { xs: "stretch", sm: "flex-start" },
            gap: { xs: 1.5, sm: 2 },
            flexWrap: "wrap",
          }}
        >
          <Box sx={{ display: "grid", gap: 0.5, minWidth: 0 }}>
            <Typography variant="h2" component="h2">
              Projected cash flow
            </Typography>
          </Box>
          <Box
            data-testid="projection-controls"
            sx={{
              display: "flex",
              alignItems: "center",
              gap: 1,
              flexWrap: "wrap",
              flexShrink: 0,
              width: { xs: "100%", sm: "auto" },
              maxWidth: "100%",
            }}
          >
            <ToggleButtonGroup
              exclusive
              size="small"
              value={direction}
              onChange={(_event, next) => {
                if (next && onDirectionChange) {
                  onDirectionChange(next);
                }
              }}
              aria-label="Projection direction"
              data-testid="projection-direction"
              sx={toggleSx}
            >
              {PROJECTION_DIRECTIONS.map((item) => (
                <ToggleButton key={item.id} value={item.id} aria-label={item.label} sx={chipButtonSx}>
                  {item.label}
                </ToggleButton>
              ))}
            </ToggleButtonGroup>
            <Box
              aria-hidden
              sx={{ width: "1px", alignSelf: "stretch", minHeight: 22, backgroundColor: "rgba(0, 9, 43, 0.16)" }}
            />
            <ToggleButtonGroup
              exclusive
              size="small"
              value={range}
              onChange={(_event, next) => {
                if (next && onRangeChange) {
                  onRangeChange(next);
                }
              }}
              aria-label="Projection range"
              data-testid="projection-range"
              sx={toggleSx}
            >
              {PROJECTION_RANGES.map((item) => (
                <ToggleButton key={item.id} value={item.id} aria-label={item.label} sx={chipButtonSx}>
                  {item.label}
                </ToggleButton>
              ))}
            </ToggleButtonGroup>
          </Box>
        </Box>
        <Box data-testid="next-dip-hero">
          <Typography variant="overline">{lookingBack ? "Low point" : "Next dip"}</Typography>
          <Typography
            data-testid="low-point"
            component="p"
            className={lowPoint && !lookingBack ? "nmr-hero-money" : undefined}
            sx={{
              ...(lookingBack ? {} : { ...heroMoneySx, color: "var(--nmr-expense-text)" }),
              display: "flex",
              flexWrap: "wrap",
              alignItems: "baseline",
              columnGap: 0.75,
              overflow: "visible",
              whiteSpace: "normal",
              maxWidth: "100%",
              "@media (max-width: 599px)": {
                flexDirection: "column",
                alignItems: "flex-start",
                rowGap: 0,
              },
            }}
          >
            {headlineDip ? (
              <>
                <Box component="span" data-testid="next-dip-amount" sx={{ ...chipUnitSx, whiteSpace: "nowrap" }}>
                  {formatMoney(headlineDip.projected)}
                </Box>
                <Box
                  component="span"
                  data-testid="next-dip-dot"
                  aria-hidden
                  sx={{ "@media (max-width: 599px)": { display: "none" } }}
                >
                  {" · "}
                </Box>
                <Box component="span" data-testid="next-dip-when" sx={{ ...chipUnitSx, whiteSpace: "nowrap" }}>
                  {formatFriendlyDate(headlineDip.date)}
                </Box>
              </>
            ) : (
              "—"
            )}
          </Typography>
          {budget?.payday && !lookingBack ? (
            <Typography data-testid="ok-until-payday" variant="body2" sx={{ color: "var(--nmr-muted)" }}>
              {budget.payday.ok_until_payday
                ? "Above the cash floor until payday"
                : "Short before payday"}
            </Typography>
          ) : null}
          {roomLabel ? (
            <Typography
              data-testid="room-to-spend"
              component="p"
              sx={{ color: "var(--nmr-ink)", fontSize: 16, lineHeight: "24px", fontWeight: 500 }}
            >
              {roomLabel}
            </Typography>
          ) : null}
          <Typography data-testid="first-negative" variant="body2" sx={{ color: "var(--nmr-muted)" }}>
            {cashFlowSolvencyLine({
              lowPoint,
              firstNegative,
              windowStart: points[0]?.date,
              floor: dipFloor,
            })}
          </Typography>
        </Box>
        <CashFlowChart
          points={points}
          lowPoint={lowPoint}
          leftover={leftover}
          showUnderlay={showUnderlay}
          today={today}
          floorLine={floorLine}
          roomPoint={lookingBack ? roomPoint : null}
        />
        {chips.length > 0 ? (
          <Box
            data-testid="story-chips"
            sx={{
              display: "grid",
              gridTemplateColumns: { xs: "1fr 1fr", md: "repeat(4, 1fr)" },
              gap: 1.25,
            }}
          >
            {chips.map((chip) => (
              <StoryChip key={chip.id} chip={chip} />
            ))}
          </Box>
        ) : null}
        {!lookingBack && processing.length > 0 ? (
          <Box data-testid="processing" sx={{ display: "grid", gap: 1 }}>
            <Typography variant="subtitle2" sx={{ color: "var(--nmr-ink)", display: "flex", alignItems: "center", gap: 1 }}>
              <Box component="span" aria-hidden sx={{ width: 8, height: 8, borderRadius: "50%", bgcolor: NMR.yellow, flexShrink: 0 }} />
              Processing
            </Typography>
            {processing.map((row) => (
              <ProjectionRow
                key={`${row.date}-${row.payee}-${row.amount}-${row.projected}`}
                row={row}
              />
            ))}
          </Box>
        ) : null}
        {!lookingBack && overdue.length > 0 ? (
          <Box data-testid="overdue" sx={{ display: "grid", gap: 1 }}>
            <Typography variant="subtitle2" sx={{ color: "var(--nmr-expense-text)" }}>
              Past due
            </Typography>
            {overdue.map((row) => (
              <ProjectionRow
                key={`${row.date}-${row.payee}-${row.amount}-${row.projected}`}
                row={row}
              />
            ))}
          </Box>
        ) : null}
        <Box data-testid="upcoming" sx={{ display: "grid", gap: 1 }}>
          <Typography variant="subtitle2">{lookingBack ? "Activity" : "Upcoming"}</Typography>
          {errorMessage ? (
            <Typography data-testid="projection-error">{errorMessage}</Typography>
          ) : activity.length === 0 ? (
            <Typography>
              {lookingBack ? "No activity in this window." : "No planned activity in this window."}
            </Typography>
          ) : (
            activity.map((row) => (
              <ProjectionRow
                key={`${row.date}-${row.payee}-${row.amount}-${row.projected}`}
                row={row}
              />
            ))
          )}
        </Box>
      </CardContent>
    </Card>
  );
}
