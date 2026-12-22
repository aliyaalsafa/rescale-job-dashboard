import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    // Docker publishes this port only on the host's loopback address.
    host: "0.0.0.0",
    port: 5173,
    strictPort: true,
    // The browser can use same-origin /api/ URLs with any host port.
    proxy: { "/api/": { target: "http://backend:8000", changeOrigin: true } },
  },
});
