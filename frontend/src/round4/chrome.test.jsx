import { render, screen } from "@testing-library/react";
import { RunwayChart, runwayDateLabels, StatusTag } from "./chrome.jsx";

test("runway chart keeps a dollar scale, the dip amount, and the legend", () => {
  render(
    <RunwayChart
      points={[
        { date: "2030-06-07", projected: "40.00" },
        { date: "2030-06-14", projected: "220.00" },
        { date: "2030-06-24", projected: "-240.50" },
        { date: "2030-06-28", projected: "400.00" },
        { date: "2030-06-29", projected: "2500.00" },
        { date: "2030-07-03", projected: "-110.25" },
      ]}
      floor={125}
      today="2030-06-07"
      paydayDates={["2030-06-14", "2030-06-28"]}
      lowDate="2030-06-24"
    />,
  );

  expect(screen.getByRole("img", { name: "Runway" })).toBeInTheDocument();
  expect(screen.getByText("-$240.50")).toBeInTheDocument();
  expect(screen.getByText("-$110.25")).toBeInTheDocument();
  const legend = screen.getByTestId("chart-legend");
  expect(legend).toHaveTextContent("Dashed = planned");
  expect(legend).toHaveTextContent("Floor $125.00");
  expect(legend).toHaveTextContent("Payday");
  expect(legend).toHaveTextContent("Dip");
});

function yearPoints() {
  const points = [];
  const start = new Date(Date.UTC(2030, 0, 15));
  for (let offset = 0; offset < 366; offset += 1) {
    const date = new Date(start);
    date.setUTCDate(start.getUTCDate() + offset);
    const iso = date.toISOString().slice(0, 10);
    const projected = iso === "2030-07-15" ? "-40.00" : "400.00";
    points.push({ date: iso, projected });
  }
  return points;
}

function labelGaps(compact) {
  const points = yearPoints();
  const labels = runwayDateLabels(points, {
    today: "2030-01-15",
    lowDate: "2030-07-15",
    paydayDates: ["2030-01-29", "2030-02-12", "2030-07-15"],
    compact,
  });
  const xs = labels.map((label) => {
    const span = 720 - 58 - 16;
    return 58 + (label.index / (points.length - 1)) * span;
  });
  const gaps = xs.slice(1).map((x, index) => x - xs[index]);
  return { labels, gaps, min: Math.min(...gaps) };
}

test("a one year runway keeps date labels from colliding on a wide and a narrow chart", () => {
  const wide = labelGaps(false);
  const narrow = labelGaps(true);
  expect(wide.min).toBeGreaterThanOrEqual(56);
  expect(narrow.min).toBeGreaterThanOrEqual(84);
  expect(wide.labels.some((label) => label.point.date === "2030-07-15")).toBe(true);
  expect(narrow.labels.some((label) => label.point.date === "2030-07-15")).toBe(true);
  expect(wide.labels.length).toBeGreaterThan(4);
  expect(narrow.labels.length).toBeLessThan(wide.labels.length);

  const points = yearPoints();
  const { container, rerender } = render(
    <RunwayChart points={points} floor={125} today="2030-01-15" lowDate="2030-07-15" compact={false} />,
  );
  expect(container.querySelector("[data-testid='runway-dip']")).toBeTruthy();
  expect(screen.getByText("-$40.00")).toBeInTheDocument();
  const wideLabels = [...container.querySelectorAll("[data-testid='runway-date-label']")];
  expect(wideLabels[0]).toHaveTextContent("Today");
  expect(wideLabels[0]).toHaveAttribute("data-date", "2030-01-15");
  rerender(<RunwayChart points={points} floor={125} today="2030-01-15" lowDate="2030-07-15" compact />);
  const nodes = [...container.querySelectorAll("[data-testid='runway-date-label']")];
  expect(nodes[0]).toHaveTextContent("Today");
  expect(nodes[0]).toHaveAttribute("data-date", "2030-01-15");
  const xs = nodes.map((node) => Number(node.getAttribute("x"))).sort((left, right) => left - right);
  xs.slice(1).forEach((x, index) => {
    expect(x - xs[index]).toBeGreaterThanOrEqual(84);
  });
});

test("a stored absurd balance does not hang the chart", () => {
  render(
    <RunwayChart
      points={[
        { date: "2030-01-01", projected: "0.00" },
        { date: "2030-01-02", projected: "99999999999.99" },
      ]}
      today="2030-01-01"
    />,
  );
  expect(screen.getByTestId("runway-chart")).toBeInTheDocument();
});

test("planned stays an outline and overdrawn risk is filled", () => {
  const { rerender } = render(<StatusTag kind="planned" />);
  const planned = screen.getByText(/planned/i);
  expect(planned).toHaveAttribute("data-variant", "planned");
  rerender(<StatusTag kind="overdrawn" />);
  const risk = screen.getByText(/overdrawn risk/i);
  expect(risk).toHaveAttribute("data-variant", "overdrawn");
});

test("future month chart labels the first X-axis tick with its actual start date, not Today", () => {
  const { container } = render(
    <RunwayChart
      points={[
        { date: "2027-01-01", projected: "1200.00" },
        { date: "2027-01-15", projected: "900.00" },
        { date: "2027-01-31", projected: "1500.00" },
      ]}
      floor={500}
      today="2026-12-20"
      paydayDates={["2027-01-15"]}
    />,
  );
  const labels = [...container.querySelectorAll("[data-testid='runway-date-label']")];
  expect(labels[0]).toHaveAttribute("data-date", "2027-01-01");
  expect(labels[0]).toHaveTextContent("Jan 1");
  expect(labels.map((node) => node.textContent)).not.toContain("Today");
});
