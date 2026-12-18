import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// UI do platform em 1900 (a UI do nexus local usa 1890; API do gateway em 18900).
const gateway = process.env.NEXUS_PLATFORM_GATEWAY ?? "http://127.0.0.1:18900";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 1900,
    proxy: {
      "/api": gateway,
      "/dashboards-pub": gateway,
      "/auth": gateway,
      "/admin": gateway,
      "/directory": gateway,
      "/quota": gateway,
      "/healthz": gateway,
    },
  },
});
