export const SNAPSHOT_STORAGE_KEY = "nmr.offlineSnapshot";

export function loadSnapshot(storage = localStorage) {
  const raw = storage.getItem(SNAPSHOT_STORAGE_KEY);
  if (!raw) {
    return null;
  }
  try {
    return JSON.parse(raw);
  } catch {
    return null;
  }
}

export function saveSnapshot(payload, storage = localStorage) {
  storage.setItem(SNAPSHOT_STORAGE_KEY, JSON.stringify(payload));
  return payload;
}

export function clearSnapshot(storage = localStorage) {
  storage.removeItem(SNAPSHOT_STORAGE_KEY);
}

function lookup(map, id) {
  if (!map) {
    return null;
  }
  return map[id] ?? map[String(id)] ?? map[Number(id)] ?? null;
}

export function snapshotResponse(url, snapshot) {
  if (!snapshot || !url) {
    return null;
  }
  const [path, query] = String(url).split("?");
  if (path === "/api/accounts") {
    return snapshot.accounts ?? null;
  }
  const balance = path.match(/^\/api\/accounts\/([^/]+)\/balance$/);
  if (balance) {
    return lookup(snapshot.balances, balance[1]);
  }
  if (path === "/api/envelopes") {
    const accountId = new URLSearchParams(query || "").get("account_id");
    return lookup(snapshot.envelopes, accountId);
  }
  return null;
}
