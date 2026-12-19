import path from "node:path";
import { fileURLToPath } from "node:url";
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

const currentDir = path.dirname(fileURLToPath(import.meta.url));

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: {
      "@sdk": path.resolve(currentDir, "../sdks/js/trace-beacon.js"),
    },
  },
  server: {
    host: "localhost",
    port: 5174,
    strictPort: true,
    fs: {
      allow: [".."],
    },
  },
});
