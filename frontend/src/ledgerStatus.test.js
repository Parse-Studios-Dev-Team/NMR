import {
  ledgerShowQueryStatus,
  ledgerStatusLabel,
  isProcessing,
  ledgerStatusDotKind,
  ledgerStatusPillKind,
  matchesLedgerShow,
} from "./ledgerStatus.js";

test("cleared is Cleared regardless of occurred_on", () => {
  expect(ledgerStatusLabel({ status: "cleared", occurred_on: "2026-09-26" }, "2026-09-02")).toBe(
    "Cleared",
  );
  expect(isProcessing({ status: "cleared", occurred_on: "2026-08-10" }, "2026-09-02")).toBe(false);
});

test("manual planned on or before today is Planned not Processing", () => {
  expect(
    ledgerStatusLabel(
      { status: "planned", occurred_on: "2026-09-02", source: "manual", posted_on: null },
      "2026-09-02",
    ),
  ).toBe("Planned");
  expect(
    ledgerStatusLabel(
      { status: "planned", occurred_on: "2026-08-10", source: "manual", posted_on: null },
      "2026-09-02",
    ),
  ).toBe("Planned");
  expect(
    isProcessing(
      { status: "planned", occurred_on: "2026-08-10", source: "manual", posted_on: null },
      "2026-09-02",
    ),
  ).toBe(false);
});

test("stale bank processing is flagged Stale and still matches the processing filter", () => {
  const stale = {
    status: "planned",
    occurred_on: "2026-08-01",
    source: "import",
    import_key: "demo-checking-sync",
    posted_on: null,
    stale: true,
  };
  expect(ledgerStatusLabel(stale, "2026-09-02")).toBe("Stale");
  expect(isProcessing(stale, "2026-09-02")).toBe(true);
  expect(matchesLedgerShow(stale, "processing", "2026-09-02")).toBe(true);
  expect(ledgerStatusPillKind(stale, "2026-09-02")).toBe("processing");
});

test("bank import planned without posted_on is Processing", () => {
  const processing = {
    status: "planned",
    occurred_on: "2026-09-02",
    source: "import",
    import_key: "bank-checking-processing",
    posted_on: null,
  };
  expect(ledgerStatusLabel(processing, "2026-09-02")).toBe("Processing");
  expect(isProcessing(processing, "2026-09-02")).toBe(true);
});

test("planned after today is Planned not Processing", () => {
  expect(ledgerStatusLabel({ status: "planned", occurred_on: "2026-09-26" }, "2026-09-02")).toBe(
    "Planned",
  );
  expect(isProcessing({ status: "planned", occurred_on: "2026-09-26" }, "2026-09-02")).toBe(false);
});

test("status dots are only for processing and cleared", () => {
  expect(
    ledgerStatusDotKind(
      {
        status: "planned",
        occurred_on: "2026-08-10",
        source: "import",
        import_key: "bank-checking-processing",
        posted_on: null,
      },
      "2026-09-02",
    ),
  ).toBe("processing");
  expect(ledgerStatusDotKind({ status: "cleared", occurred_on: "2026-08-10" }, "2026-09-02")).toBe(
    "cleared",
  );
  expect(ledgerStatusDotKind({ status: "planned", occurred_on: "2026-09-26" }, "2026-09-02")).toBe(
    null,
  );
});

const manualPlanned = {
  status: "planned",
  occurred_on: "2026-09-02",
  source: "manual",
  posted_on: null,
};

const bankProcessing = {
  status: "planned",
  occurred_on: "2026-09-02",
  source: "import",
  import_key: "bank-checking-processing",
  posted_on: null,
};

const v1ImportPlanned = {
  status: "planned",
  occurred_on: "2026-09-02",
  source: "import",
  import_key: "v1-verizon",
  posted_on: null,
};

const clearedRow = {
  status: "cleared",
  occurred_on: "2026-09-02",
  posted_on: "2026-09-03",
};

test("show planned matches Planned chips and excludes Processing", () => {
  expect(matchesLedgerShow(manualPlanned, "planned", "2026-09-02")).toBe(true);
  expect(matchesLedgerShow(v1ImportPlanned, "planned", "2026-09-02")).toBe(true);
  expect(matchesLedgerShow(bankProcessing, "planned", "2026-09-02")).toBe(false);
  expect(matchesLedgerShow(clearedRow, "planned", "2026-09-02")).toBe(false);
});

test("show processing matches Processing chips only", () => {
  expect(matchesLedgerShow(bankProcessing, "processing", "2026-09-02")).toBe(true);
  expect(matchesLedgerShow(manualPlanned, "processing", "2026-09-02")).toBe(false);
  expect(matchesLedgerShow(v1ImportPlanned, "processing", "2026-09-02")).toBe(false);
  expect(matchesLedgerShow(clearedRow, "processing", "2026-09-02")).toBe(false);
});

test("show all keeps every chip and cleared matches Cleared chips", () => {
  expect(matchesLedgerShow(bankProcessing, "", "2026-09-02")).toBe(true);
  expect(matchesLedgerShow(manualPlanned, "", "2026-09-02")).toBe(true);
  expect(matchesLedgerShow(clearedRow, "cleared", "2026-09-02")).toBe(true);
  expect(matchesLedgerShow(bankProcessing, "cleared", "2026-09-02")).toBe(false);
});

test("planned and processing show filters query the stored planned status", () => {
  expect(matchesLedgerShow(clearedRow, "all", "2026-09-02")).toBe(true);
  expect(matchesLedgerShow(manualPlanned, "all", "2026-09-02")).toBe(true);
  expect(ledgerShowQueryStatus("")).toBe("");
  expect(ledgerShowQueryStatus("all")).toBe("");
  expect(ledgerShowQueryStatus("planned")).toBe("planned");
  expect(ledgerShowQueryStatus("processing")).toBe("planned");
  expect(ledgerShowQueryStatus("cleared")).toBe("cleared");
});

test("status pills cover planned, processing, and cleared", () => {
  expect(ledgerStatusPillKind({ status: "planned", occurred_on: "2026-09-26" }, "2026-09-02")).toBe(
    "planned",
  );
  expect(
    ledgerStatusPillKind(
      {
        status: "planned",
        occurred_on: "2026-08-10",
        source: "import",
        import_key: "bank-checking-processing",
        posted_on: null,
      },
      "2026-09-02",
    ),
  ).toBe("processing");
  expect(ledgerStatusPillKind({ status: "cleared", occurred_on: "2026-08-10" }, "2026-09-02")).toBe(
    "cleared",
  );
});
