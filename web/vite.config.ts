import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const gateway = process.env.NEXUS_PLATFORM_GATEWAY ?? "http://127.0.0.1:18990";

export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      "/api": gateway,
      "/auth": gateway,
      "/admin": gateway,
      "/quota": gateway,
      "/healthz": gateway,
    },
  },
});
