import { todayIso } from "./projectionRange.js";

export function isBankProcessing(entry) {
  if (entry.status === "cleared") {
    return false;
  }
  if (entry.posted_on) {
    return false;
  }
  if (entry.processing) {
    return true;
  }
  if (entry.source !== "import") {
    return false;
  }
  return !String(entry.import_key || "").startsWith("v1-");
}

export function ledgerStatusLabel(entry, today = todayIso()) {
  if (entry.status === "cleared") {
    return "Cleared";
  }
  if (isBankProcessing(entry)) {
    if (entry.stale) {
      return "Stale";
    }
    return "Processing";
  }
  return "Planned";
}

export function isProcessing(entry, today = todayIso()) {
  const label = ledgerStatusLabel(entry, today);
  return label === "Processing" || label === "Stale";
}

export function ledgerStatusDotKind(entry, today = todayIso()) {
  if (entry.status === "cleared") {
    return "cleared";
  }
  if (isProcessing(entry, today)) {
    return "processing";
  }
  return null;
}

export function ledgerShowQueryStatus(show) {
  if (!show || show === "all") {
    return "";
  }
  if (show === "planned" || show === "processing") {
    return "planned";
  }
  if (show === "cleared") {
    return "cleared";
  }
  return "";
}

export function matchesLedgerShow(entry, show, today = todayIso()) {
  if (entry?.status === "skipped") {
    return show === "skipped";
  }
  if (!show || show === "all") {
    return true;
  }
  const label = ledgerStatusLabel(entry, today).toLowerCase();
  if (show === "processing") {
    return label === "processing" || label === "stale";
  }
  return label === show;
}

export function ledgerStatusPillKind(entry, today = todayIso()) {
  const label = ledgerStatusLabel(entry, today);
  if (label === "Cleared") {
    return "cleared";
  }
  if (label === "Processing" || label === "Stale") {
    return "processing";
  }
  return "planned";
}
