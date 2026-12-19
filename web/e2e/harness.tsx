// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Mounts only the Workflows screen (no login/gateway): used by e2e/workflows.e2e.mjs.
import { createRoot } from "react-dom/client";
import "@fontsource-variable/ibm-plex-sans";
import "../src/styles/tokens.css";
import "../src/styles/base.css";
import "../src/styles/components.css";
import "../src/styles/app.css";
import Workflows from "../src/screens/Workflows";
import { ToastProvider } from "../src/components/ui";

createRoot(document.getElementById("root")!).render(
  <ToastProvider><div style={{ height: "100vh" }}><Workflows /></div></ToastProvider>,
);
