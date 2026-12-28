import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 3010,
    // 127.0.0.1 by default. NMR_BIND_HOST=0.0.0.0 opens the dev server on home wifi.
    host: process.env.NMR_BIND_HOST || "127.0.0.1",
    headers: {
      "Cache-Control": "no-store",
    },
    proxy: {
      // Same wait as nginx /api/accountant/. A cold qwen3:14b answer can pass 60s.
      "/api": {
        target: process.env.VITE_API_PROXY || "http://127.0.0.1:8010",
        timeout: 370000,
        proxyTimeout: 370000,
      },
    },
  },
  preview: {
    port: 3010,
    host: process.env.NMR_BIND_HOST || "127.0.0.1",
    proxy: {
      "/api": {
        target: process.env.VITE_API_PROXY || "http://127.0.0.1:8010",
        timeout: 370000,
        proxyTimeout: 370000,
      },
    },
  },
  test: {
    globals: true,
    environment: "jsdom",
    setupFiles: ["./src/test/setup.js"],
  },
});
