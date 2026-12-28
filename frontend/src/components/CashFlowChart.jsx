import { useCallback, useEffect, useRef, useState } from "react";
import { Box, Typography } from "@mui/material";
import { formatMoney } from "../formatMoney.js";
import {
  axisSpansYears,
  formatAxisDate,
  formatCompactMoney,
  formatExactMoney,
  formatFriendlyDate,
  SAFETY_FLOOR,
} from "../leftoverCaptions.js";
import {
  floorRunDrawEnd,
  floorRuns,
  floorStepTooltip,
  placeFloorAmountLabel,
  placeLastRiserLabel,
  placeNarrowStepLabel,
  placeRoomLabel,
  stepAmountHiddenByScrub,
  stepAmountOnLeft,
  stepsInWindow,
} from "../floorLine.js";
import { roomFillPath, smoothAreaPath, smoothBandPath, smoothCurvePath } from "../cashFlowChartPath.js";
import { dedupeAxisTicks, labelBox, placeSeriesLowLabel, settleRoomLabel } from "../chartLabels.js";
import { FONT_STACK, NMR } from "../theme.js";

function toNumber(value) {
  return Number(value);
}

const axisFont = FONT_STACK.map((name) => (name.includes(" ") ? `"${name}"` : name)).join(", ");
const PLOT_HEIGHT = 240;
const NARROW_QUERY = "(max-width: 599px)";

function peakIndex(points, lowIndex) {
  let best = -1;
  let bestValue = Number.NEGATIVE_INFINITY;
  points.forEach((point, index) => {
    if (index === 0 || index === lowIndex) {
      return;
    }
    const value = toNumber(point.projected);
    if (value > bestValue) {
      bestValue = value;
      best = index;
    }
  });
  return best;
}

function defaultDay(points, today) {
  if (!points.length) {
    return null;
  }
  if (today && points.some((point) => point.date === today)) {
    return today;
  }
  return points[0].date;
}

function usePlotWidth() {
  const [width, setWidth] = useState(640);
  const observerRef = useRef(null);
  const ref = useCallback((node) => {
    if (observerRef.current) {
      observerRef.current.disconnect();
      observerRef.current = null;
    }
    if (!node) {
      return;
    }
    const measure = () => {
      const next = Math.round(node.getBoundingClientRect().width);
      if (next > 0) {
        setWidth(next);
      }
    };
    measure();
    if (typeof ResizeObserver !== "function") {
      return;
    }
    const observer = new ResizeObserver(measure);
    observer.observe(node);
    observerRef.current = observer;
  }, []);
  return [ref, width];
}

function balanceLineSamples(points, xAt, yAt) {
  const samples = points.map((point, index) => ({
    x: xAt(index),
    y: yAt(toNumber(point.projected)),
  }));
  for (let index = 0; index < points.length - 1; index += 1) {
    const x1 = xAt(index);
    const y1 = yAt(toNumber(points[index].projected));
    const x2 = xAt(index + 1);
    const y2 = yAt(toNumber(points[index + 1].projected));
    const steps = Math.max(1, Math.ceil(Math.abs(x2 - x1) / 8));
    for (let step = 1; step < steps; step += 1) {
      const t = step / steps;
      samples.push({
        x: x1 + (x2 - x1) * t,
        y: y1 + (y2 - y1) * t,
      });
    }
  }
  return samples;
}

function useNarrow() {
  const [narrow, setNarrow] = useState(false);
  useEffect(() => {
    if (typeof window.matchMedia !== "function") {
      return undefined;
    }
    const media = window.matchMedia(NARROW_QUERY);
    const apply = () => setNarrow(media.matches);
    apply();
    media.addEventListener("change", apply);
    return () => media.removeEventListener("change", apply);
  }, []);
  return narrow;
}

function FloorTip({ label, x, y, plotLeft, plotRight, plotTop }) {
  const tipWidth = Math.min(320, Math.max(180, label.length * 7.2 + 20));
  let left = x - tipWidth / 2;
  if (left < plotLeft) {
    left = plotLeft;
  }
  if (left + tipWidth > plotRight) {
    left = plotRight - tipWidth;
  }
  let top = y - 28;
  if (top < plotTop) {
    top = y + 14;
  }
  return (
    <g data-testid="floor-step-tooltip" style={{ pointerEvents: "none" }}>
      <rect x={left} y={top} width={tipWidth} height={24} rx="6" fill={NMR.paper} stroke={NMR.teal} strokeWidth="1" />
      <text
        x={left + tipWidth / 2}
        y={top + 16}
        textAnchor="middle"
        fill={NMR.ink}
        fontSize="12"
        fontFamily={axisFont}
        fontWeight="600"
      >
        {label}
      </text>
    </g>
  );
}

export default function CashFlowChart({
  points,
  lowPoint,
  leftover = 0,
  showUnderlay = false,
  today,
  floorLine = null,
  roomPoint = null,
}) {
  const [plotRef, plotWidth] = usePlotWidth();
  const narrow = useNarrow();
  const [scrubDate, setScrubDate] = useState(null);
  const [dragging, setDragging] = useState(false);
  const [tipDate, setTipDate] = useState(null);
  if (!points.length) {
    return null;
  }
  const values = points.map((point) => toNumber(point.projected));
  const dates = points.map((point) => point.date);
  const runs = floorRuns(dates, floorLine);
  const steps = stepsInWindow(floorLine, dates);
  const useFloorLine = runs.length > 0;
  const floorValues = useFloorLine ? runs.map((run) => run.floor) : [SAFETY_FLOOR];
  const axisFloor = Math.min(...floorValues);
  const endFloor = useFloorLine ? runs[runs.length - 1].floor : SAFETY_FLOOR;
  const width = plotWidth;
  const height = PLOT_HEIGHT;
  const padX = 48;
  const padTop = 16;
  const padBottom = 18;
  const innerW = width - padX * 2;
  const innerH = height - padTop - padBottom;
  const minValue = Math.min(axisFloor, ...values);
  const maxValue = Math.max(...floorValues, ...values);
  const span = maxValue - minValue || 1;

  function xAt(index) {
    if (points.length === 1) {
      return padX + innerW / 2;
    }
    return padX + (index / (points.length - 1)) * innerW;
  }

  function yAt(value) {
    return padTop + ((maxValue - value) / span) * innerH;
  }

  function band(index) {
    const x = xAt(index);
    const left = index === 0 ? padX : (xAt(index - 1) + x) / 2;
    const right = index === points.length - 1 ? padX + innerW : (x + xAt(index + 1)) / 2;
    return { x: left, width: Math.max(right - left, 1) };
  }

  const line = smoothCurvePath(
    (index) => xAt(index),
    (index) => yAt(toNumber(points[index].projected)),
    points.length,
  );
  const plotBottom = padTop + innerH;
  const leftoverN = Math.max(0, toNumber(leftover) || 0);
  const drawUnderlay = Boolean(showUnderlay && leftoverN > 0 && !useFloorLine);
  const minHint = span * 0.1;
  const underlayDepth = Math.max(leftoverN, minHint);
  const scheduledY = (index) => yAt(toNumber(points[index].projected));
  const underlayY = (index) =>
    yAt(Math.max(minValue, toNumber(points[index].projected) - underlayDepth));
  const clipArea = smoothAreaPath(
    (index) => xAt(index),
    scheduledY,
    points.length,
    plotBottom,
  );
  const underlayBand = drawUnderlay
    ? smoothBandPath((index) => xAt(index), scheduledY, underlayY, points.length)
    : "";
  const floorCorners = [];
  if (useFloorLine) {
    runs.forEach((run, index) => {
      const next = runs[index + 1];
      const end = floorRunDrawEnd(run, next);
      const y = yAt(run.floor);
      if (index > 0) {
        floorCorners.push([xAt(run.start), y]);
      } else {
        floorCorners.push([xAt(run.start), y]);
      }
      floorCorners.push([xAt(end), y]);
    });
  }
  const roomPath = useFloorLine ? roomFillPath(line, floorCorners) : "";
  const zeroY = yAt(0);
  const floorY = yAt(axisFloor);
  const endFloorY = yAt(endFloor);
  const showZero = minValue <= 0 && maxValue >= 0;
  const lowIndex = lowPoint ? points.findIndex((point) => point.date === lowPoint.date) : -1;
  const highIndex = peakIndex(points, lowIndex);
  const last = points[points.length - 1];
  const first = points[0];
  const idle = points.find((point) => point.date === defaultDay(points, today)) ?? first;
  const scrubbed = points.find((point) => point.date === scrubDate) ?? null;
  const active = scrubbed ?? idle;
  const activeIndex = points.findIndex((point) => point.date === active.date);
  const showScrub = Boolean(scrubbed);

  function selectDay(point) {
    setScrubDate(point.date);
    setTipDate(steps.some((step) => step.date === point.date) ? point.date : null);
  }
  function clearScrub() {
    setDragging(false);
    setScrubDate(null);
  }
  function showStep(date) {
    setTipDate(date);
  }
  function hideStep(date) {
    setTipDate((current) => (current === date ? null : current));
  }
  const floorByDate = new Map((floorLine?.points || []).map((point) => [point.date, Number(point.floor)]));
  const openTip = steps.find((step) => step.date === tipDate) || null;
  const dipX = lowIndex >= 0 ? xAt(lowIndex) : null;
  const dipY = lowIndex >= 0 ? yAt(toNumber(points[lowIndex].projected)) : null;
  const dipFloor = lowIndex >= 0
    ? (useFloorLine ? (floorByDate.get(points[lowIndex].date) ?? axisFloor) : SAFETY_FLOOR)
    : axisFloor;
  const roomIndex = roomPoint ? points.findIndex((point) => point.date === roomPoint.date) : -1;
  const roomValue = roomIndex >= 0 ? toNumber(roomPoint.projected) : null;
  const roomFloor = roomIndex >= 0
    ? (useFloorLine ? (floorByDate.get(roomPoint.date) ?? axisFloor) : SAFETY_FLOOR)
    : dipFloor;
  const roomAmount = roomValue != null
    ? Math.max(0, roomValue - roomFloor)
    : (lowIndex >= 0 ? Math.max(0, toNumber(points[lowIndex].projected) - dipFloor) : 0);
  const tipLabel = openTip ? floorStepTooltip(openTip.applied, openTip.floor) : "";
  const roomText = `Room to spend ${formatExactMoney(roomAmount)}`;
  const lastStep = steps.length ? steps[steps.length - 1] : null;
  const lastAmount = lastStep ? `+${formatExactMoney(lastStep.applied)}` : "";
  const lastRun = runs.length ? runs[runs.length - 1] : null;
  const lastRiserIndex = lastStep ? dates.indexOf(lastStep.date) : -1;
  const lastRiserPx = lastRiserIndex >= 0 ? xAt(lastRiserIndex) : null;
  const floorText = `Floor ${formatExactMoney(endFloor)}`;
  const plotRight = width - padX;
  const scrubX = showScrub ? xAt(activeIndex) : null;
  const balanceSamples = balanceLineSamples(points, xAt, yAt);
  const curveSegments = [];
  for (let index = 0; index < points.length - 1; index += 1) {
    curveSegments.push({
      x1: xAt(index),
      y1: yAt(toNumber(points[index].projected)),
      x2: xAt(index + 1),
      y2: yAt(toNumber(points[index + 1].projected)),
    });
  }
  const lastRiserPlace = lastStep && lastRun?.prevFloor != null && lastRiserPx != null
    ? placeLastRiserLabel({
      riserX: lastRiserPx,
      upperY: yAt(lastRun.floor),
      lowerY: yAt(lastRun.prevFloor),
      amountLabel: lastAmount,
      floorLabel: floorText,
      narrow,
      balanceSamples,
    })
    : null;
  const stackWidth = lastRiserPlace
    ? Math.max(lastAmount.length, floorText.length) * 7.2
    : (narrow && lastAmount ? lastAmount.length * 7.2 + 8 : 0);
  const lastRiserX = lastRiserPx == null ? null : lastRiserPx - (narrow ? stackWidth : 0);
  const stackLabel = lastAmount.length >= floorText.length ? lastAmount : floorText;
  const stackHidden = Boolean(lastRiserPlace) && (
    (openTip?.date === lastStep.date && !narrow)
    || stepAmountHiddenByScrub({
      narrow,
      scrubX,
      stepX: lastRiserPx,
      onLeft: true,
      label: stackLabel,
    })
  );
  const climbX = (() => {
    if (lowIndex < 0) {
      return null;
    }
    let lastFlat = null;
    for (let index = lowIndex; index < points.length; index += 1) {
      if (toNumber(points[index].projected) <= dipFloor + 1) {
        lastFlat = xAt(index);
      } else {
        break;
      }
    }
    const rises = points.slice(lowIndex).some((point) => toNumber(point.projected) > dipFloor + 1);
    if (!rises || lastFlat == null || lastFlat <= dipX + 24) {
      return null;
    }
    return lastFlat;
  })();
  const labelX = roomIndex >= 0 ? xAt(roomIndex) : dipX;
  const labelY = roomIndex >= 0 ? yAt(roomValue) : dipY;
  const preferredRoom = (roomIndex >= 0 || lowIndex >= 0)
    ? placeRoomLabel({
      narrow,
      dipX: labelX,
      dipY: labelY,
      floorY: yAt(roomIndex >= 0 ? roomFloor : dipFloor),
      label: roomText,
      lastRiserX,
      plotLeft: padX,
      plotRight,
      plotTop: padTop,
      climbX,
    })
    : null;
  const axisDateY = height - 4;
  const dipIsStart = lowIndex === 0;
  const dipIsEnd = lowIndex >= 0 && lowIndex === points.length - 1;
  const dipDateX = dipIsStart && dipY != null && dipY + 14 > axisDateY - 8 ? dipX + 36 : dipX;
  const dipDateAnchor = dipIsStart ? "start" : "middle";
  const yearOnAxis = axisSpansYears(points);
  const axisTicks = [];
  if (!dipIsStart) {
    axisTicks.push({
      id: "start",
      x: padX,
      y: axisDateY,
      text: formatAxisDate(first.date, { year: yearOnAxis }),
      anchor: "start",
      priority: 2,
    });
  }
  if (lowIndex >= 0) {
    axisTicks.push({
      id: "dip",
      x: dipIsEnd ? plotRight : dipDateX,
      y: axisDateY,
      text: formatAxisDate(points[lowIndex].date, { year: yearOnAxis }),
      anchor: dipIsEnd ? "end" : dipDateAnchor,
      priority: 3,
    });
  }
  if (!dipIsEnd) {
    axisTicks.push({
      id: "end",
      x: plotRight,
      y: axisDateY,
      text: formatAxisDate(last.date, { year: yearOnAxis }),
      anchor: "end",
      priority: 1,
    });
  }
  const keptTicks = dedupeAxisTicks(axisTicks);
  const tickBoxes = keptTicks.map((tick) => tick.box);
  const lowLabelText = formatExactMoney(minValue);
  const lowLabelPlace = minValue < axisFloor
    ? placeSeriesLowLabel({
      x: 4,
      y: yAt(minValue),
      text: lowLabelText,
      obstacles: tickBoxes,
      plotTop: padTop,
    })
    : null;
  const floorLabelBelow = endFloorY + 14;
  const floorLabelY = floorLabelBelow + 12 < height - 4 ? floorLabelBelow : Math.max(14, endFloorY - 4);
  const roomObstacles = [...tickBoxes];
  if (lowLabelPlace) {
    roomObstacles.push(labelBox({
      ...lowLabelPlace,
      text: lowLabelText,
      anchor: "start",
      baseline: "middle",
    }));
  }
  if (lastRiserPlace && !stackHidden) {
    roomObstacles.push(labelBox({
      x: lastRiserPlace.x,
      y: lastRiserPlace.amountY,
      text: lastAmount,
      anchor: "end",
    }));
    roomObstacles.push(labelBox({
      x: lastRiserPlace.x,
      y: lastRiserPlace.floorY,
      text: floorText,
      anchor: "end",
    }));
  } else {
    roomObstacles.push(labelBox({
      x: plotRight,
      y: floorLabelY,
      text: floorText,
      anchor: "end",
    }));
  }
  roomObstacles.push(labelBox({
    x: plotRight,
    y: 12,
    text: formatCompactMoney(maxValue),
    anchor: "end",
  }));
  const roomPlace = preferredRoom
    ? settleRoomLabel({
      placed: preferredRoom,
      text: roomText,
      samples: balanceSamples,
      segments: curveSegments,
      obstacles: roomObstacles,
      plotTop: padTop,
      plotLeft: padX,
      plotRight,
      dipX: labelX,
      dipY: labelY,
    })
    : null;
  const floorAmountLabel = formatExactMoney(axisFloor);
  const floorAmountPlace = placeFloorAmountLabel({
    x: 4,
    y: floorY,
    label: floorAmountLabel,
    dipX,
    dipY,
  });
  const narrowStepPlaces = new Map();
  if (narrow) {
    const obstacles = [];
    if (roomPlace) {
      const roomLines = roomPlace.lines || [roomText];
      const roomSize = roomPlace.fontSize || 12;
      const roomSpan = Math.max(...roomLines.map((line) => line.length * 7.2 * (roomSize / 12)));
      const roomLeft = roomPlace.anchor === "end"
        ? roomPlace.x - roomSpan
        : roomPlace.anchor === "middle"
          ? roomPlace.x - roomSpan / 2
          : roomPlace.x;
      obstacles.push({
        left: roomLeft,
        right: roomLeft + roomSpan,
        top: roomPlace.y - 12,
        bottom: roomPlace.y + 2 + (roomLines.length - 1) * 14,
      });
    }
    if (lastRiserPlace && !stackHidden) {
      const stackSpan = Math.max(lastAmount.length, floorText.length) * 7.2;
      obstacles.push({
        left: lastRiserPlace.x - stackSpan,
        right: lastRiserPlace.x,
        top: lastRiserPlace.amountY - 12,
        bottom: lastRiserPlace.floorY + 2,
      });
    }
    steps.forEach((step) => {
      if (lastRiserPlace && lastStep?.date === step.date) {
        return;
      }
      const run = runs.find((item) => item.from === step.date);
      if (!run || run.prevFloor == null) {
        return;
      }
      const stepIndex = dates.indexOf(step.date);
      const amountText = `+${formatExactMoney(step.applied)}`;
      const placed = placeNarrowStepLabel({
        riserX: xAt(stepIndex),
        upperY: yAt(run.floor),
        lowerY: yAt(run.prevFloor),
        label: amountText,
        balanceSamples,
        obstacles,
      });
      narrowStepPlaces.set(step.date, placed);
      obstacles.push({
        left: placed.x - placed.width,
        right: placed.x,
        top: placed.y - 12,
        bottom: placed.y + 2,
      });
    });
  }

  return (
    <Box
      ref={plotRef}
      sx={{
        width: "100%",
        "@media (max-width: 599px)": {
          "& [data-testid^='floor-step-']:focus": { outline: "none" },
          "& [data-testid^='floor-step-']:focus .floor-step-ring": { opacity: 1 },
        },
      }}
    >
      <Typography
        data-testid="chart-hover"
        variant="subtitle2"
        aria-live="polite"
        sx={{
          minHeight: "20px",
          lineHeight: "20px",
          fontSize: 12,
          visibility: "visible",
        }}
      >
        {`${formatFriendlyDate(active.date)} · ${formatMoney(active.projected)}`}
      </Typography>
      <Box
        component="svg"
        className="nmr-cashflow-chart"
        role="img"
        aria-label={`Projected from ${first.date} to ${last.date}`}
        viewBox={`0 0 ${width} ${height}`}
        preserveAspectRatio="xMinYMin meet"
        onPointerUp={(event) => {
          setDragging(false);
          if (event.pointerType !== "mouse") {
            setScrubDate(null);
          }
        }}
        onPointerLeave={clearScrub}
        sx={{ display: "block", width: "100%", height: `${PLOT_HEIGHT}px`, cursor: "pointer" }}
      >
        <defs>
          <linearGradient
            id="nmr-cashflow-underlay"
            data-testid="curve-underlay-gradient"
            gradientUnits="objectBoundingBox"
            x1="0"
            y1="0"
            x2="0"
            y2="1"
          >
            <stop offset="0%" stopColor="var(--chart-fill)" stopOpacity="1" />
            <stop offset="100%" stopColor="var(--chart-fill)" stopOpacity="1" />
          </linearGradient>
          {drawUnderlay ? (
            <clipPath id="nmr-cashflow-underlay-clip" data-testid="curve-underlay-clip">
              <path d={clipArea} />
            </clipPath>
          ) : null}
        </defs>
        {useFloorLine && roomPath ? (
          <path data-testid="room-fill" d={roomPath} fill="var(--nmr-chart-room-fill)" stroke="none" />
        ) : null}
        {drawUnderlay ? (
          <path
            data-testid="curve-underlay"
            d={underlayBand}
            fill="var(--chart-fill)"
            clipPath="url(#nmr-cashflow-underlay-clip)"
          />
        ) : null}
        {showZero ? (
          <line
            x1={padX}
            y1={zeroY}
            x2={width - padX}
            y2={zeroY}
            stroke="var(--nmr-chart-axis)"
            strokeDasharray="4 4"
          />
        ) : null}
        {useFloorLine ? (
          runs.map((run, index) => {
            const next = runs[index + 1];
            const end = floorRunDrawEnd(run, next);
            const y = yAt(run.floor);
            const coords = [];
            if (index > 0 && run.prevFloor != null) {
              coords.push([xAt(run.start), yAt(run.prevFloor)]);
            }
            coords.push([xAt(run.start), y]);
            coords.push([xAt(end), y]);
            return (
              <polyline
                key={run.from}
                data-testid={`floor-run-${run.from}`}
                data-solid={run.solid ? "true" : "false"}
                points={coords.map(([px, py]) => `${px},${py}`).join(" ")}
                fill="none"
                stroke="var(--floor)"
                strokeWidth="2"
                strokeLinejoin="miter"
                strokeLinecap="butt"
                strokeDasharray={run.solid ? undefined : "4 4"}
              />
            );
          })
        ) : (
          <line
            data-testid="safety-floor"
            x1={padX}
            y1={floorY}
            x2={width - padX}
            y2={floorY}
            stroke="var(--floor)"
            strokeDasharray="4 4"
          />
        )}
        {lastRiserPlace && !stackHidden ? (
          <text
            data-testid="floor-label"
            x={lastRiserPlace.x}
            y={lastRiserPlace.amountY}
            textAnchor="end"
            fontSize="12"
            fontFamily={axisFont}
            fontWeight="600"
          >
            <tspan
              data-testid={`floor-step-amount-${lastStep.date}`}
              x={lastRiserPlace.x}
              y={lastRiserPlace.amountY}
              fill="var(--nmr-chart-step-label)"
            >
              {lastAmount}
            </tspan>
            <tspan
              data-testid="floor-label-name"
              x={lastRiserPlace.x}
              y={lastRiserPlace.floorY}
              fill="var(--nmr-chart-floor-label)"
            >
              {floorText}
            </tspan>
          </text>
        ) : null}
        {!lastRiserPlace ? (
          <text
            data-testid="floor-label"
            x={plotRight}
            y={floorLabelY}
            textAnchor="end"
            fill="var(--nmr-chart-floor-label)"
            fontSize="12"
            fontFamily={axisFont}
            fontWeight="600"
          >
            {floorText}
          </text>
        ) : null}
        {roomPlace ? (
          <text
            data-testid="room-to-spend-gap"
            x={roomPlace.x}
            y={roomPlace.y}
            textAnchor={roomPlace.anchor}
            fill="var(--nmr-chart-room-label)"
            fontSize={roomPlace.fontSize || 12}
            fontFamily={axisFont}
            fontWeight="700"
            style={{ pointerEvents: "none" }}
          >
            {(roomPlace.lines || [roomText]).map((line, index, lines) => (
              <tspan key={`${line}-${index}`} x={roomPlace.x} dy={index === 0 ? 0 : 14}>
                {index < lines.length - 1 ? `${line} ` : line}
              </tspan>
            ))}
          </text>
        ) : null}
        <path data-testid="curve-line" d={line} fill="none" stroke="var(--chart-line)" strokeWidth="2.5" strokeLinejoin="round" strokeLinecap="round" />
        <circle
          data-testid="chart-start-dot"
          cx={xAt(0)}
          cy={yAt(toNumber(first.projected))}
          r="3.5"
          fill="var(--nmr-chart-start)"
          stroke="var(--nmr-chart-start-ring)"
          strokeWidth="2"
        />
        {highIndex >= 0 ? (
          <circle
            cx={xAt(highIndex)}
            cy={yAt(toNumber(points[highIndex].projected))}
            r="3.5"
            fill={NMR.teal}
          />
        ) : null}
        {lowIndex >= 0 ? (
          <g data-testid="dip-beacon">
            <circle cx={dipX} cy={dipY} r="14" fill={NMR.yellow} opacity="0.28" />
            <circle
              data-testid="dip-beacon-core"
              cx={dipX}
              cy={dipY}
              r="6"
              fill={NMR.yellow}
              stroke={NMR.coral}
              strokeWidth="1.5"
            />
          </g>
        ) : null}
        {showScrub && activeIndex >= 0 ? (
          <g data-testid="day-scrubber" data-date={active.date}>
            <line
              x1={xAt(activeIndex)}
              y1={padTop}
              x2={xAt(activeIndex)}
              y2={padTop + innerH}
              stroke={NMR.yellow}
              strokeDasharray="3 3"
            />
            <circle
              cx={xAt(activeIndex)}
              cy={yAt(toNumber(active.projected))}
              r="6"
              fill={NMR.yellow}
              stroke={NMR.ink}
              strokeWidth="1.25"
            />
          </g>
        ) : null}
        <text
          data-testid="chart-y-max"
          x={width - padX}
          y={12}
          textAnchor="end"
          fill="var(--nmr-chart-axis)"
          fontSize="12"
          fontFamily={axisFont}
        >
          {formatCompactMoney(maxValue)}
        </text>
        <text
          data-testid="chart-y-min"
          x={floorAmountPlace.x}
          y={floorAmountPlace.y}
          fill="var(--nmr-chart-axis)"
          fontSize="12"
          fontFamily={axisFont}
          dominantBaseline="middle"
        >
          {floorAmountLabel}
        </text>
        {lowLabelPlace ? (
          <text
            data-testid="chart-y-low"
            x={lowLabelPlace.x}
            y={lowLabelPlace.y}
            fill="var(--nmr-chart-axis)"
            fontSize="12"
            fontFamily={axisFont}
            dominantBaseline="middle"
          >
            {lowLabelText}
          </text>
        ) : null}
        {keptTicks.map((tick) => (
          <text
            key={tick.id}
            data-testid={`chart-x-${tick.id}`}
            x={tick.x}
            y={tick.y}
            textAnchor={tick.anchor}
            fill={tick.id === "dip" ? "var(--nmr-expense-text)" : "var(--nmr-chart-axis)"}
            fontSize="12"
            fontFamily={axisFont}
            fontWeight={tick.id === "dip" ? "700" : undefined}
          >
            {tick.text}
          </text>
        ))}
        {points.map((point, index) => {
          const hit = band(index);
          return (
            <rect
              key={`${point.date}-${index}`}
              data-testid={`chart-day-${point.date}`}
              x={hit.x}
              y={padTop}
              width={hit.width}
              height={innerH}
              fill="transparent"
              style={{ cursor: "pointer" }}
              onMouseEnter={() => selectDay(point)}
              onPointerDown={(event) => {
                event.preventDefault();
                setDragging(true);
                selectDay(point);
              }}
              onPointerEnter={() => {
                if (dragging) {
                  selectDay(point);
                }
              }}
            />
          );
        })}
        {steps.map((step) => {
          const index = dates.indexOf(step.date);
          const x = xAt(index);
          const y = yAt(step.floor);
          const label = floorStepTooltip(step.applied, step.floor);
          const amountLabel = `+${formatExactMoney(step.applied)}`;
          const placed = narrowStepPlaces.get(step.date) || null;
          const labelOnLeft = placed ? true : stepAmountOnLeft({
            narrow,
            isLast: lastStep?.date === step.date,
            x,
            plotRight,
          });
          const hiddenByScrub = stepAmountHiddenByScrub({
            narrow,
            scrubX,
            stepX: placed ? placed.x + 8 : x,
            onLeft: labelOnLeft,
            label: amountLabel,
          });
          const stackedHere = Boolean(lastRiserPlace) && lastStep?.date === step.date;
          const showAmount = !stackedHere && (!openTip || openTip.date !== step.date || narrow) && !hiddenByScrub;
          return (
            <g
              key={step.date}
              data-testid={`floor-step-${step.date}`}
              data-dashed={step.solid ? "false" : "true"}
              tabIndex={0}
              role="button"
              aria-label={label}
              onMouseEnter={() => showStep(step.date)}
              onMouseLeave={() => hideStep(step.date)}
              onFocus={() => showStep(step.date)}
              onBlur={() => hideStep(step.date)}
              onPointerDown={() => showStep(step.date)}
            >
              <circle className="floor-step-ring" cx={x} cy={y} r="9" fill="none" stroke="var(--nmr-ink)" strokeWidth="2" opacity="0" />
              <circle cx={x} cy={y} r="14" fill="transparent" />
              <circle
                cx={x}
                cy={y}
                r="3.5"
                fill={step.solid ? NMR.teal : NMR.paper}
                stroke={NMR.teal}
                strokeWidth="1.5"
                strokeDasharray={step.solid ? undefined : "2 2"}
              />
              {showAmount ? (
                <text
                  data-testid={`floor-step-amount-${step.date}`}
                  x={placed ? placed.x : (labelOnLeft ? x - 8 : x + 8)}
                  y={placed ? placed.y : y - 8}
                  textAnchor={placed || labelOnLeft ? "end" : "start"}
                  fill="var(--nmr-chart-step-label)"
                  fontSize="12"
                  fontFamily={axisFont}
                  fontWeight="600"
                >
                  {amountLabel}
                </text>
              ) : null}
            </g>
          );
        })}
        {openTip && !narrow ? (
          <FloorTip
            label={tipLabel}
            x={xAt(dates.indexOf(openTip.date))}
            y={yAt(openTip.floor)}
            plotLeft={padX}
            plotRight={width - padX}
            plotTop={padTop}
          />
        ) : null}
      </Box>
      {narrow && openTip ? (
        <Typography
          data-testid="floor-step-tooltip"
          component="p"
          sx={{ fontSize: 12, lineHeight: "16px", fontWeight: 600, mt: 0.5, color: "var(--nmr-text)" }}
        >
          {tipLabel}
        </Typography>
      ) : null}
      {useFloorLine ? (
        <Typography
          data-testid="floor-legend"
          component="p"
          sx={{ fontSize: 12, lineHeight: "16px", mt: 0.5, color: "var(--nmr-chart-axis)" }}
        >
          Dashed = planned · Solid = cleared
        </Typography>
      ) : null}
    </Box>
  );
}
