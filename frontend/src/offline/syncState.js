import {
  CTA_SAVE,
  CTA_SAVE_OFFLINE,
  CTA_SYNC,
  CTA_WAIT,
  LAST_SYNCED_PREFIX,
} from "./copy.js";

export const STALE_AFTER_MS = 3 * 24 * 60 * 60 * 1000;

export function localTimeZone() {
  return Intl.DateTimeFormat().resolvedOptions().timeZone;
}

function ageMs(savedAt, now) {
  const then = new Date(savedAt).getTime();
  const clock = now.getTime();
  if (!Number.isFinite(then) || !Number.isFinite(clock)) {
    return 0;
  }
  return Math.max(0, clock - then);
}

export function isStale(savedAt, now = new Date()) {
  if (!savedAt) {
    return false;
  }
  return ageMs(savedAt, now) >= STALE_AFTER_MS;
}

export function formatFriendlyWhen(savedAt, timeZone = localTimeZone()) {
  const date = new Date(savedAt);
  const weekday = date.toLocaleDateString("en-US", { weekday: "short", timeZone });
  const time = date.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit", timeZone });
  return `${weekday} ${time}`;
}

export function formatLastSynced(savedAt, now = new Date(), timeZone = localTimeZone()) {
  if (!savedAt) {
    return null;
  }
  const age = ageMs(savedAt, now);
  const when = age < 60_000 ? "Just now" : formatFriendlyWhen(savedAt, timeZone);
  return `${LAST_SYNCED_PREFIX} · ${when}`;
}

export function staleBannerText(savedAt, now = new Date()) {
  const days = Math.floor(ageMs(savedAt, now) / (24 * 60 * 60 * 1000));
  const unit = days === 1 ? "day" : "days";
  return `Snapshot is ${days} ${unit} old · sync on home wifi for a fresh copy`;
}

export function snapshotView({ online, snapshot, now = new Date(), timeZone = localTimeZone() }) {
  if (!snapshot) {
    return {
      kind: "empty",
      readOnly: !online,
      cta: CTA_SAVE,
      ctaEnabled: Boolean(online),
      lastSyncedLabel: null,
      banner: null,
    };
  }
  const lastSyncedLabel = formatLastSynced(snapshot.savedAt, now, timeZone);
  if (!online) {
    return {
      kind: "offline",
      readOnly: true,
      cta: CTA_WAIT,
      ctaEnabled: false,
      lastSyncedLabel,
      banner: {
        kind: "offline",
        text: `Offline · browsing snapshot from ${formatFriendlyWhen(snapshot.savedAt, timeZone)}`,
      },
    };
  }
  if (isStale(snapshot.savedAt, now)) {
    return {
      kind: "stale",
      readOnly: true,
      cta: CTA_SYNC,
      ctaEnabled: true,
      lastSyncedLabel,
      banner: { kind: "stale", text: staleBannerText(snapshot.savedAt, now) },
    };
  }
  return {
    kind: "live",
    readOnly: false,
    cta: CTA_SAVE_OFFLINE,
    ctaEnabled: true,
    lastSyncedLabel,
    banner: null,
  };
}
