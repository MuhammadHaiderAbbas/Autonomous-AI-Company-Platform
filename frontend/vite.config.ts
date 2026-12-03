import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

// In development (and `vite preview`) the API is proxied, so the browser talks to one origin.
const proxy = { "/api": { target: process.env.ACOS_API_PROXY ?? "http://localhost:8000", changeOrigin: false } };

export default defineConfig({
  // The GitHub Pages build is served from /<repository>/app/.
  base: process.env.VITE_BASE ?? "/",
  plugins: [react(), tailwindcss()],
  server: { port: 5173, proxy },
  preview: { port: 4173, proxy },
});
