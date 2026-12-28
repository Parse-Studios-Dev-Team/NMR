import { dedupeAxisTicks, labelBox, placeSeriesLowLabel, segmentHitsBox, settleRoomLabel } from "./chartLabels.js";
import { placeRoomLabel } from "./floorLine.js";

function overlap(a, b) {
  return a.left < b.right + 4 && a.right + 4 > b.left && a.top < b.bottom + 4 && a.bottom + 4 > b.top;
}

test("adjacent quarter ticks keep one label instead of painting Mar 4 onto Mar 5", () => {
  const endX = 1392;
  const dipX = endX - 1344 / 90;
  const kept = dedupeAxisTicks([
    { id: "start", x: 48, y: 236, text: "Dec 5, 2026", anchor: "start", priority: 2 },
    { id: "dip", x: dipX, y: 236, text: "Mar 4, 2027", anchor: "middle", priority: 3 },
    { id: "end", x: endX, y: 236, text: "Mar 5, 2027", anchor: "end", priority: 1 },
  ]);
  const text = kept.map((tick) => tick.text).join("");
  expect(text).not.toMatch(/Mar 4Mar 5|Mar 5Mar 4/);
  expect(kept.map((tick) => tick.id)).toContain("dip");
  expect(kept.map((tick) => tick.id)).not.toContain("end");
  const boxes = kept.map((tick) => tick.box);
  for (let index = 0; index < boxes.length; index += 1) {
    for (let other = index + 1; other < boxes.length; other += 1) {
      expect(overlap(boxes[index], boxes[other])).toBe(false);
    }
  }
});

test("the below-floor amount moves off the opening date", () => {
  const opening = labelBox({ x: 48, y: 236, text: "Dec 5, 2026", anchor: "start" });
  const placed = placeSeriesLowLabel({
    x: 4,
    y: 222,
    text: "-$400.50",
    obstacles: [opening],
  });
  const amount = labelBox({ ...placed, text: "-$400.50", anchor: "start", baseline: "middle" });
  expect(overlap(amount, opening)).toBe(false);
});

test("room to spend $0 moves off a late drop and off the dip date", () => {
  const days = 30;
  const width = 1440;
  const padX = 48;
  const innerW = width - padX * 2;
  const innerH = 240 - 16 - 18;
  const values = Array.from({ length: days + 1 }, (_, index) => (index < days ? 2500 : -400.50));
  const min = Math.min(50, ...values);
  const max = Math.max(50, ...values);
  const span = max - min;
  const xAt = (index) => padX + (index / days) * innerW;
  const yAt = (value) => 16 + (1 - (value - min) / span) * innerH;
  const samples = [];
  for (let index = 0; index < days; index += 1) {
    const x1 = xAt(index);
    const y1 = yAt(values[index]);
    const x2 = xAt(index + 1);
    const y2 = yAt(values[index + 1]);
    for (let step = 0; step <= 8; step += 1) {
      const t = step / 8;
      samples.push({ x: x1 + (x2 - x1) * t, y: y1 + (y2 - y1) * t });
    }
  }
  const dipX = xAt(days);
  const dipY = yAt(values[days]);
  const preferred = placeRoomLabel({
    narrow: false,
    dipX,
    dipY,
    floorY: yAt(50),
    label: "Room to spend $0",
    lastRiserX: null,
    plotLeft: padX,
    plotRight: width - padX,
    plotTop: 16,
  });
  const date = labelBox({ x: dipX, y: 236, text: "Jan 4, 2027", anchor: "end" });
  const floor = labelBox({ x: width - padX, y: yAt(50) + 14, text: "Floor $50", anchor: "end" });
  const drop = {
    x1: xAt(days - 1),
    y1: yAt(2500),
    x2: dipX,
    y2: dipY,
  };
  const placed = settleRoomLabel({
    placed: preferred,
    text: "Room to spend $0",
    samples,
    segments: [drop],
    obstacles: [date, floor],
    plotTop: 16,
    plotLeft: padX,
    plotRight: width - padX,
    dipX,
    dipY,
  });
  const lines = placed.lines || ["Room to spend $0"];
  const box = labelBox({
    x: placed.x,
    y: placed.y,
    text: lines[0],
    anchor: placed.anchor,
    fontSize: placed.fontSize || 12,
  });
  expect(lines.join(" ")).toBe("Room to spend $0");
  expect(overlap(box, date)).toBe(false);
  expect(overlap(box, floor)).toBe(false);
  expect(segmentHitsBox(drop.x1, drop.y1, drop.x2, drop.y2, box)).toBe(false);
});
