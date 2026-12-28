import { backupSummary, buildDateLabel, databaseLabel, systemSummary, versionLabel } from "./systemStatus.js";

const backup = {
  last_success_id: "20260906T153001Z",
  last_success_at: "2026-09-06T15:30:01Z",
  stale: false,
  replicas: { icloud: "ok" },
  restored_ok: true,
};

const system = {
  version: "9331ab6",
  build_date: "2026-09-06T15:31:00Z",
  database: "ok",
  backup: {
    status: "ok",
    last_success_at: "2026-09-06T15:30:01Z",
  },
};

test("backupSummary uses last success time", () => {
  expect(backupSummary(backup, new Date("2026-09-06T15:30:30Z"), "UTC")).toBe(
    "Last backup · Just now",
  );
});

test("backupSummary when never run", () => {
  expect(backupSummary(null)).toBe("No backup yet");
  expect(backupSummary({})).toBe("No backup yet");
});

test("versionLabel is seven hex digits", () => {
  expect(versionLabel(system)).toBe("Version 9331ab6");
  expect(versionLabel({ version: "<picture>pytest" })).toBe("Version unknown");
  expect(versionLabel(null)).toBe("Version unknown");
});

test("versionLabel shows the release fallback when git sha is unavailable", () => {
  expect(versionLabel({ version: "0.1.0" })).toBe("Version 0.1.0");
  expect(versionLabel({ version: "v0.1.0" })).toBe("Version unknown");
});

test("databaseLabel is a fixed word", () => {
  expect(databaseLabel(system)).toBe("Database ok");
  expect(databaseLabel({ database: "unavailable" })).toBe("Database unavailable");
  expect(databaseLabel({})).toBe("Database unknown");
});

test("buildDateLabel formats the timestamp", () => {
  expect(buildDateLabel(system, "UTC")).toBe("Built Sep 6, 2026");
  expect(buildDateLabel({ build_date: "<div>" }, "UTC")).toBe("Build date unknown");
});

test("systemSummary joins backup and version for the collapsed row", () => {
  expect(systemSummary(system, new Date("2026-09-06T15:30:30Z"), "UTC")).toBe(
    "Last backup · Just now · Version 9331ab6",
  );
});

test("backupSummary alarms when the recorded backup status is stale", () => {
  expect(backupSummary({ status: "stale", last_success_at: null })).toBe("Backup failed");
  expect(
    backupSummary(
      { status: "stale", last_success_at: "2026-09-06T15:30:01Z" },
      new Date("2026-09-06T15:30:30Z"),
      "UTC",
    ),
  ).toBe("Backup stale · Just now");
});

test("systemSummary surfaces a stale backup instead of no backup yet", () => {
  expect(
    systemSummary(
      { ...system, backup: { status: "stale", last_success_at: null } },
      new Date("2026-09-06T15:30:30Z"),
      "UTC",
    ),
  ).toBe("Backup failed · Version 9331ab6");
});
