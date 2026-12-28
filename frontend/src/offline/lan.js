const API_PORT = "8010";
const UI_PORT = "3010";
const LOCAL_UI = `http://127.0.0.1:${UI_PORT}`;

export function isPrivateIPv4(host) {
  const value = String(host || "")
    .trim()
    .split("%")[0];
  if (!value || value === "localhost") {
    return false;
  }
  const parts = value.split(".").map(Number);
  if (parts.length !== 4 || parts.some((part) => !Number.isInteger(part) || part < 0 || part > 255)) {
    return false;
  }
  const [a, b] = parts;
  if (a === 127) {
    return false;
  }
  if (a === 172 && b >= 17 && b <= 31) {
    return false;
  }
  if (a === 10) {
    return true;
  }
  if (a === 192 && b === 168) {
    return true;
  }
  if (a === 172 && b === 16) {
    return true;
  }
  return false;
}

export function isLanBind(bind) {
  const value = String(bind || "").trim();
  return value === "0.0.0.0" || value === "::" || value === "::0";
}

function hostOf(url) {
  try {
    return new URL(url).hostname;
  } catch {
    return "";
  }
}

export function homeNetworkDisplay({ bind, lanUrl }) {
  const host = hostOf(lanUrl);
  const reachable = Boolean(lanUrl) && isPrivateIPv4(host);
  if (isLanBind(bind) && reachable) {
    return { badge: "on-lan", url: lanUrl };
  }
  if (!isLanBind(bind)) {
    return { badge: "this-computer", url: reachable ? lanUrl : LOCAL_UI };
  }
  return { badge: "none", url: LOCAL_UI };
}

export function lanOriginFromLocation(location, fallbackUrl) {
  const hostname = location?.hostname || "";
  if (isPrivateIPv4(hostname) && location?.origin) {
    return location.origin;
  }
  return fallbackUrl || "";
}

export function uiLanUrl(url, frontendPort = UI_PORT) {
  const value = String(url || "").trim();
  if (!value) {
    return "";
  }
  try {
    const parsed = new URL(value);
    if (parsed.port === API_PORT) {
      parsed.port = String(frontendPort);
    }
    return parsed.origin;
  } catch {
    return value;
  }
}
