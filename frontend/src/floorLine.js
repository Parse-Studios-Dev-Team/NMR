import { formatExactMoney } from "./leftoverCaptions.js";

export function floorStepTooltip(applied, floorNow) {
  return `+${formatExactMoney(applied)} floor transfer, floor now ${formatExactMoney(floorNow)}`;
}

export function floorOnDate(iso, floorLine) {
  if (!iso || !floorLine?.points?.length) {
    return null;
  }
  const point = floorLine.points.find((row) => row.date === iso);
  if (!point) {
    return null;
  }
  const amount = Number(point.floor);
  return Number.isFinite(amount) ? amount : null;
}

export function floorRuns(dates, floorLine) {
  const map = new Map((floorLine?.points || []).map((point) => [point.date, point]));
  if (!dates.length || map.size === 0) {
    return [];
  }
  const runs = [];
  let current = null;
  dates.forEach((date, index) => {
    const point = map.get(date);
    if (!point) {
      return;
    }
    const floor = Number(point.floor);
    const solid = point.solid === true;
    if (!current || current.floor !== floor || current.solid !== solid) {
      const next = {
        from: date,
        to: date,
        start: index,
        end: index,
        floor,
        solid,
        prevFloor: current ? current.floor : null,
      };
      runs.push(next);
      current = next;
    } else {
      current.to = date;
      current.end = index;
    }
  });
  return runs;
}

export function floorRunDrawEnd(run, nextRun) {
  return nextRun ? nextRun.start : run.end;
}

const LABEL_CHAR_PX = 7.2;
const ROOM_CHAR_PX = 8.8;
const BEACON_R = 14;

function labelHalf(label) {
  return (String(label).length * LABEL_CHAR_PX) / 2;
}

function textWidth(label, fontSize = 12) {
  return String(label).length * ROOM_CHAR_PX * (fontSize / 12);
}

function labelRight(x, anchor, lines, fontSize = 12) {
  const width = Math.max(...lines.map((line) => textWidth(line, fontSize)), 0);
  if (anchor === "end") {
    return x;
  }
  if (anchor === "middle") {
    return x + width / 2;
  }
  return x + width;
}

function crossesClimb(x, anchor, lines, fontSize, climbX) {
  if (climbX == null) {
    return false;
  }
  return labelRight(x, anchor, lines, fontSize) > climbX - 6;
}

function fitRoomLines(label, maxWidth) {
  const full = String(label);
  const wrapped = full.includes(" ")
    ? [full.slice(0, full.lastIndexOf(" ")), full.slice(full.lastIndexOf(" ") + 1)]
    : [full];
  const candidates = textWidth(full) <= maxWidth ? [[full]] : [wrapped, [full]];
  for (const lines of candidates) {
    const width = Math.max(...lines.map((line) => textWidth(line)));
    if (width <= maxWidth) {
      return { lines, fontSize: 12 };
    }
  }
  const lines = textWidth(wrapped[0]) <= textWidth(full) ? wrapped : [full];
  const widest = Math.max(...lines.map((line) => textWidth(line)));
  const fontSize = Math.max(8, Math.min(12, Math.floor((12 * maxWidth) / widest)));
  return { lines, fontSize };
}

export function placeRoomLabel({
  narrow,
  dipX,
  dipY,
  floorY,
  label,
  lastRiserX,
  plotLeft,
  plotRight = Number.POSITIVE_INFINITY,
  plotTop = 0,
  climbX = null,
}) {
  const half = labelHalf(label);
  const gap = Math.abs(Number(floorY) - Number(dipY));
  const onFloor = gap < 22;
  if (onFloor) {
    const above = dipY - BEACON_R - 12;
    const y = above >= plotTop + 12 ? above : dipY + BEACON_R + 16;
    let placed;
    if (dipX - half < plotLeft + 8) {
      placed = { x: dipX + BEACON_R + 8, y, anchor: "start" };
    } else if (dipX + half > plotRight - 4) {
      placed = { x: dipX - BEACON_R - 8, y, anchor: "end" };
    } else {
      placed = { x: dipX, y, anchor: "middle" };
    }
    const lines = [String(label)];
    if (crossesClimb(placed.x, placed.anchor, lines, 12, climbX)) {
      const startX = 4;
      const maxWidth = Math.max(36, climbX - 8 - startX);
      const fitted = fitRoomLines(label, maxWidth);
      const lineGap = 14;
      const amountY = dipY - BEACON_R - 16;
      const bottomY = Math.min(dipY - BEACON_R - 10, amountY - 18);
      const topY = Math.max(plotTop + 12, bottomY - (fitted.lines.length - 1) * lineGap);
      return { x: startX, y: topY, anchor: "start", lines: fitted.lines, fontSize: fitted.fontSize };
    }
    return placed;
  }
  if (!narrow) {
    let x = dipX;
    if (x - half < plotLeft) {
      x = plotLeft + half;
    }
    if (x + half > plotRight) {
      x = plotRight - half;
    }
    return { x, y: (dipY + floorY) / 2, anchor: "middle" };
  }
  const limit = lastRiserX == null ? dipX : lastRiserX - 6;
  let x = dipX;
  if (x + half > limit) {
    x = limit - half;
  }
  const minCenter = plotLeft + half;
  if (x < minCenter) {
    x = minCenter;
  }
  return { x, y: dipY + 28, anchor: "middle" };
}

export function placeFloorAmountLabel({ x, y, label, dipX = null, dipY = null, beaconR = BEACON_R }) {
  if (dipX == null || dipY == null) {
    return { x, y };
  }
  const width = String(label).length * LABEL_CHAR_PX;
  const overlaps = x + width > dipX - beaconR - 16
    && x < dipX + beaconR
    && Math.abs(y - dipY) < beaconR + 10;
  if (!overlaps) {
    return { x, y };
  }
  return { x, y: dipY - beaconR - 16 };
}

export function placeLastRiserLabel({
  riserX,
  upperY,
  lowerY,
  amountLabel,
  floorLabel,
  narrow,
  balanceSamples = [],
}) {
  const x = riserX - 6;
  const width = Math.max(String(amountLabel).length, String(floorLabel).length) * LABEL_CHAR_PX;
  const left = x - width;
  const mid = (upperY + lowerY) / 2;
  let amountY = mid - 7;
  let floorY = mid + 7;
  let dropped = false;
  if (narrow) {
    const top = amountY - 12;
    const bottom = floorY + 2;
    const hits = balanceSamples.some((sample) => (
      sample.x >= left && sample.x <= x && sample.y >= top && sample.y <= bottom
    ));
    if (hits) {
      dropped = true;
      amountY = lowerY + 16;
      floorY = amountY + 14;
    }
  }
  return { x, amountY, floorY, anchor: "end", dropped };
}

function stepLabelBox(x, y, width) {
  return { left: x - width, right: x, top: y - 12, bottom: y + 2 };
}

function boxHitsBalance(box, balanceSamples) {
  return balanceSamples.some((sample) => (
    sample.x >= box.left && sample.x <= box.right && sample.y >= box.top && sample.y <= box.bottom
  ));
}

function boxHitsObstacle(box, obstacles) {
  return obstacles.some((obstacle) => (
    obstacle.right >= box.left
    && obstacle.left <= box.right
    && obstacle.bottom >= box.top
    && obstacle.top <= box.bottom
  ));
}

export function placeNarrowStepLabel({
  riserX,
  upperY,
  lowerY,
  label,
  balanceSamples = [],
  obstacles = [],
}) {
  const x = riserX - 6;
  const width = String(label).length * LABEL_CHAR_PX;
  const mid = (upperY + lowerY) / 2;
  const candidates = [mid, lowerY + 16, upperY - 14, lowerY - 14, upperY + 16];
  let y = mid;
  for (const candidate of candidates) {
    const box = stepLabelBox(x, candidate, width);
    if (!boxHitsBalance(box, balanceSamples) && !boxHitsObstacle(box, obstacles)) {
      y = candidate;
      break;
    }
  }
  return { x, y, anchor: "end", dropped: y > lowerY, width };
}

export function stepAmountOnLeft({ narrow, isLast, x, plotRight }) {
  if (narrow && isLast) {
    return true;
  }
  return x > plotRight - 64;
}

export function stepAmountHiddenByScrub({ narrow, scrubX, stepX, onLeft, label }) {
  if (!narrow || scrubX == null) {
    return false;
  }
  const textWidth = String(label).length * LABEL_CHAR_PX;
  const edge = stepX + (onLeft ? -8 : 8);
  const left = onLeft ? edge - textWidth : edge;
  const right = onLeft ? edge : edge + textWidth;
  return scrubX >= left - 24 && scrubX <= right + 24;
}

export function stepsInWindow(floorLine, dates) {
  const present = new Set(dates);
  const grouped = new Map();
  for (const step of floorLine?.steps || []) {
    if (!present.has(step.date)) {
      continue;
    }
    const applied = Number(step.applied);
    if (!Number.isFinite(applied) || applied <= 0) {
      continue;
    }
    const existing = grouped.get(step.date);
    if (!existing) {
      grouped.set(step.date, {
        date: step.date,
        applied,
        floor: Number(step.floor),
        solid: step.solid === true,
      });
    } else {
      existing.applied += applied;
      existing.floor = Number(step.floor);
      existing.solid = existing.solid && step.solid === true;
    }
  }
  return [...grouped.values()];
}
