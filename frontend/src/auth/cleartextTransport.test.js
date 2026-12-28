import { describe, expect, test } from "vitest";
import { refusesCleartextCredentials } from "./cleartextTransport.js";

describe("refusesCleartextCredentials", () => {
  test("refuses a home-network page served over http", () => {
    expect(refusesCleartextCredentials({ protocol: "http:", hostname: "10.2.0.20" })).toBe(true);
    expect(refusesCleartextCredentials({ protocol: "http:", hostname: "nas.local" })).toBe(true);
  });

  test("allows localhost and https", () => {
    expect(refusesCleartextCredentials({ protocol: "http:", hostname: "localhost" })).toBe(false);
    expect(refusesCleartextCredentials({ protocol: "http:", hostname: "127.0.0.1" })).toBe(false);
    expect(refusesCleartextCredentials({ protocol: "http:", hostname: "::1" })).toBe(false);
    expect(refusesCleartextCredentials({ protocol: "https:", hostname: "10.2.0.20" })).toBe(false);
  });
});
