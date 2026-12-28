import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { isThemeMode, readDeviceTheme, resolveTheme, themeStorageKey } from "./themeModes.js";

const ThemeModeContext = createContext({
  mode: "day",
  mood: "day",
  setMode: () => {},
  setMood: () => {},
});

function readStored(userId) {
  if (typeof localStorage === "undefined") {
    return null;
  }
  if (userId == null) {
    return readDeviceTheme(localStorage);
  }
  return localStorage.getItem(themeStorageKey(userId));
}

function writeStored(userId, mode) {
  if (typeof localStorage === "undefined") {
    return;
  }
  const key = themeStorageKey(userId ?? "guest");
  localStorage.setItem(key, mode);
}

export function applyThemeMode(mode) {
  const resolved = resolveTheme({ stored: mode });
  if (typeof document !== "undefined") {
    document.documentElement.dataset.mood = resolved;
    document.documentElement.dataset.theme = "light";
  }
}

export function ThemeModeProvider({ userId = null, children }) {
  const [mode, setModeState] = useState(() => {
    const next = resolveTheme({ stored: readStored(userId) });
    applyThemeMode(next);
    return next;
  });

  useEffect(() => {
    const stored = readStored(userId);
    const next = resolveTheme({ stored });
    setModeState(next);
    applyThemeMode(next);
    if (userId != null && !isThemeMode(stored)) {
      writeStored(userId, next);
    }
  }, [userId]);

  const setMode = useCallback(
    (next) => {
      const resolved = resolveTheme({ stored: next });
      setModeState(resolved);
      applyThemeMode(resolved);
      writeStored(userId, resolved);
    },
    [userId],
  );

  const value = useMemo(
    () => ({ mode, mood: mode, setMode, setMood: setMode }),
    [mode, setMode],
  );

  return <ThemeModeContext.Provider value={value}>{children}</ThemeModeContext.Provider>;
}

export function useThemeMode() {
  return useContext(ThemeModeContext);
}
