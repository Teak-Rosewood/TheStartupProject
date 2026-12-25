import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// Served from the site root; the API is same-origin under /api. In development, `/api` goes to a local API.
export default defineConfig({
  plugins: [react()],
  server: { proxy: { "/api": "http://localhost:8000" } },
  test: { environment: "jsdom", globals: true },
});
