import { render, screen } from "@testing-library/react";
import { SWRConfig } from "swr";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { http, HttpResponse } from "msw";
import PulsePage from "./pages/PulsePage.jsx";
import LedgerPage from "./pages/LedgerPage.jsx";
import CashFlowPage from "./pages/CashFlowPage.jsx";
import BillsPage from "./pages/BillsPage.jsx";
import { server } from "./test/server.js";

const ABSURD = "99999999999.99";

function renderAt(path, element) {
  return render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path={path} element={element} />
        </Routes>
      </MemoryRouter>
    </SWRConfig>,
  );
}

test("runway, register, cash flow, and bills safely render extreme stored amounts", async () => {
  server.use(
    http.get("/api/accounts", () =>
      HttpResponse.json({
        accounts: [{ id: 1, name: "Checking", type: "checking", active: true }],
      }),
    ),
    http.get("/api/accounts/1/balance", () =>
      HttpResponse.json({ available: ABSURD, posted: ABSURD, projected: ABSURD }),
    ),
    http.get("/api/ledger", () =>
      HttpResponse.json({
        entries: [
          {
            id: 1,
            payee: "Absurd stored row",
            amount: ABSURD,
            occurred_on: "2030-01-02",
            posted_on: "2030-01-02",
            status: "cleared",
          },
        ],
        limit: 50,
        capped: false,
      }),
    ),
    http.get("/api/projection", () =>
      HttpResponse.json({
        points: [
          { date: "2030-01-01", projected: ABSURD },
          { date: "2030-01-15", projected: ABSURD },
        ],
        upcoming: [],
        projected_occurrences: [],
        history: [],
        overdue: [],
        summary: { opening: ABSURD, opening_on: "2029-12-31", low_point: { date: "2030-01-15", projected: ABSURD } },
      }),
    ),
    http.get("/api/runway", () =>
      HttpResponse.json({
        cash_floor: "100.00",
        payday: { next_dip: { date: "2030-02-03", projected: ABSURD } },
      }),
    ),
    http.get("/api/scheduled", () =>
      HttpResponse.json({
        scheduled: [{ id: 1, payee: "Absurd stored template", amount: ABSURD, active: true }],
      }),
    ),
  );

  renderAt("/", <PulsePage />);
  expect(await screen.findByTestId("safe-hero")).toHaveTextContent("$99,999,998,999.99");

  renderAt("/ledger", <LedgerPage />);
  expect(await screen.findByText("Absurd stored row")).toBeInTheDocument();

  renderAt("/cash-flow", <CashFlowPage />);
  expect(await screen.findByTestId("cash-flow-page")).toHaveTextContent(/cash flow horizon/i);

  renderAt("/bills", <BillsPage />);
  expect(await screen.findByTestId("bills-page")).toHaveTextContent(/scheduled bills/i);
});
