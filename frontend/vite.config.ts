import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  build: { outDir: process.env.HZ_OUT_DIR || "dist", emptyOutDir: true, chunkSizeWarningLimit: 1500,
    // Never inline assets as data: URLs; the app's CSP only allows fonts and images from itself.
    assetsInlineLimit: 0 },
  server: {
    port: 5173,
    proxy: {
      "/api": "http://127.0.0.1:8000",
      "/ws": { target: "ws://127.0.0.1:8000", ws: true },
    },
  },
});
