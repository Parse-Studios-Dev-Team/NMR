/** Smooth SVG path through chart points (Catmull-Rom → cubic bezier). */
export function smoothCurvePath(getX, getY, count, tension = 0.5) {
  if (count <= 0) {
    return "";
  }
  if (count === 1) {
    return `M ${getX(0)} ${getY(0)}`;
  }
  if (count === 2) {
    return `M ${getX(0)} ${getY(0)} L ${getX(1)} ${getY(1)}`;
  }

  let path = `M ${getX(0)} ${getY(0)}`;
  for (let index = 0; index < count - 1; index += 1) {
    const previousIndex = index === 0 ? index : index - 1;
    const nextIndex = index + 1;
    const afterNextIndex = nextIndex + 1 >= count ? nextIndex : nextIndex + 1;

    const x0 = getX(previousIndex);
    const y0 = getY(previousIndex);
    const x1 = getX(index);
    const y1 = getY(index);
    const x2 = getX(nextIndex);
    const y2 = getY(nextIndex);
    const x3 = getX(afterNextIndex);
    const y3 = getY(afterNextIndex);

    const lo = Math.min(y1, y2);
    const hi = Math.max(y1, y2);
    const cp1x = x1 + ((x2 - x0) / 6) * tension;
    const cp1y = Math.min(hi, Math.max(lo, y1 + ((y2 - y0) / 6) * tension));
    const cp2x = x2 - ((x3 - x1) / 6) * tension;
    const cp2y = Math.min(hi, Math.max(lo, y2 - ((y3 - y1) / 6) * tension));

    path += ` C ${cp1x} ${cp1y}, ${cp2x} ${cp2y}, ${x2} ${y2}`;
  }
  return path;
}

export function smoothBandPath(getX, getTopY, getBottomY, count, tension = 0.5) {
  const top = smoothCurvePath(getX, getTopY, count, tension);
  if (!top) {
    return "";
  }
  const bottom = smoothCurvePath(
    (index) => getX(count - 1 - index),
    (index) => getBottomY(count - 1 - index),
    count,
    tension,
  );
  return `${top} ${bottom.replace(/^M /, "L ")} Z`;
}

export function roomFillPath(balancePath, floorCorners) {
  if (!balancePath || !floorCorners || floorCorners.length < 2) {
    return "";
  }
  const back = floorCorners
    .slice()
    .reverse()
    .map(([x, y]) => `L ${x} ${y}`)
    .join(" ");
  return `${balancePath} ${back} Z`;
}

export function smoothAreaPath(getX, getY, count, plotBottom, tension = 0.5) {
  const line = smoothCurvePath(getX, getY, count, tension);
  if (!line) {
    return "";
  }
  return `${line} L ${getX(count - 1)} ${plotBottom} L ${getX(0)} ${plotBottom} Z`;
}
