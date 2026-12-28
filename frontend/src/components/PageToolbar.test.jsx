import { render, screen } from "@testing-library/react";
import { ThemeProvider } from "@mui/material";
import theme from "../theme.js";
import PageToolbar, { ToolbarButton } from "./PageToolbar.jsx";

test("toolbar sits title left and signed action buttons right", () => {
  render(
    <ThemeProvider theme={theme}>
      <PageToolbar
        title="Accounts"
        actions={
          <>
            <ToolbarButton variant="paper">Category rules</ToolbarButton>
            <ToolbarButton variant="outline">Record statement</ToolbarButton>
            <ToolbarButton variant="primary">New account</ToolbarButton>
          </>
        }
      />
    </ThemeProvider>,
  );

  expect(screen.getByRole("heading", { name: "Accounts" })).toBeInTheDocument();
  const primary = screen.getByRole("button", { name: "New account" });
  const outline = screen.getByRole("button", { name: "Record statement" });
  const paper = screen.getByRole("button", { name: "Category rules" });
  expect(primary).toHaveStyle({
    backgroundColor: "var(--nmr-btn-bg)",
    height: "34px",
    fontWeight: "600",
    borderRadius: "10px",
  });
  expect(outline).toHaveStyle({
    backgroundColor: "rgb(255, 255, 255)",
    color: "var(--nmr-ink)",
    height: "34px",
    borderRadius: "10px",
  });
  expect(paper).toHaveStyle({
    backgroundColor: "rgba(0, 0, 0, 0)",
    color: "var(--nmr-ink)",
    borderBottom: "1px solid rgb(0, 9, 43)",
  });
  expect(screen.getByRole("heading", { name: "Accounts" })).toHaveClass("nmr-page-title");
});
