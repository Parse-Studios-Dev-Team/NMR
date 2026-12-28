import { Box, Typography } from "@mui/material";
import { CheckCircle, Clock, MinusCircle, Warning } from "@phosphor-icons/react";
import MonthStepper from "../components/MonthStepper.jsx";
import { formatMoney, formatSignedMoney } from "../formatMoney.js";
import { formatFriendlyDate } from "../leftoverCaptions.js";
import { NmrIcon } from "../icons.jsx";
import { currentMonthKey } from "../selectedMonth.js";

export const roundCardSx = {
  bgcolor: "var(--nmr-surface)",
  border: "1px solid var(--nmr-disabled-border)",
  borderRadius: "16px",
  p: 2,
};

export function screenDateLabel(today) {
  const [year, month, day] = String(today).split("-").map(Number);
  if (!year) {
    return "";
  }
  return new Date(year, month - 1, day).toLocaleDateString("en-US", {
    weekday: "long",
    month: "short",
    day: "numeric",
  });
}

export function monthName(monthKey) {
  const [year, month] = String(monthKey).split("-").map(Number);
  if (!year || !month) {
    return "";
  }
  return new Date(Date.UTC(year, month - 1, 1)).toLocaleDateString("en-US", {
    month: "long",
    timeZone: "UTC",
  });
}

export function MonthControls({ month, onChange, minMonth }) {
  return (
    <Box sx={{ display: "flex", alignItems: "center", gap: 1, flexWrap: "wrap" }}>
      <MonthStepper
        month={month}
        onChange={onChange}
        minMonth={minMonth}
        testId="books-month-stepper"
        labelTestId="books-month"
      />
      <Box
        component="button"
        type="button"
        onClick={() => onChange(currentMonthKey())}
        sx={{
          border: "1px solid var(--nmr-disabled-border)",
          borderRadius: "999px",
          background: "var(--nmr-surface)",
          color: "var(--nmr-ink)",
          fontWeight: 700,
          px: 1.5,
          py: 0.5,
          cursor: "pointer",
        }}
      >
        Today
      </Box>
    </Box>
  );
}

export function ScreenHeader({ today, title, subtitle }) {
  return (
    <Box sx={{ display: "grid", gap: 0.5 }}>
      {today ? (
        <Typography sx={{ color: "var(--nmr-muted)", fontSize: 13, lineHeight: "18px" }}>
          {screenDateLabel(today)}
        </Typography>
      ) : null}
      <Typography component="h1" className="nmr-page-title" sx={{ fontSize: { xs: 28, md: 34 }, lineHeight: 1.15, fontWeight: 700, color: "var(--nmr-ink)" }}>
        {title}
      </Typography>
      {subtitle ? (
        <Typography sx={{ color: "var(--nmr-muted)", fontSize: 14, lineHeight: "20px" }}>{subtitle}</Typography>
      ) : null}
    </Box>
  );
}

export function PayeeMark({ name }) {
  const letter = String(name || "?").trim().charAt(0).toUpperCase() || "?";
  return (
    <Box
      aria-hidden
      sx={{
        width: 36,
        height: 36,
        borderRadius: "10px",
        bgcolor: "var(--nmr-ink)",
        color: "var(--nmr-on-ink)",
        display: "grid",
        placeItems: "center",
        fontWeight: 700,
        flexShrink: 0,
      }}
    >
      {letter}
    </Box>
  );
}

const TAGS = {
  planned: { label: "Planned", icon: Clock, filled: false },
  skipped: { label: "Skipped", icon: MinusCircle, filled: false },
  overdrawn: { label: "Overdrawn risk", icon: Warning, filled: true },
  pastDue: { label: "Past due", icon: Warning, filled: true },
  autopay: { label: "Autopay", icon: CheckCircle, filled: false },
  paid: { label: "Paid", icon: CheckCircle, filled: false },
};

export function StatusTag({ kind }) {
  const tag = TAGS[kind];
  if (!tag) {
    return null;
  }
  return (
    <Box
      component="span"
      data-variant={kind}
      sx={{
        display: "inline-flex",
        alignItems: "center",
        gap: 0.5,
        px: 1,
        py: 0.25,
        borderRadius: "999px",
        bgcolor: tag.filled ? "var(--nmr-flow-negative)" : "transparent",
        color: tag.filled ? "#fff" : "var(--nmr-ink)",
        border: tag.filled ? "1px solid transparent" : "1px solid var(--nmr-disabled-border)",
        fontSize: 12,
        fontWeight: 600,
        lineHeight: "16px",
        whiteSpace: "nowrap",
      }}
    >
      <NmrIcon icon={tag.icon} size={14} />
      {tag.label}
    </Box>
  );
}

export function billTagKind(row) {
  if (row.skipped) {
    return "skipped";
  }
  if (row.pastDue) {
    return "pastDue";
  }
  if (row.overdrawn) {
    return "overdrawn";
  }
  if (row.autopay) {
    return "autopay";
  }
  if (row.paid || row.status === "cleared" || row.posted_on) {
    return "paid";
  }
  return null;
}

export function MoneyText({ value, signed = false, neutral = false }) {
  const amount = Number(value);
  const color = neutral || !Number.isFinite(amount) || amount === 0
    ? "var(--nmr-ink)"
    : amount > 0
      ? "var(--nmr-income-text)"
      : "var(--nmr-expense-text)";
  return (
    <Box component="span" sx={{ color, fontWeight: 700, fontVariantNumeric: "tabular-nums" }}>
      {signed ? formatSignedMoney(value) : formatMoney(value)}
    </Box>
  );
}

export function BillLine({ row, balance }) {
  return (
    <Box
      sx={{
        display: "grid",
        gridTemplateColumns: { xs: "auto 1fr auto", md: "96px auto 1fr auto auto" },
        gap: 1.5,
        alignItems: "center",
        py: 1.25,
        borderTop: "1px solid var(--nmr-border)",
      }}
    >
      <Typography sx={{ color: "var(--nmr-muted)", fontSize: 13, display: { xs: "none", md: "block" } }}>
        {formatFriendlyDate(row.date)}
      </Typography>
      <PayeeMark name={row.payee} />
      <Box sx={{ minWidth: 0 }}>
        <Typography sx={{ fontWeight: 700, color: "var(--nmr-ink)" }}>{row.payee}</Typography>
        <Typography sx={{ color: "var(--nmr-muted)", fontSize: 13 }}>
          <Box component="span" sx={{ display: { md: "none" } }}>
            {formatFriendlyDate(row.date)}
            {row.category ? " · " : ""}
          </Box>
          {row.category || ""}
        </Typography>
        {Number(row.amount) < 0 ? (
          <Box sx={{ display: { md: "none" }, mt: 0.5 }}>
            <StatusTag kind={billTagKind(row)} />
          </Box>
        ) : null}
      </Box>
      <Box sx={{ display: "flex", alignItems: "center", justifyContent: "flex-end", gap: 1.5 }}>
        {Number(row.amount) < 0 ? (
          <Box sx={{ display: { xs: "none", md: "inline-flex" } }}>
            <StatusTag kind={billTagKind(row)} />
          </Box>
        ) : null}
        <MoneyText value={row.skipped ? 0 : row.amount} signed={Number(row.amount) > 0} neutral />
      </Box>
      {balance != null ? (
        <Box sx={{ display: { xs: "none", md: "block" }, textAlign: "right" }}>
          <MoneyText value={balance} />
        </Box>
      ) : null}
    </Box>
  );
}

function niceStep(span) {
  if (!Number.isFinite(span) || span <= 0) {
    return 1;
  }
  const rough = span / 6;
  const power = 10 ** Math.floor(Math.log10(rough));
  const scaled = rough / power;
  const base = scaled <= 1 ? 1 : scaled <= 2 ? 2 : scaled <= 2.5 ? 2.5 : scaled <= 5 ? 5 : 10;
  return base * power;
}

function axisScale(values, floorAmount) {
  const finite = values.filter((value) => Number.isFinite(value));
  let lo = Math.min(...finite, 0);
  let hi = Math.max(...finite, 0);
  if (Number.isFinite(floorAmount)) {
    lo = Math.min(lo, floorAmount);
    hi = Math.max(hi, floorAmount);
  }
  if (!Number.isFinite(lo) || !Number.isFinite(hi)) {
    return { min: 0, max: 1, ticks: [0, 1] };
  }
  if (lo === hi) {
    lo -= 1;
    hi += 1;
  }
  const step = niceStep(hi - lo);
  let min = Math.floor(lo / step) * step;
  let max = Math.ceil(hi / step) * step;
  if (min === lo) {
    min -= step;
  }
  if (max === hi) {
    max += step;
  }
  const ticks = [];
  for (let value = min; ticks.length < 8 && value <= max + step * 0.01; value += step) {
    ticks.push(Number(value.toFixed(2)));
  }
  return { min, max, ticks };
}

function dipIndexes(values, floorAmount, todayIndex) {
  if (!Number.isFinite(floorAmount)) {
    return [];
  }
  const dips = [];
  let index = 0;
  while (index < values.length) {
    if (!(values[index] < floorAmount)) {
      index += 1;
      continue;
    }
    let end = index;
    while (end + 1 < values.length && values[end + 1] < floorAmount) {
      end += 1;
    }
    let best = index;
    for (let cursor = index + 1; cursor <= end; cursor += 1) {
      if (values[cursor] < values[best]) {
        best = cursor;
      }
    }
    if (best !== todayIndex) {
      dips.push(best);
    }
    index = end + 1;
  }
  return dips;
}

function axisLabel(value) {
  const abs = Math.abs(value);
  if (abs < 0.001) {
    return "$0";
  }
  return `${value < 0 ? "-" : ""}$${Math.round(abs).toLocaleString("en-US")}`;
}

function axisDate(iso) {
  return formatFriendlyDate(iso).replace(/^[A-Za-z]{3}\s/, "");
}

const CHART_WIDTH = 720;
const CHART_PAD_LEFT = 58;
const CHART_PAD_RIGHT = 16;

function chartX(index, count) {
  return CHART_PAD_LEFT + (index / (count - 1)) * (CHART_WIDTH - CHART_PAD_LEFT - CHART_PAD_RIGHT);
}

export function runwayDateLabels(points, { today, lowDate, paydayDates = [], compact = false } = {}) {
  if (points.length < 2) {
    return [];
  }
  const exactTodayIndex = today ? points.findIndex((point) => point.date === today) : -1;
  const weekAnchor = exactTodayIndex >= 0 ? exactTodayIndex : 0;
  const paydaySet = new Set(paydayDates);
  const long = points.length > 96;
  const minGap = compact ? 84 : long ? 56 : 52;
  const wanted = [];
  points.forEach((point, index) => {
    const month = Number(point.date.slice(5, 7));
    const day = Number(point.date.slice(8, 10));
    const isEdge = index === 0 || index === points.length - 1;
    const isLow = point.date === lowDate;
    const isToday = index === exactTodayIndex;
    const isPayday = paydaySet.has(point.date);
    const quarterStart = day === 1 && (month === 1 || month === 4 || month === 7 || month === 10);
    const isWeek = !long && index >= weekAnchor && (index - weekAnchor) % 7 === 0;
    const include = long
      ? isEdge || isLow || (isToday && !compact) || (day === 1 && (compact ? quarterStart : true))
      : isEdge || isLow || isPayday || isWeek || (isToday && !compact);
    if (!include) {
      return;
    }
    wanted.push({ point, index, priority: isLow || isEdge ? 2 : 1 });
  });
  wanted.sort((left, right) => right.priority - left.priority || left.index - right.index);
  const kept = [];
  wanted.forEach((item) => {
    const x = chartX(item.index, points.length);
    const crowded = kept.some((other) => Math.abs(chartX(other.index, points.length) - x) < minGap);
    if (!crowded) {
      kept.push(item);
    }
  });
  kept.sort((left, right) => left.index - right.index);
  return kept;
}

export function RunwayChart({ points = [], floor, today, paydayDates = [], lowDate, compact = false }) {
  if (points.length < 2) {
    return (
      <Typography data-testid="runway-chart" sx={{ color: "var(--nmr-muted)" }}>
        No projection yet.
      </Typography>
    );
  }
  const values = points.map((point) => Number(point.projected));
  const floorAmount = Number(floor);
  const scale = axisScale(values, floorAmount);
  const width = compact ? CHART_WIDTH : 1040;
  const height = compact ? 270 : 280;
  const padLeft = compact ? CHART_PAD_LEFT : 66;
  const padRight = compact ? CHART_PAD_RIGHT : 20;
  const padTop = compact ? 24 : 20;
  const padBottom = compact ? 34 : 30;
  const tickFontSize = compact ? 15 : 12;
  const labelFontSize = compact ? 16 : 12;
  const xAt = (index) => padLeft + (index / (points.length - 1)) * (width - padLeft - padRight);
  const yAt = (value) => padTop + (1 - (value - scale.min) / (scale.max - scale.min || 1)) * (height - padTop - padBottom);
  const exactTodayIndex = today ? points.findIndex((point) => point.date === today) : -1;
  const splitIndex = today ? points.findIndex((point) => point.date >= today) : -1;
  const line = (list, offset) =>
    list
      .map((point, index) => `${index === 0 ? "M" : "L"} ${xAt(index + offset).toFixed(1)} ${yAt(Number(point.projected)).toFixed(1)}`)
      .join(" ");
  let solid = [];
  let dashed = [];
  let dashedOffset = 0;
  if (splitIndex === -1) {
    solid = points;
  } else if (exactTodayIndex >= 0) {
    solid = points.slice(0, exactTodayIndex + 1);
    dashed = points.slice(exactTodayIndex);
    dashedOffset = exactTodayIndex;
  } else if (splitIndex === 0) {
    dashed = points;
    dashedOffset = 0;
  } else {
    solid = points.slice(0, splitIndex);
    dashed = points.slice(splitIndex - 1);
    dashedOffset = splitIndex - 1;
  }
  const paydaySet = new Set(paydayDates);
  const dips = dipIndexes(values, floorAmount, exactTodayIndex);
  const lowIndex = points.findIndex((point) => point.date === lowDate);
  if (lowIndex >= 0 && !dips.includes(lowIndex)) {
    dips.push(lowIndex);
  }
  const dateLabels = runwayDateLabels(points, { today, lowDate, paydayDates, compact });
  const longSeries = points.length > 96;
  const firstPayday = paydayDates[0];
  const plotBottom = height - padBottom;
  const floorY = Number.isFinite(floorAmount) ? yAt(floorAmount) : null;

  return (
    <Box data-testid="runway-chart" sx={{ width: "100%" }}>
      <Box component="svg" viewBox={`0 0 ${width} ${height}`} role="img" aria-label="Runway" sx={{ width: "100%", height: "auto", display: "block" }}>
        {scale.ticks.map((tick, index) => (
          <g key={`${tick}-${index}`}>
            <line x1={padLeft} x2={width - padRight} y1={yAt(tick)} y2={yAt(tick)} stroke="var(--nmr-border)" />
            <text x={padLeft - 8} y={yAt(tick) + 4} textAnchor="end" fill="var(--nmr-muted)" fontSize={tickFontSize}>
              {axisLabel(tick)}
            </text>
          </g>
        ))}
        <defs>
          <pattern id="nmr-shortfall-hatch" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
            <line x1="0" y1="0" x2="0" y2="6" stroke="var(--nmr-critical)" strokeWidth="2" />
          </pattern>
        </defs>
        {scale.min < 0 && values.some((value) => value < 0) ? (
          <rect
            x={xAt(values.findIndex((value) => value < 0))}
            y={Math.min(yAt(0), plotBottom)}
            width={Math.max(width - padRight - xAt(values.findIndex((value) => value < 0)), 0)}
            height={Math.max(plotBottom - yAt(0), 0)}
            fill="url(#nmr-shortfall-hatch)"
          />
        ) : null}
        {lowIndex >= 0 && values[lowIndex] < 0 ? (
          <text x={xAt(lowIndex)} y={Math.max(14, yAt(values[lowIndex]) - 28)} textAnchor="middle" fill="var(--nmr-chart-low)" fontSize="12" fontWeight="700">
            {`Below $0 · ${axisDate(points[lowIndex].date)}`}
          </text>
        ) : null}
        {floorY != null ? (
          <line x1={padLeft} x2={width - padRight} y1={floorY} y2={floorY} stroke="var(--nmr-flow-negative)" strokeDasharray="1 4" strokeWidth="1.5" />
        ) : null}
        {solid.length > 1 ? (
          <path d={line(solid, 0)} fill="none" stroke="var(--nmr-ink)" strokeWidth="2.25" />
        ) : null}
        {dashed.length > 1 ? (
          <path d={line(dashed, dashedOffset)} fill="none" stroke="var(--nmr-ink)" strokeWidth="2.25" strokeDasharray="6 5" />
        ) : null}
        {exactTodayIndex >= 0 ? (
          <circle cx={xAt(exactTodayIndex)} cy={yAt(values[exactTodayIndex])} r="5" fill="var(--nmr-surface)" stroke="var(--nmr-ink)" strokeWidth="2" />
        ) : null}
        {points.map((point, index) => {
          if (!paydaySet.has(point.date)) {
            return null;
          }
          const x = xAt(index);
          const y = yAt(Number(point.projected));
          return <polygon key={`${point.date}-${index}`} points={`${x},${y - 6} ${x + 5},${y} ${x},${y + 6} ${x - 5},${y}`} fill="var(--nmr-ink)" />;
        })}
        {dips.map((index) => {
          const x = xAt(index);
          const y = yAt(values[index]);
          const showAmount = !longSeries || points[index].date === lowDate;
          return (
            <g key={`dip-${index}`} data-testid={points[index].date === lowDate ? "runway-dip" : undefined}>
              <circle cx={x} cy={y} r="4" fill="var(--nmr-flow-negative)" />
              {showAmount ? (
                <text
                  x={index === points.length - 1 ? Math.min(x, width - padRight) : x}
                  y={Math.max(12, y - 12)}
                  textAnchor={index === points.length - 1 ? "end" : "middle"}
                  fill="var(--nmr-chart-low)"
                  fontSize={labelFontSize}
                  fontWeight="700"
                >
                  {formatMoney(values[index])}
                </text>
              ) : null}
            </g>
          );
        })}
        {dateLabels.map(({ point, index }, labelIndex) => {
          const x = xAt(index);
          const prev = dateLabels[labelIndex - 1];
          const next = dateLabels[labelIndex + 1];
          let anchor = index === 0 ? "start" : index === points.length - 1 ? "end" : "middle";
          if (next && xAt(next.index) - x < 48) {
            anchor = "end";
          } else if (prev && x - xAt(prev.index) < 48 && anchor === "middle") {
            anchor = "start";
          }
          const caption = Boolean(today) && point.date === today
            ? "Today"
            : point.date === firstPayday
              ? `Payday ${axisDate(point.date)}`
              : axisDate(point.date);
          return (
            <text
              key={`label-${point.date}-${index}`}
              data-testid="runway-date-label"
              data-date={point.date}
              x={x}
              y={height - 8}
              textAnchor={anchor}
              fill="var(--nmr-muted)"
              fontSize={labelFontSize}
            >
              {caption}
            </text>
          );
        })}
      </Box>
      <Box data-testid="chart-legend" sx={{ display: "flex", flexWrap: "wrap", gap: 2.5, mt: 1.5, color: "var(--nmr-muted)", fontSize: 13, alignItems: "center" }}>
        <Box component="span" sx={{ display: "inline-flex", alignItems: "center", gap: 0.75 }}>
          <Box component="span" sx={{ width: 20, borderTop: "2px dashed var(--nmr-ink)" }} />
          Dashed = planned
        </Box>
        <Box component="span" sx={{ display: "inline-flex", alignItems: "center", gap: 0.75 }}>
          <Box component="span" sx={{ width: 20, borderTop: "2px dotted var(--nmr-flow-negative)" }} />
          {Number.isFinite(floorAmount) ? `Floor ${formatMoney(floorAmount)}` : "Floor"}
        </Box>
        <Box component="span" sx={{ display: "inline-flex", alignItems: "center", gap: 0.75 }}>
          <Box component="span" sx={{ width: 9, height: 9, bgcolor: "var(--nmr-ink)", transform: "rotate(45deg)" }} />
          Payday
        </Box>
        <Box component="span" sx={{ display: "inline-flex", alignItems: "center", gap: 0.75 }}>
          <Box component="span" sx={{ width: 9, height: 9, borderRadius: "50%", bgcolor: "var(--nmr-flow-negative)" }} />
          Dip
        </Box>
      </Box>
    </Box>
  );
}
