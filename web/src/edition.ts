// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Which screens exist in each edition. "standalone" is the single-user Mac app: everything
// about other people, the company or running a server is out. This only tidies the UI; the
// gateway refuses the same features by itself (server: standalone.py).

export type Edition = "server" | "standalone";

const HIDDEN = {
  nav: ["kb", "handover", "collab"],
  settings: ["password", "devices", "google", "m365", "terminal", "notifications"],
  admin: [
    "users", "groups", "sessions", "devices", "credentials", "skill-catalog", "workers", "branding",
    "identity", "sharepoint", "google", "m365", "offboarding", "alerts", "event-queue",
  ],
} as const;

let current: Edition = "server";

/** Called with the profile (`/auth/me`) before any signed-in screen renders. */
export function setEdition(edition: string | undefined): void {
  current = edition === "standalone" ? "standalone" : "server";
}

export const isStandalone = (): boolean => current === "standalone";

/** Does this menu entry / section exist in the running edition? */
export function shows(area: keyof typeof HIDDEN, id: string): boolean {
  return !isStandalone() || !(HIDDEN[area] as readonly string[]).includes(id);
}
