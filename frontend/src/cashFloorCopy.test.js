import { cashFloorLine } from "./cashFloorCopy.js";

test("cash under the floor says below, with the gap as a positive amount", () => {
  const line = cashFloorLine(-668.49, 1000);
  expect(line.below).toBe(true);
  expect(line.label).toBe("Below the cash floor");
  expect(line.amount).toBe("$1,668.49 below");
});

test("cash over the floor says above", () => {
  const line = cashFloorLine(1500, 1000);
  expect(line.below).toBe(false);
  expect(line.label).toBe("Above the cash floor");
  expect(line.amount).toBe("$500.00");
});
