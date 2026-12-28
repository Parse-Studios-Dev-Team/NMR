import {
  NO_GATE_BEST_FOR,
  privacyGateConfigText,
  readPrivacyGatePreference,
  writePrivacyGatePreference,
} from "./privacyGate.js";

test("privacy gate preference round-trips and rejects unknown tiers", () => {
  localStorage.removeItem("nmr.privacyGate");
  expect(readPrivacyGatePreference()).toBeNull();
  writePrivacyGatePreference({ tier: "partial", accountIds: [21, 22] });
  expect(readPrivacyGatePreference()).toEqual({ tier: "partial", accountIds: [21, 22] });
  localStorage.setItem("nmr.privacyGate", JSON.stringify({ tier: "hosted" }));
  expect(readPrivacyGatePreference()).toBeNull();
});

test("partial gate config lists household account ids and no-gate best-for copy is exact", () => {
  expect(privacyGateConfigText({ tier: "full", accountIds: [] })).toBe("NMR_PRIVACY_GATE=full");
  expect(privacyGateConfigText({ tier: "partial", accountIds: [21, 22] })).toBe(
    "NMR_PRIVACY_GATE=partial\nNMR_HOUSEHOLD_ACCOUNT_IDS=21,22",
  );
  expect(privacyGateConfigText({ tier: "none", accountIds: [] })).toBe("NMR_PRIVACY_GATE=off");
  expect(NO_GATE_BEST_FOR).toBe(
    "Local models, your own scripts, or an AI assistant you already trust with your full unmasked books.",
  );
});
