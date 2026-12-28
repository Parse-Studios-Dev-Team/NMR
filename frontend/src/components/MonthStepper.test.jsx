import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { ThemeProvider } from "@mui/material";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import theme from "../theme.js";
import MonthStepper from "./MonthStepper.jsx";

const themeCss = readFileSync(
  join(dirname(fileURLToPath(import.meta.url)), "../theme.css"),
  "utf8",
);

function renderStepper(month = "2026-09", onChange = vi.fn(), minMonth) {
  const style = document.createElement("style");
  style.setAttribute("data-testid", "theme-css");
  style.textContent = themeCss;
  document.head.appendChild(style);
  render(
    <ThemeProvider theme={theme}>
      <div style={{ width: 320 }}>
        <MonthStepper month={month} onChange={onChange} minMonth={minMonth} />
      </div>
    </ThemeProvider>,
  );
  return onChange;
}

test("month stepper steps and keeps 40px chevron hit targets", async () => {
  const onChange = renderStepper();
  const user = userEvent.setup();

  const prev = screen.getByRole("button", { name: "Previous month" });
  const next = screen.getByRole("button", { name: "Next month" });
  const label = screen.getByTestId("budget-month");

  expect(label).toHaveTextContent("September 2026");
  expect(label).toHaveClass("nmr-month-stepper__label");
  expect(label).toHaveAttribute("title", "September 2026");
  expect(prev).toHaveClass("nmr-month-chevron");
  expect(next).toHaveClass("nmr-month-chevron");
  expect(getComputedStyle(prev).minWidth).toBe("40px");
  expect(getComputedStyle(next).minWidth).toBe("40px");
  expect(getComputedStyle(prev).minHeight).toBe("40px");
  expect(getComputedStyle(prev).flexShrink).toBe("0");
  expect(["0", "0px"]).toContain(getComputedStyle(label).minWidth);
  expect(getComputedStyle(label).overflow).toBe("hidden");
  expect(getComputedStyle(label).textOverflow).toBe("ellipsis");

  await user.click(next);
  expect(onChange).toHaveBeenCalledWith("2026-10");
  await user.click(prev);
  expect(onChange).toHaveBeenCalledWith("2026-08");
});

test("previous month is disabled at the first ledger month", async () => {
  const onChange = renderStepper("2025-01", vi.fn(), "2025-01");
  const user = userEvent.setup();

  const prev = screen.getByRole("button", { name: "Previous month" });
  expect(prev).toBeDisabled();
  await user.click(prev);
  expect(onChange).not.toHaveBeenCalled();
});

test("month label stays Rubik 18 under MUI body text", () => {
  renderStepper();

  const label = screen.getByTestId("budget-month");
  const prev = screen.getByRole("button", { name: "Previous month" });

  expect(label.tagName).not.toBe("P");
  expect(getComputedStyle(label).fontSize).toBe("18px");
  expect(getComputedStyle(label).lineHeight).toBe("24px");
  expect(getComputedStyle(prev).width).toBe("48px");
  expect(getComputedStyle(prev).height).toBe("48px");
  expect(screen.getByTestId("caret-left-icon")).toBeInTheDocument();
  expect(screen.getByTestId("caret-right-icon")).toBeInTheDocument();
});
