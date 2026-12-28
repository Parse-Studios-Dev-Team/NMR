import { render, screen } from "@testing-library/react";
import { ThemeProvider } from "@mui/material";
import { NMR } from "../theme.js";
import { DRAWER_HAIRLINE } from "../components/Drawer.jsx";
import TopicArchitectureDiagram, { accentColor } from "./TopicArchitectureDiagram.jsx";
import { mcpDiagram } from "./diagrams.js";
import theme from "../theme.js";

function renderDiagram(diagram = mcpDiagram) {
  return render(
    <ThemeProvider theme={theme}>
      <TopicArchitectureDiagram diagram={diagram} />
    </ThemeProvider>,
  );
}

test("mcp flow boxes use paper fill, hairline borders, and signed left bars", () => {
  renderDiagram();
  const agent = screen.getByTestId("diagram-flow-Agent");
  expect(agent).toHaveStyle({ backgroundColor: NMR.paper });
  expect(agent).toHaveStyle({ borderTopColor: DRAWER_HAIRLINE });
  expect(agent).toHaveStyle({ borderLeftColor: NMR.pink });
  expect(screen.getByTestId("diagram-flow-MCP server")).toHaveStyle({
    borderLeftColor: NMR.yellow,
  });
  expect(screen.getByTestId("diagram-flow-HTTP API")).toHaveStyle({
    borderLeftColor: NMR.teal,
  });
  // Navy follows the theme ink so it stays visible on dark diagram boxes.
  expect(accentColor("navy")).toBe("var(--nmr-ink)");
});

test("example cards keep numbered steps and signed bottom bars", () => {
  renderDiagram();
  const upcoming = screen.getByTestId("diagram-example-upcoming");
  expect(upcoming).toHaveTextContent("1.");
  expect(upcoming).toHaveTextContent("Agent calls get_snapshot.upcoming");
  expect(screen.getByTestId("diagram-example-bar-upcoming")).toHaveStyle({
    backgroundColor: NMR.teal,
  });
  expect(screen.getByTestId("diagram-example-bar-available")).toHaveStyle({
    backgroundColor: NMR.pink,
  });
});

test("why strip uses a yellow paper banner", () => {
  renderDiagram();
  expect(screen.getByTestId("diagram-why")).toHaveStyle({
    borderColor: NMR.yellow,
  });
});
