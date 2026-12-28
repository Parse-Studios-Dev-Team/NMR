import {
  CTA_SAVE,
  CTA_SAVE_OFFLINE,
  CTA_SYNC,
  CTA_WAIT,
} from "./copy.js";
import { STALE_AFTER_MS, formatFriendlyWhen, formatLastSynced, isStale, snapshotView } from "./syncState.js";

const friday = new Date("2026-09-04T20:12:00.000Z");

test("a copy older than three days is stale", () => {
  expect(isStale("2026-09-01T20:12:00.000Z", friday)).toBe(true);
  expect(isStale("2026-09-03T20:12:00.000Z", friday)).toBe(false);
  expect(STALE_AFTER_MS).toBe(3 * 24 * 60 * 60 * 1000);
});

test("last synced is just now or a weekday time", () => {
  expect(formatLastSynced(friday.toISOString(), friday)).toBe("Last synced · Just now");
  expect(formatFriendlyWhen("2026-09-04T20:12:00.000Z")).toMatch(/Fri \d{1,2}:\d{2} [AP]M/);
});

test("friendly stamps use the user local zone not UTC", () => {
  const utcInstant = "2026-09-04T20:12:00.000Z";
  const staleInstant = "2026-09-01T14:04:00.000Z";
  expect(formatFriendlyWhen(utcInstant, "America/New_York")).toBe("Fri 4:12 PM");
  expect(formatFriendlyWhen(staleInstant, "America/New_York")).toBe("Tue 10:04 AM");
  expect(formatFriendlyWhen(utcInstant, "UTC")).toBe("Fri 8:12 PM");
  expect(formatLastSynced(staleInstant, friday, "America/New_York")).toBe(
    "Last synced · Tue 10:04 AM",
  );
});

test("view A live on network uses save snapshot for offline", () => {
  const view = snapshotView({
    online: true,
    snapshot: { savedAt: friday.toISOString() },
    now: friday,
  });
  expect(view.kind).toBe("live");
  expect(view.readOnly).toBe(false);
  expect(view.cta).toBe(CTA_SAVE_OFFLINE);
  expect(view.ctaEnabled).toBe(true);
  expect(view.banner).toBeNull();
  expect(view.lastSyncedLabel).toBe("Last synced · Just now");
});

test("view B offline with a copy disables sync", () => {
  const view = snapshotView({
    online: false,
    snapshot: { savedAt: "2026-09-04T20:12:00.000Z" },
    now: friday,
    timeZone: "America/New_York",
  });
  expect(view.kind).toBe("offline");
  expect(view.readOnly).toBe(true);
  expect(view.cta).toBe(CTA_WAIT);
  expect(view.ctaEnabled).toBe(false);
  expect(view.banner.kind).toBe("offline");
  expect(view.banner.text).toBe("Offline · browsing snapshot from Fri 4:12 PM");
});

test("view C empty never synced uses the filled save snapshot CTA", () => {
  const view = snapshotView({ online: true, snapshot: null, now: friday });
  expect(view.kind).toBe("empty");
  expect(view.readOnly).toBe(false);
  expect(view.cta).toBe(CTA_SAVE);
  expect(view.ctaEnabled).toBe(true);
  expect(view.lastSyncedLabel).toBeNull();
  expect(view.banner).toBeNull();
});

test("view D stale online offers sync now and a coral banner", () => {
  const view = snapshotView({
    online: true,
    snapshot: { savedAt: "2026-09-01T14:04:00.000Z" },
    now: friday,
    timeZone: "America/New_York",
  });
  expect(view.kind).toBe("stale");
  expect(view.readOnly).toBe(true);
  expect(view.cta).toBe(CTA_SYNC);
  expect(view.ctaEnabled).toBe(true);
  expect(view.banner.kind).toBe("stale");
  expect(view.banner.text).toBe("Snapshot is 3 days old · sync on home wifi for a fresh copy");
  expect(view.lastSyncedLabel).toBe("Last synced · Tue 10:04 AM");
});
