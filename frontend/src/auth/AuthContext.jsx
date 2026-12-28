import { createContext, useContext, useMemo, useState } from "react";
import api from "../utils/apiClient.js";
import { CLEARTEXT_LAN_MESSAGE, refusesCleartextCredentials } from "./cleartextTransport.js";

const AuthContext = createContext(null);

export function AuthProvider({ children }) {
  const [token, setToken] = useState(() => localStorage.getItem("accessToken"));

  const value = useMemo(
    () => ({
      token,
      async login(username, password) {
        if (refusesCleartextCredentials()) {
          throw new Error(CLEARTEXT_LAN_MESSAGE);
        }
        const response = await api.post("/api/auth/login", {
          username: username.trim(),
          password: password.trim(),
        });
        const access = response.data.access_token;
        localStorage.setItem("accessToken", access);
        setToken(access);
      },
      async logout() {
        try {
          await api.post("/api/auth/logout");
        } catch {
          // Local sign-out still happens if the revoke call cannot land.
        }
        localStorage.removeItem("accessToken");
        setToken(null);
      },
    }),
    [token],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth must be used within AuthProvider");
  }
  return ctx;
}
