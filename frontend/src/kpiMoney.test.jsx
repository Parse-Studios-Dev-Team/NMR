import { render } from "@testing-library/react";
import { KpiAmount, splitLeadingCurrency } from "./kpiMoney.jsx";

test("kpi totals split the dollar sign without inserting a space", () => {
  expect(splitLeadingCurrency("$1,482.16")).toEqual({
    sign: "",
    symbol: "$",
    amount: "1,482.16",
  });
  const { container } = render(<KpiAmount value="1482.16" />);
  expect(container.textContent).toBe("$1,482.16");
  expect(container.textContent).not.toMatch(/\$\s/);
  const symbol = container.querySelector(".nmr-kpi-cur");
  expect(symbol.textContent).toBe("$");
  expect(symbol.nextSibling.textContent).toBe("1,482.16");
});

test("negative kpi totals keep the minus outside the dollar sign", () => {
  const { container } = render(<KpiAmount value="-20" />);
  expect(container.textContent).toBe("-$20.00");
  expect(container.textContent).not.toMatch(/\$\s/);
  expect(container.querySelector(".nmr-kpi-cur").textContent).toBe("$");
});
