import { defineConfig } from "vite";
import { svelte } from "@sveltejs/vite-plugin-svelte";

// Dev: run the backend with LOCALSEARCH_TOKEN=dev, then `npm run dev`.
// The proxy rewrites Host to 127.0.0.1:7700 so the backend's host check passes.
export default defineConfig({
  plugins: [svelte()],
  build: { outDir: process.env.LOCALSEARCH_UI_OUT ?? "dist", emptyOutDir: true, chunkSizeWarningLimit: 1500 },
  server: {
    port: 5173,
    proxy: { "/api": { target: "http://127.0.0.1:7700", changeOrigin: true } },
  },
});
