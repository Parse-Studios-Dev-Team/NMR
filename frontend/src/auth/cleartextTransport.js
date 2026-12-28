const LOOPBACK_HOSTS = new Set(["localhost", "127.0.0.1", "::1"]);

export function refusesCleartextCredentials(locationLike) {
  const loc = locationLike || globalThis.location;
  if (!loc || loc.protocol !== "http:") {
    return false;
  }
  const host = String(loc.hostname || "")
    .replace(/^\[|\]$/g, "")
    .toLowerCase();
  return !LOOPBACK_HOSTS.has(host);
}

export const CLEARTEXT_LAN_MESSAGE = "Sign-in over plain HTTP is refused on the home network.";
