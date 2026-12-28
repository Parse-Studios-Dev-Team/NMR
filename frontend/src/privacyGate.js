export const PRIVACY_GATE_STORAGE_KEY = "nmr.privacyGate";

export const PRIVACY_TIERS = ["full", "partial", "none"];

export const NO_GATE_BEST_FOR =
  "Local models, your own scripts, or an AI assistant you already trust with your full unmasked books.";

export function readPrivacyGatePreference() {
  try {
    const raw = localStorage.getItem(PRIVACY_GATE_STORAGE_KEY);
    if (!raw) {
      return null;
    }
    const parsed = JSON.parse(raw);
    if (!parsed || !PRIVACY_TIERS.includes(parsed.tier)) {
      return null;
    }
    const accountIds = Array.isArray(parsed.accountIds)
      ? parsed.accountIds.map((id) => Number(id)).filter((id) => Number.isInteger(id) && id > 0)
      : [];
    return { tier: parsed.tier, accountIds };
  } catch {
    return null;
  }
}

export function writePrivacyGatePreference(preference) {
  const tier = PRIVACY_TIERS.includes(preference?.tier) ? preference.tier : "full";
  const accountIds = Array.isArray(preference?.accountIds)
    ? preference.accountIds.map((id) => Number(id)).filter((id) => Number.isInteger(id) && id > 0)
    : [];
  const stored = { tier, accountIds };
  localStorage.setItem(PRIVACY_GATE_STORAGE_KEY, JSON.stringify(stored));
  return stored;
}

export function privacyGateConfigText(preference) {
  const tier = preference?.tier === "partial" ? "partial" : preference?.tier === "none" ? "off" : "full";
  const lines = [`NMR_PRIVACY_GATE=${tier}`];
  if (preference?.tier === "partial") {
    lines.push(`NMR_HOUSEHOLD_ACCOUNT_IDS=${(preference.accountIds || []).join(",")}`);
  }
  return lines.join("\n");
}
