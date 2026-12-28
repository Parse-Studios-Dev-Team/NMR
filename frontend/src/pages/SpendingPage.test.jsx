import { render, screen } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { MemoryRouter } from "react-router-dom";
import { SWRConfig } from "swr";
import { server } from "../test/server.js";
import SpendingPage from "./SpendingPage.jsx";

test("where it went totals match the mix and skip future planned rows", async () => {
  vi.useFakeTimers({ toFake: ["Date"], now: new Date(2030, 0, 15, 12, 0, 0) });
  sessionStorage.setItem("nmr.selectedMonth", "2030-02");
  try {
    server.use(
      http.get("/api/accounts", () =>
        HttpResponse.json({
          accounts: [{ id: 1, name: "Checking", type: "checking", active: true }],
        }),
      ),
      http.get("/api/envelopes", ({ request }) => {
        const month = new URL(request.url).searchParams.get("month");
        if (month === "2030-01") {
          return HttpResponse.json({
            envelopes: [
              {
                category: "Rent",
                spent: "-40.00",
                activity: [
                  { payee: "Fictional Flats", occurred_on: "2030-01-02", amount: "-40.00", status: "cleared" },
                  { payee: "Fictional Flats", occurred_on: "2030-01-28", amount: "-123.45", status: "planned" },
                ],
              },
            ],
            income_activity: [],
          });
        }
        return HttpResponse.json({
          envelopes: [
            {
              category: "Rent",
              spent: "-163.45",
              activity: [
                { payee: "Fictional Flats", occurred_on: "2030-01-02", amount: "-40.00", status: "cleared" },
                { payee: "Fictional Flats", occurred_on: "2030-02-20", amount: "-123.45", status: "planned" },
              ],
            },
            {
              category: "Groceries",
              spent: "-10.00",
              activity: [
                { payee: "Corner Market", occurred_on: "2030-01-08", amount: "-10.00", status: "planned", processing: true },
              ],
            },
          ],
          income_activity: [
            { payee: "Sample Payroll", amount: "1750.00", status: "cleared", occurred_on: "2030-01-02" },
            { payee: "Sample Refund", amount: "25.00", status: "cleared", occurred_on: "2030-01-08" },
            { payee: "Sample Payroll", amount: "1750.00", status: "planned", occurred_on: "2030-02-20" },
          ],
        });
      }),
    );

    render(
      <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
        <MemoryRouter>
          <SpendingPage />
        </MemoryRouter>
      </SWRConfig>,
    );

    expect(await screen.findByText("Where it went · February")).toBeInTheDocument();
    expect(screen.getByText("+$1,775.00")).toBeInTheDocument();
    expect(screen.getAllByText("$50.00").length).toBeGreaterThan(0);
    expect(screen.getByText("+$1,725.00")).toBeInTheDocument();
    expect(screen.queryByText(/first 100 ledger rows/i)).not.toBeInTheDocument();
    expect(screen.getByText("$40.00")).toBeInTheDocument();
    expect(screen.getByText("$10.00")).toBeInTheDocument();
    expect(screen.queryByText("$163.45")).not.toBeInTheDocument();
    expect(screen.getByTestId("compared-last-month")).toHaveTextContent("January spending in envelopes was $40.00");
    expect(screen.queryByText(/\$3,500/)).not.toBeInTheDocument();
  } finally {
    vi.useRealTimers();
  }
});
