import {
  CTA_SAVE,
  CTA_SAVE_OFFLINE,
  CTA_SYNC,
  CTA_WAIT,
  EMPTY_MUTED,
  EMPTY_PROMPT,
  LAN_POSTURE,
  LOCAL_BIND_POSTURE,
  PILL_NONE_YET,
  PILL_ON_LAN,
  PILL_ON_NETWORK,
  SNAPSHOT_HELPER,
} from "./copy.js";

test("locked LAN posture and snapshot CTAs match the NMR-325 board", () => {
  expect(LAN_POSTURE).toBe(
    "Anyone on this wifi can open NMR. Sign-in still required. Not exposed to the internet.",
  );
  expect(LOCAL_BIND_POSTURE).toBe(
    "NMR listens on this computer only. Set NMR_BIND_HOST=0.0.0.0 to open it on home wifi. Sign-in still required.",
  );
  expect(SNAPSHOT_HELPER).toBe("Balances, budget, and warnings for when you leave wifi.");
  expect(EMPTY_MUTED).toBe("No offline copy yet");
  expect(EMPTY_PROMPT).toBe("Save a snapshot while you’re on the home wifi.");
  expect(CTA_SAVE_OFFLINE).toBe("Save snapshot for offline");
  expect(CTA_SAVE).toBe("Save snapshot");
  expect(CTA_WAIT).toBe("Sync when back on wifi");
  expect(CTA_SYNC).toBe("Sync now");
  expect(PILL_ON_LAN).toBe("On LAN");
  expect(PILL_ON_NETWORK).toBe("On network");
  expect(PILL_NONE_YET).toBe("None yet");
});
