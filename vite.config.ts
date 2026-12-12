import { defineConfig } from "vite";
const proxy = { "/api": { target: "http://127.0.0.1:8787" } };
export default defineConfig({
  server: { proxy },
  preview: { proxy },
  build: { chunkSizeWarningLimit: 650 },
});
