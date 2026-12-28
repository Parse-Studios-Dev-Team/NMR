let override;

export function setOnlineOverride(value) {
  override = value;
}

export function isAppOnline() {
  if (typeof override === "boolean") {
    return override;
  }
  if (typeof navigator === "undefined") {
    return true;
  }
  return navigator.onLine;
}
