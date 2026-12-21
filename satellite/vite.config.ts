// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { defineConfig } from "vite";

// Frontend embutido pelo Tauri (frontendDist = ../dist). Caminhos relativos.
export default defineConfig({
  base: "./",
  clearScreen: false,
  server: { port: 1420, strictPort: true },
  build: {
    outDir: "dist", target: "es2022", chunkSizeWarningLimit: 800,
    rollupOptions: { input: { main: "index.html", artifact: "artifact.html" } },
  },
});
