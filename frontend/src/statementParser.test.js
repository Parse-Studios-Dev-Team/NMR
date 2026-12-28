import { markDuplicates, parseStatementFile } from "./statementParser.js";

test("parses CSV statement files with signed amounts, debit/credit columns, and date formats", () => {
  const csv = [
    "Date,Description,Amount",
    '12/21/2026,"CORNER MARKET #14",-86.24',
    "2026-12-20,DIRECT DEPOSIT PAYROLL,2450.00",
    "12/19/2026,ELECTRIC CO,($142.18)",
  ].join("\n");

  const result = parseStatementFile("checking.csv", csv);
  expect(result.format).toBe("CSV");
  expect(result.rows).toHaveLength(3);
  expect(result.rows[0]).toMatchObject({
    occurred_on: "2026-12-21",
    payee: "CORNER MARKET #14",
    amount: "-86.24",
  });
  expect(result.rows[1]).toMatchObject({
    occurred_on: "2026-12-20",
    payee: "DIRECT DEPOSIT PAYROLL",
    amount: "2450.00",
  });
  expect(result.rows[2]).toMatchObject({
    occurred_on: "2026-12-19",
    payee: "ELECTRIC CO",
    amount: "-142.18",
  });
});

test("parses OFX and QFX statement files in SGML or XML format", () => {
  const ofx = `
OFXHEADER:100
<OFX>
<BANKMSGSRSV1>
<STMTTRNRS>
<STMTRS>
<BANKTRANLIST>
<STMTTRN>
<TRNTYPE>DEBIT
<DTPOSTED>20261221120000
<TRNAMT>-42.60
<FITID>2026122101
<NAME>CHARGE POINT
<MEMO>EV Station
</STMTTRN>
<STMTTRN>
<TRNTYPE>CREDIT
<DTPOSTED>20261220
<TRNAMT>3.61
<FITID>2026122001
<NAME>INTEREST PAID
</STMTTRN>
</BANKTRANLIST>
</STMTRS>
</STMTTRNRS>
</BANKMSGSRSV1>
</OFX>`;

  const parsed = parseStatementFile("savings.ofx", ofx);
  expect(parsed.format).toBe("OFX");
  expect(parsed.rows).toHaveLength(2);
  expect(parsed.rows[0]).toMatchObject({
    client_id: "2026122101",
    occurred_on: "2026-12-21",
    posted_on: "2026-12-21",
    payee: "CHARGE POINT",
    amount: "-42.60",
    memo: "EV Station",
  });
  expect(parsed.rows[1]).toMatchObject({
    client_id: "2026122001",
    occurred_on: "2026-12-20",
    payee: "INTEREST PAID",
    amount: "3.61",
  });

  const qfx = parseStatementFile("card.qfx", ofx);
  expect(qfx.format).toBe("QFX");
  expect(qfx.rows).toHaveLength(2);
});

test("rejects unsupported file extensions with a clear error", () => {
  expect(() => parseStatementFile("statement.pdf", "pdf bytes")).toThrow(/CSV, OFX or QFX/i);
});

test("markDuplicates flags rows matching existing ledger entries by normalized payee, date, and amount", () => {
  const incoming = [
    { client_id: "c1", occurred_on: "2026-12-21", posted_on: "2026-12-21", payee: "CORNER MARKET #14", amount: "-86.24" },
    { client_id: "c2", occurred_on: "2026-12-21", posted_on: "2026-12-21", payee: "HARDWARE STORE", amount: "-18.35" },
  ];
  const existing = [
    { id: 10, occurred_on: "2026-12-21", posted_on: "2026-12-21", payee: "Corner Market 14", amount: "-86.24", status: "cleared", source: "import" },
  ];
  const marked = markDuplicates(incoming, existing);
  expect(marked[0].duplicate).toBe(true);
  expect(marked[1].duplicate).toBe(false);
});
