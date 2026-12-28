import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { SWRConfig } from "swr";
import { http, HttpResponse } from "msw";
import { server } from "../test/server.js";
import LocalImportPanel from "./LocalImportPanel.jsx";
import { RunwayProvider } from "./RunwayContext.jsx";

function renderPanel(props = {}) {
  return render(
    <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
      <MemoryRouter>
        <RunwayProvider>
          <LocalImportPanel {...props} />
        </RunwayProvider>
      </MemoryRouter>
    </SWRConfig>,
  );
}

function makeCsv(count) {
  const lines = ["Date,Description,Amount"];
  for (let i = 1; i <= count; i += 1) {
    const day = String(((i - 1) % 28) + 1).padStart(2, "0");
    lines.push(`2026-12-${day},Merchant ${i},-${(10 + i * 0.01).toFixed(2)}`);
  }
  return lines.join("\n");
}

test("chunks imports of >100 rows into sequential <=100-entry POST /api/ledger/batch calls and sums created counts", async () => {
  const batches = [];
  server.use(
    http.get("/api/accounts", () =>
      HttpResponse.json({
        accounts: [{ id: 1, name: "Personal Checking", type: "checking", active: true }],
      }),
    ),
    http.get("/api/ledger", () => HttpResponse.json({ entries: [] })),
    http.post("/api/ledger/batch", async ({ request }) => {
      const body = await request.json();
      batches.push(body);
      if (body.entries.length > 100) {
        return HttpResponse.json({ detail: "Max 100 entries per call" }, { status: 400 });
      }
      return HttpResponse.json({
        created: body.entries.map((entry, idx) => ({ id: batches.length * 1000 + idx, ...entry })),
        existing: [],
        matched_existing: 0,
      });
    }),
  );

  const user = userEvent.setup();
  const onImported = vi.fn();
  renderPanel({ onImported });

  const file = new File([makeCsv(150)], "quarter.csv", { type: "text/csv" });
  const input = await screen.findByLabelText(/choose a local statement file/i);
  await user.upload(input, file);

  expect(await screen.findByText(/^150 new$/i)).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: /add 150 new transactions/i }));

  await waitFor(() => expect(batches).toHaveLength(2));
  expect(batches[0].entries).toHaveLength(100);
  expect(batches[1].entries).toHaveLength(50);
  expect(batches[0].account_id).toBe(1);
  expect(batches[1].account_id).toBe(1);
  expect(batches[0].import_key).toBe(batches[1].import_key);
  expect(await screen.findByRole("button", { name: /imported 150/i })).toBeDisabled();
  expect(onImported).toHaveBeenCalledWith(150);
});

test("surfaces partial-failure progress when a later batch chunk fails after an earlier chunk succeeded", async () => {
  let callIndex = 0;
  server.use(
    http.get("/api/accounts", () =>
      HttpResponse.json({
        accounts: [{ id: 1, name: "Personal Checking", type: "checking", active: true }],
      }),
    ),
    http.get("/api/ledger", () => HttpResponse.json({ entries: [] })),
    http.post("/api/ledger/batch", async ({ request }) => {
      callIndex += 1;
      const body = await request.json();
      if (callIndex === 1) {
        return HttpResponse.json({
          created: body.entries.map((entry, idx) => ({ id: idx + 1, ...entry })),
          existing: [],
          matched_existing: 0,
        });
      }
      return HttpResponse.json({ detail: "Batch write interrupted" }, { status: 400 });
    }),
  );

  const user = userEvent.setup();
  renderPanel();

  const file = new File([makeCsv(150)], "quarter.csv", { type: "text/csv" });
  const input = await screen.findByLabelText(/choose a local statement file/i);
  await user.upload(input, file);

  await user.click(await screen.findByRole("button", { name: /add 150 new transactions/i }));

  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent(/100/);
  expect(alert).toHaveTextContent(/batch write interrupted/i);
  expect(callIndex).toBe(2);
});

test("rejects unsupported file extensions without calling the batch endpoint", async () => {
  let batchCalls = 0;
  server.use(
    http.get("/api/accounts", () =>
      HttpResponse.json({
        accounts: [{ id: 1, name: "Personal Checking", type: "checking", active: true }],
      }),
    ),
    http.post("/api/ledger/batch", () => {
      batchCalls += 1;
      return HttpResponse.json({ created: [] });
    }),
  );

  const user = userEvent.setup({ applyAccept: false });
  renderPanel();

  const badFile = new File(["%PDF-1.4"], "statement.pdf", { type: "application/pdf" });
  const input = await screen.findByLabelText(/choose a local statement file/i);
  await user.upload(input, badFile);

  expect(await screen.findByRole("alert")).toHaveTextContent(/CSV, OFX or QFX/i);
  expect(batchCalls).toBe(0);
});

test("parses OFX file, flags existing duplicates, and commits only fresh rows", async () => {
  const batches = [];
  server.use(
    http.get("/api/accounts", () =>
      HttpResponse.json({
        accounts: [{ id: 1, name: "Personal Checking", type: "checking", active: true }],
      }),
    ),
    http.get("/api/ledger", () =>
      HttpResponse.json({
        entries: [
          {
            id: 1,
            occurred_on: "2026-12-20",
            posted_on: "2026-12-20",
            payee: "Corner Market",
            amount: "-42.10",
            status: "cleared",
            source: "import",
          },
        ],
      }),
    ),
    http.post("/api/ledger/batch", async ({ request }) => {
      const body = await request.json();
      batches.push(body);
      return HttpResponse.json({ created: body.entries, existing: [], matched_existing: 0 });
    }),
  );

  const ofx = `<OFX><BANKTRANLIST>
<STMTTRN><DTPOSTED>20261220<TRNAMT>-42.10<FITID>f1<NAME>CORNER MARKET</STMTTRN>
<STMTTRN><DTPOSTED>20261221<TRNAMT>-19.99<FITID>f2<NAME>STREAM BOX</STMTTRN>
</BANKTRANLIST></OFX>`;

  const user = userEvent.setup();
  renderPanel();

  const file = new File([ofx], "checking.ofx", { type: "application/x-ofx" });
  await user.upload(await screen.findByLabelText(/choose a local statement file/i), file);

  expect(await screen.findByText(/^1 new$/i)).toBeInTheDocument();
  expect(screen.getByText(/1 already imported/i)).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: /add 1 new transaction/i }));

  await waitFor(() => expect(batches).toHaveLength(1));
  expect(batches[0].entries).toHaveLength(1);
  expect(batches[0].entries[0]).toMatchObject({ client_id: "f2", payee: "STREAM BOX", amount: "-19.99" });
});
