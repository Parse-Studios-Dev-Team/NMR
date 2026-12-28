import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { SWRConfig } from "swr";
import { http, HttpResponse } from "msw";
import { AuthProvider } from "../auth/AuthContext.jsx";
import AppShell from "../components/AppShell.jsx";
import { server } from "../test/server.js";
import { topics } from "../notebook/topics.js";
import NotebookPage from "./NotebookPage.jsx";

function renderNotebook(role, path = "/notebook") {
  server.use(
    http.get("/api/auth/me", () =>
      HttpResponse.json({
        id: 1,
        username: role,
        email: `${role}@example.com`,
        role,
        is_active: true,
        created_at: "2026-09-02T00:00:00Z",
      }),
    ),
  );
  localStorage.setItem("accessToken", "test-token");
  return render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <AuthProvider>
        <MemoryRouter initialEntries={[path]}>
          <Routes>
            <Route element={<AppShell />}>
              <Route path="/" element={<div>Home body</div>} />
              <Route path="/notebook" element={<NotebookPage />} />
              <Route path="/notebook/:slug" element={<NotebookPage />} />
            </Route>
          </Routes>
        </MemoryRouter>
      </AuthProvider>
    </SWRConfig>,
  );
}

test("viewer is sent home from the notebook", async () => {
  renderNotebook("viewer");
  expect(await screen.findByText("Home body")).toBeInTheDocument();
  expect(screen.queryByRole("heading", { name: /notebook/i })).not.toBeInTheDocument();
});

test("arch can open the rag notebook topic", async () => {
  const user = userEvent.setup();
  renderNotebook("arch");
  expect(await screen.findByRole("heading", { name: /notebook/i })).toBeInTheDocument();
  expect(screen.getByText(/balance engine/i)).toBeInTheDocument();
  await user.click(screen.getByRole("link", { name: /offline full rag/i }));
  expect(await screen.findByRole("heading", { name: /offline full rag/i })).toBeInTheDocument();
  expect(screen.getAllByText(/retrieve then generate/i).length).toBeGreaterThan(0);
  expect(screen.getAllByText(/citation/i).length).toBeGreaterThan(0);
  expect(screen.queryByText(/qwen/i)).not.toBeInTheDocument();
});

test("mcp topic shows the how-it-fits-together diagram above existing prose", async () => {
  renderNotebook("arch", "/notebook/mcp");
  expect(await screen.findByRole("heading", { name: /^mcp$/i })).toBeInTheDocument();

  expect(document.querySelector(".nmr-ink-cards")).toBeTruthy();
  const diagram = screen.getByTestId("topic-architecture-diagram");
  expect(diagram).toHaveTextContent("How it fits together");
  expect(screen.getByTestId("diagram-flow-Agent")).toHaveClass("nmr-diagram-box");
  expect(diagram).toHaveTextContent("Agent");
  expect(diagram).toHaveTextContent("asks for numbers & actions");
  expect(diagram).toHaveTextContent("MCP server");
  expect(diagram).toHaveTextContent("16 tools only · thin wrapper");
  expect(diagram).toHaveTextContent("HTTP API");
  expect(diagram).toHaveTextContent("same routes the app already uses");
  expect(diagram).toHaveTextContent("The books");
  expect(diagram).toHaveTextContent("one balance · source of truth");
  expect(diagram).toHaveTextContent(
    "If MCP and HTTP disagree → HTTP wins. MCP never invents a second balance.",
  );
  expect(diagram).toHaveTextContent("get_snapshot.upcoming");
  expect(diagram).toHaveTextContent("GET /api/projection");
  expect(diagram).toHaveTextContent("Books answer — MCP just relays");
  expect(diagram).toHaveTextContent("GET /api/accounts/{id}/balance");
  expect(diagram).toHaveTextContent("Same number the UI shows");
  expect(diagram).toHaveTextContent("confirm-gated");
  expect(diagram).toHaveTextContent("is_automation ≠ human role");
  expect(diagram).toHaveTextContent("no Plaid tools in MCP");
  expect(diagram).toHaveTextContent(
    "Why: V1 grew a 50-tool catalog that invented numbers. V2 MCP only copies HTTP.",
  );

  const whyHeading = screen.getByText("Why this arch");
  expect(screen.getByText("How it works")).toBeInTheDocument();
  expect(screen.getByText("Invariants")).toBeInTheDocument();
  expect(screen.getByText("V1 grew a 50-tool catalog that invented numbers. V2 MCP copies HTTP.")).toBeInTheDocument();
  expect(screen.getByText("If MCP disagrees with HTTP, MCP is wrong.")).toBeInTheDocument();
  expect(diagram.compareDocumentPosition(whyHeading) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
});

test.each(topics.filter((topic) => topic.slug !== "mcp"))(
  "$slug topic shows the how-it-fits-together diagram above existing prose",
  async ({ slug, title }) => {
    renderNotebook("arch", `/notebook/${slug}`);
    expect(await screen.findByRole("heading", { name: title })).toBeInTheDocument();

    expect(document.querySelector(".nmr-ink-cards")).toBeTruthy();
    const diagram = screen.getByTestId("topic-architecture-diagram");
    expect(diagram.querySelector(".nmr-diagram-box")).toBeTruthy();
    expect(diagram).toHaveTextContent("How it fits together");
    expect(diagram).toHaveTextContent("Two example calls");
    expect(diagram).toHaveTextContent("Guardrails");

    const whyHeading = screen.getByText("Why this arch");
    expect(screen.getByText("How it works")).toBeInTheDocument();
    expect(screen.getByText("Invariants")).toBeInTheDocument();
    expect(diagram.compareDocumentPosition(whyHeading) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  },
);
