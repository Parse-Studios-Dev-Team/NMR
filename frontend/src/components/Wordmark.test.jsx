import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { ThemeModeProvider } from "../ThemeModeContext.jsx";
import Wordmark from "./Wordmark.jsx";

test("wordmark is the traced svg with no css strikethrough", () => {
  render(
    <MemoryRouter>
      <Wordmark />
    </MemoryRouter>,
  );

  const mark = screen.getByRole("img", { name: /no more regret/i });
  expect(mark).toHaveAttribute("src", "/nmr-logo.svg");
  const link = screen.getByRole("link", { name: /no more regret/i });
  expect(link).toHaveClass("nmr-wordmark");
  expect(link).toHaveStyle({ textDecoration: "none", fontStyle: "normal" });
  expect(link).not.toHaveStyle({ textDecoration: "line-through" });
  expect(mark).not.toHaveStyle({ textDecoration: "line-through" });
});

test("forever summer stays light-only and keeps the navy lockup even if dark was stored", () => {
  localStorage.setItem("nmr-theme:look", "dark");
  render(
    <MemoryRouter>
      <ThemeModeProvider>
        <Wordmark />
      </ThemeModeProvider>
    </MemoryRouter>,
  );
  expect(document.documentElement).toHaveAttribute("data-theme", "light");
  expect(document.documentElement).toHaveAttribute("data-mood", "day");
  expect(screen.getByRole("img", { name: /no more regret/i })).toHaveAttribute("src", "/nmr-logo.svg");
});
