import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import { CssBaseline, ThemeProvider } from "@mui/material";
import useSWR, { SWRConfig } from "swr";
import App from "./App.jsx";
import { AuthProvider, useAuth } from "./auth/AuthContext.jsx";
import { ConnectionProvider } from "./offline/ConnectionContext.jsx";
import { ThemeModeProvider } from "./ThemeModeContext.jsx";
import theme from "./theme.js";
import "./zeroChrome.css";
import { swrAuthFetcher } from "./utils/apiClient.js";

function ThemedApp() {
  const { token } = useAuth();
  const { data: me } = useSWR(token ? "/api/auth/me" : null, swrAuthFetcher);
  return (
    <ThemeModeProvider userId={me?.id ?? null}>
      <BrowserRouter>
        <App />
      </BrowserRouter>
    </ThemeModeProvider>
  );
}

if (import.meta.env.PROD && typeof navigator !== "undefined" && "serviceWorker" in navigator) {
  navigator.serviceWorker.register("/offline-sw.js");
}

ReactDOM.createRoot(document.getElementById("root")).render(
  <React.StrictMode>
    <ThemeProvider theme={theme}>
      <CssBaseline />
      <SWRConfig value={{ fetcher: swrAuthFetcher }}>
        <AuthProvider>
          <ConnectionProvider>
            <ThemedApp />
          </ConnectionProvider>
        </AuthProvider>
      </SWRConfig>
    </ThemeProvider>
  </React.StrictMode>,
);
