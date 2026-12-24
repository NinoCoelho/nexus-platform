// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/**
 * Platform version: polls `GET /admin/version` (routes_admin.py, master-gated)
 * every ~60s — and every ~5s while an update runs, so the fast cadence covers
 * the restart window and catches the new version as soon as the server is back.
 * `POST /admin/update` is exposed via `requestUpdate`. The hook runs for every
 * logged-in user, so a 403 (non-master) makes it inert instead of polling the
 * gate forever; transient failures (update restart) are just retried.
 */
import { useCallback, useEffect, useState } from "react";
import { ApiError, api } from "../api";

export interface PlatformVersionInfo {
  current: string | null;
  latest: string | null;
  current_commit: string | null;
  latest_commit: string | null;
  update_available: boolean;
  updating: boolean;
}

/** "v0.14.0 (1a2b3c4)"; an untagged checkout shows just its short hash. */
export function versionLabel(version: string | null | undefined, commit: string | null | undefined): string {
  if (!version) return "—";
  if (/^[0-9a-f]{40}$/.test(version)) return commit ?? version.slice(0, 7);
  return commit ? `${version} (${commit})` : version;
}

const SLOW_MS = 60000;
const FAST_MS = 5000;

export function usePlatformVersion() {
  const [info, setInfo] = useState<PlatformVersionInfo | null>(null);
  const [inert, setInert] = useState(false);

  const refresh = useCallback(() => {
    if (inert) return;
    api<PlatformVersionInfo>("GET", "/admin/version")
      .then((r) =>
        setInfo({
          current: typeof r.current === "string" ? r.current : null,
          latest: typeof r.latest === "string" ? r.latest : null,
          current_commit: typeof r.current_commit === "string" ? r.current_commit : null,
          latest_commit: typeof r.latest_commit === "string" ? r.latest_commit : null,
          update_available: r.update_available === true,
          updating: r.updating === true,
        }),
      )
      .catch((e) => {
        if (e instanceof ApiError && e.status === 403) setInert(true);
      });
  }, [inert]);

  // Fast cadence while the update flag is up; back to slow when it clears.
  const fast = info?.updating === true;
  useEffect(() => {
    if (inert) return;
    refresh();
    const id = window.setInterval(refresh, fast ? FAST_MS : SLOW_MS);
    const onVisible = () => document.visibilityState === "visible" && refresh();
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      window.clearInterval(id);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [refresh, fast]);

  /** Triggers the server update — rejects (e.g. 409 already running) to the caller. */
  const requestUpdate = useCallback(async () => {
    await api("POST", "/admin/update");
    refresh();
  }, [refresh]);

  return { info, refresh, requestUpdate };
}
