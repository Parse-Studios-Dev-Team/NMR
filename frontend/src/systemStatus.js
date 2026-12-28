import { formatFriendlyWhen, localTimeZone } from "./offline/syncState.js";

function whenLabel(iso, now, timeZone) {
  if (!iso) {
    return null;
  }
  const then = new Date(iso).getTime();
  const clock = now.getTime();
  if (!Number.isFinite(then) || !Number.isFinite(clock)) {
    return formatFriendlyWhen(iso, timeZone);
  }
  if (clock - then < 60_000) {
    return "Just now";
  }
  return formatFriendlyWhen(iso, timeZone);
}

export function backupSummary(status, now = new Date(), timeZone = localTimeZone()) {
  if (status?.status === "stale") {
    const when = status.last_success_at ? whenLabel(status.last_success_at, now, timeZone) : null;
    return when ? `Backup stale · ${when}` : "Backup failed";
  }
  if (!status?.last_success_at) {
    return "No backup yet";
  }
  return `Last backup · ${whenLabel(status.last_success_at, now, timeZone)}`;
}

const SHA_VERSION = /^[0-9a-f]{7}$/;
const RELEASE_VERSION = /^\d+\.\d+\.\d+$/;

export function versionLabel(system) {
  const version = system?.version || "";
  if (!SHA_VERSION.test(version) && !RELEASE_VERSION.test(version)) {
    return "Version unknown";
  }
  return `Version ${version}`;
}

export function buildDateLabel(system, timeZone = localTimeZone()) {
  const raw = system?.build_date;
  const then = raw ? new Date(raw) : null;
  if (!then || Number.isNaN(then.getTime())) {
    return "Build date unknown";
  }
  const date = then.toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
    timeZone,
  });
  return `Built ${date}`;
}

export function databaseLabel(system) {
  if (system?.database === "ok") {
    return "Database ok";
  }
  if (system?.database === "unavailable") {
    return "Database unavailable";
  }
  return "Database unknown";
}

export function systemSummary(system, now = new Date(), timeZone = localTimeZone()) {
  return `${backupSummary(system?.backup, now, timeZone)} · ${versionLabel(system)}`;
}
