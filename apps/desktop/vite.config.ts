/// <reference types="vitest/config" />
import fs from "node:fs";
import path from "node:path";
import process from "node:process";
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig, type Plugin } from "vite";

const host = process.env.TAURI_DEV_HOST;

/** pdf.js data it loads at runtime: fonts, CMaps, ICC profiles, image decoders (wasm). */
const PDFJS_DIRS = ["cmaps", "iccs", "standard_fonts", "wasm"];
const PDFJS_ROOT = path.resolve(import.meta.dirname, "node_modules/pdfjs-dist");

/** Serves those under `/pdfjs/` in dev and copies them into the build: no CDN, works offline. */
function pdfjsResources(): Plugin {
  let outDir = "dist";
  return {
    name: "pdfjs-resources",
    configResolved(config) {
      outDir = path.resolve(config.root, config.build.outDir);
    },
    configureServer(server) {
      server.middlewares.use("/pdfjs", (req, res, next) => {
        const relative = decodeURIComponent((req.url ?? "").split("?")[0] ?? "");
        const file = path.resolve(PDFJS_ROOT, `.${relative}`);
        const [dir] = path.relative(PDFJS_ROOT, file).split(path.sep);
        if (
          !dir ||
          !PDFJS_DIRS.includes(dir) ||
          !fs.statSync(file, { throwIfNoEntry: false })?.isFile()
        ) {
          return next();
        }
        if (file.endsWith(".wasm")) res.setHeader("Content-Type", "application/wasm");
        fs.createReadStream(file).pipe(res);
      });
    },
    writeBundle() {
      for (const dir of PDFJS_DIRS) {
        fs.cpSync(path.join(PDFJS_ROOT, dir), path.join(outDir, "pdfjs", dir), { recursive: true });
      }
    },
  };
}

// https://v2.tauri.app/start/frontend/vite/
export default defineConfig({
  plugins: [react(), tailwindcss(), pdfjsResources()],
  resolve: {
    alias: { "@": path.resolve(import.meta.dirname, "./src") },
  },
  // Keep Rust errors visible and use the fixed port Tauri expects.
  clearScreen: false,
  server: {
    port: 1420,
    strictPort: true,
    host: host || false,
    hmr: host ? { protocol: "ws", host, port: 1421 } : undefined,
    watch: { ignored: ["**/src-tauri/**"] },
  },
  build: {
    // A desktop bundle read from disk: the lazily loaded preview (pdf.js) is big by nature.
    chunkSizeWarningLimit: 1500,
  },
  test: {
    environment: "node",
    include: ["src/**/*.test.ts"],
  },
});
