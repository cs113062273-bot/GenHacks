import { defineConfig } from "vite";
const proxy = { "/api": { target: "http://127.0.0.1:8787" } };
export default defineConfig({
  server: {
    proxy,
    // Keep the native toolchains and raw experiment logs out of the Vite file watcher.
    watch: {
      ignored: [
        "**/backend/.tools/**",
        "**/.venv/**",
        "**/data/**",
        "**/.work/**",
        "**/artifacts/**",
      ],
    },
  },
  preview: { proxy },
  build: { chunkSizeWarningLimit: 650 },
});
