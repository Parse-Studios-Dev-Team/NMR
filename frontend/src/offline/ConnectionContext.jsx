import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import useSWR from "swr";
import { swrAuthFetcher } from "../utils/apiClient.js";
import { collectSnapshot } from "./collectSnapshot.js";
import { LOCAL_BIND_POSTURE } from "./copy.js";
import { homeNetworkDisplay, lanOriginFromLocation, uiLanUrl } from "./lan.js";
import { setOnlineOverride } from "./onlineFlag.js";
import { loadSnapshot, saveSnapshot as persistSnapshot } from "./snapshotStore.js";
import { localTimeZone, snapshotView } from "./syncState.js";

const ConnectionContext = createContext(null);

export function ConnectionProvider({ children, online: onlineProp, now, timeZone }) {
  if (typeof onlineProp === "boolean") {
    setOnlineOverride(onlineProp);
  }
  const [online, setOnline] = useState(() =>
    typeof onlineProp === "boolean" ? onlineProp : typeof navigator === "undefined" ? true : navigator.onLine,
  );
  const [snapshot, setSnapshot] = useState(() => loadSnapshot());
  const { data: connection } = useSWR(online ? "/api/connection" : null, swrAuthFetcher);

  useEffect(() => {
    if (typeof onlineProp === "boolean") {
      setOnline(onlineProp);
      setOnlineOverride(onlineProp);
      return () => setOnlineOverride(undefined);
    }
    function onOffline() {
      setOnline(false);
      setOnlineOverride(false);
    }
    function onOnline() {
      setOnline(true);
      setOnlineOverride(true);
    }
    window.addEventListener("online", onOnline);
    window.addEventListener("offline", onOffline);
    window.addEventListener("nmr:offline", onOffline);
    window.addEventListener("nmr:online", onOnline);
    setOnline(navigator.onLine);
    setOnlineOverride(navigator.onLine);
    return () => {
      window.removeEventListener("online", onOnline);
      window.removeEventListener("offline", onOffline);
      window.removeEventListener("nmr:offline", onOffline);
      window.removeEventListener("nmr:online", onOnline);
      setOnlineOverride(undefined);
    };
  }, [onlineProp]);

  // Without a pinned `now` the clock is a fresh Date every render, so a memo
  // keyed on it never hit; compute directly (cheap) instead of a dead useMemo.
  const clock = now ?? new Date();
  const zone = timeZone ?? localTimeZone();
  const view = snapshotView({ online, snapshot, now: clock, timeZone: zone });
  const advertised = uiLanUrl(connection?.lan_url || "");
  const fromPage = lanOriginFromLocation(typeof window === "undefined" ? {} : window.location, advertised);
  const network = homeNetworkDisplay({
    bind: connection?.bind,
    lanUrl: uiLanUrl(fromPage || advertised),
  });
  const lanUrl = network.url;
  const posture = connection?.posture || LOCAL_BIND_POSTURE;

  const save = useCallback(async () => {
    const next = await collectSnapshot();
    persistSnapshot(next);
    setSnapshot(next);
    return next;
  }, []);

  const copyLanUrl = useCallback(async () => {
    if (!lanUrl) {
      return false;
    }
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(lanUrl);
        return true;
      }
    } catch {
      // The clipboard can reject the write. Fall through to a selected field.
    }
    try {
      const area = document.createElement("textarea");
      area.value = lanUrl;
      area.setAttribute("readonly", "");
      area.style.position = "fixed";
      area.style.left = "-9999px";
      document.body.appendChild(area);
      area.select();
      const copied = document.execCommand("copy");
      area.remove();
      return copied;
    } catch {
      return false;
    }
  }, [lanUrl]);

  const value = useMemo(
    () => ({
      online,
      readOnly: view.readOnly,
      snapshot,
      view,
      lanUrl,
      network,
      posture,
      saveSnapshot: save,
      copyLanUrl,
    }),
    [online, snapshot, view, lanUrl, network, posture, save, copyLanUrl],
  );

  return <ConnectionContext.Provider value={value}>{children}</ConnectionContext.Provider>;
}

export function useConnection() {
  const ctx = useContext(ConnectionContext);
  if (ctx) {
    return ctx;
  }
  const snapshot = loadSnapshot();
  const view = snapshotView({ online: true, snapshot, now: new Date() });
  return {
    online: true,
    readOnly: view.readOnly,
    snapshot,
    view,
    lanUrl: "",
    network: { badge: "this-computer", url: "" },
    posture: LOCAL_BIND_POSTURE,
    saveSnapshot: async () => null,
    copyLanUrl: async () => {},
  };
}
