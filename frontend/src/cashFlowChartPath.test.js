import { smoothAreaPath, smoothBandPath, smoothCurvePath } from "./cashFlowChartPath.js";

test("smooth curve uses cubics for three or more points", () => {
  const xs = [0, 50, 100];
  const ys = [100, 20, 80];
  const path = smoothCurvePath((index) => xs[index], (index) => ys[index], xs.length);
  expect(path.startsWith("M 0 100")).toBe(true);
  expect(path).toContain(" C ");
  expect(path.endsWith("100 80")).toBe(true);
});

function pathYs(path) {
  return [...path.matchAll(/-?\d+(?:\.\d+)?/g)].map(Number).filter((_, index) => index % 2 === 1);
}

test("smooth curve does not overshoot a floor hug before a payday spike", () => {
  const xs = [0, 20, 40, 60];
  const ys = [200, 200, 200, 20];
  const path = smoothCurvePath((index) => xs[index], (index) => ys[index], xs.length);
  const sampled = pathYs(path);
  expect(Math.max(...sampled)).toBeLessThanOrEqual(200);
  expect(Math.min(...sampled)).toBeGreaterThanOrEqual(20);
});

test("smooth band sits between scheduled stroke and leftover offset", () => {
  const path = smoothBandPath(
    (index) => [0, 100][index],
    (index) => [40, 10][index],
    (index) => [80, 50][index],
    2,
  );
  expect(path.startsWith("M 0 40")).toBe(true);
  expect(path).toContain("L 100 10");
  expect(path).toContain("L 100 50");
  expect(path.endsWith("Z")).toBe(true);
});

test("smooth area closes to the plot bottom", () => {
  const path = smoothAreaPath(
    (index) => [0, 100][index],
    (index) => [40, 10][index],
    2,
    200,
  );
  expect(path).toBe("M 0 40 L 100 10 L 100 200 L 0 200 Z");
});
