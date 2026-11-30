import path from "node:path";
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// In development the Vite dev server proxies /api (REST + WebSocket) to the backend,
// so the browser only ever talks to one origin and never sees credentials.
export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: { alias: { "@": path.resolve(import.meta.dirname, "src") } },
  server: {
    port: 5173,
    proxy: {
      "/api": { target: process.env.NEXUS_API_URL ?? "http://localhost:8100", changeOrigin: true, ws: true },
    },
  },
  test: { environment: "jsdom", globals: true },
});
