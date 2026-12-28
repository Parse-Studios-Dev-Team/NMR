import "@testing-library/jest-dom/vitest";
import { afterAll, afterEach, beforeAll, beforeEach } from "vitest";
import { setOnlineOverride } from "../offline/onlineFlag.js";
import { server } from "./server.js";

beforeAll(() => server.listen({ onUnhandledRequest: "error" }));
beforeEach(() => {
  localStorage.setItem("nmr.privacyGate", JSON.stringify({ tier: "full", accountIds: [] }));
});
afterEach(() => {
  server.resetHandlers();
  localStorage.clear();
  sessionStorage.clear();
  setOnlineOverride(undefined);
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});
afterAll(() => server.close());
