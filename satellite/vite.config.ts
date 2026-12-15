import { defineConfig } from "vite";

// Frontend embutido pelo Tauri (frontendDist = ../dist). Caminhos relativos.
export default defineConfig({
  base: "./",
  clearScreen: false,
  server: { port: 1420, strictPort: true },
  build: { outDir: "dist", target: "es2022", chunkSizeWarningLimit: 800 },
});
