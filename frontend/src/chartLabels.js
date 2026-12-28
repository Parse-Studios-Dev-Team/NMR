const CHAR_PX = 7.2;

export function labelBox({ x, y, text, anchor = "start", fontSize = 12, baseline = "alphabetic" }) {
  const width = String(text).length * CHAR_PX * (fontSize / 12);
  const height = fontSize + (baseline === "alphabetic" ? fontSize * 0.25 : 0);
  let left = x;
  if (anchor === "middle") {
    left = x - width / 2;
  } else if (anchor === "end") {
    left = x - width;
  }
  const top = baseline === "middle" ? y - fontSize / 2 : y - fontSize;
  return { left, right: left + width, top, bottom: top + height };
}

export function boxesOverlap(a, b, pad = 4) {
  if (!a || !b) {
    return false;
  }
  return a.left < b.right + pad
    && a.right + pad > b.left
    && a.top < b.bottom + pad
    && a.bottom + pad > b.top;
}

export function hitsSamples(box, samples, pad = 4) {
  return samples.some((sample) => (
    sample.x >= box.left - pad
    && sample.x <= box.right + pad
    && sample.y >= box.top - pad
    && sample.y <= box.bottom + pad
  ));
}

export function segmentHitsBox(x1, y1, x2, y2, box, pad = 6) {
  const left = box.left - pad;
  const right = box.right + pad;
  const top = box.top - pad;
  const bottom = box.bottom + pad;
  const steps = Math.max(1, Math.ceil(Math.hypot(x2 - x1, y2 - y1)));
  for (let index = 0; index <= steps; index += 1) {
    const t = index / steps;
    const x = x1 + (x2 - x1) * t;
    const y = y1 + (y2 - y1) * t;
    if (x >= left && x <= right && y >= top && y <= bottom) {
      return true;
    }
  }
  return false;
}

export function dedupeAxisTicks(ticks) {
  const ranked = [...ticks].sort((a, b) => b.priority - a.priority || a.x - b.x);
  const kept = [];
  for (const tick of ranked) {
    const box = labelBox(tick);
    if (kept.some((item) => boxesOverlap(item.box, box))) {
      continue;
    }
    kept.push({ ...tick, box });
  }
  return kept.sort((a, b) => a.x - b.x);
}

export function placeSeriesLowLabel({ x, y, text, obstacles = [], plotTop = 16 }) {
  const shifts = [0, -22, -40, -58, -76];
  for (const shift of shifts) {
    const next = { x, y: y + shift };
    if (next.y < plotTop + 8) {
      continue;
    }
    const box = labelBox({ ...next, text, anchor: "start", baseline: "middle" });
    if (!obstacles.some((obstacle) => boxesOverlap(box, obstacle))) {
      return next;
    }
  }
  return { x, y: plotTop + 12 };
}

function roomBox(option, lines, fontSize) {
  const width = Math.max(...lines.map((line) => line.length * CHAR_PX * (fontSize / 12)), 0);
  const height = fontSize + Math.max(0, lines.length - 1) * 14;
  let left = option.x;
  if (option.anchor === "middle") {
    left = option.x - width / 2;
  } else if (option.anchor === "end") {
    left = option.x - width;
  }
  const top = option.y - fontSize;
  return { left, right: left + width, top, bottom: top + height };
}

function roomClear(option, lines, fontSize, samples, segments, obstacles, plotTop, plotRight) {
  const box = roomBox(option, lines, fontSize);
  if (box.top < plotTop - 2 || box.left < 0 || box.right > plotRight + 2) {
    return false;
  }
  if (obstacles.some((obstacle) => boxesOverlap(box, obstacle))) {
    return false;
  }
  if (hitsSamples(box, samples)) {
    return false;
  }
  return !segments.some((segment) => segmentHitsBox(segment.x1, segment.y1, segment.x2, segment.y2, box));
}

export function settleRoomLabel({
  placed,
  text,
  samples = [],
  segments = [],
  obstacles = [],
  plotTop = 16,
  plotLeft = 48,
  plotRight = Number.POSITIVE_INFINITY,
  dipX,
  dipY,
}) {
  const lines = placed.lines || [text];
  const fontSize = placed.fontSize || 12;
  const clear = (option) => roomClear(option, lines, fontSize, samples, segments, obstacles, plotTop, plotRight);
  const preferred = { x: placed.x, y: placed.y, anchor: placed.anchor };
  const candidates = [preferred];
  for (const lift of [20, 40, 64, 88]) {
    candidates.push({ x: preferred.x, y: preferred.y - lift, anchor: preferred.anchor });
  }
  const midX = plotLeft + (plotRight - plotLeft) / 2;
  for (const y of [plotTop + fontSize, plotTop + 40, plotTop + 72]) {
    candidates.push({ x: plotLeft + 8, y, anchor: "start" });
    candidates.push({ x: midX, y, anchor: "middle" });
    candidates.push({ x: plotRight - 8, y, anchor: "end" });
  }
  candidates.push({ x: Math.min(dipX, plotRight - 8), y: Math.max(plotTop + fontSize, dipY - 48), anchor: "end" });
  for (const candidate of candidates) {
    if (clear(candidate)) {
      if (candidate === preferred) {
        return placed;
      }
      return { ...placed, ...candidate, lines, fontSize };
    }
  }
  return { ...placed, x: plotLeft + 8, y: plotTop + fontSize, anchor: "start", lines, fontSize };
}
