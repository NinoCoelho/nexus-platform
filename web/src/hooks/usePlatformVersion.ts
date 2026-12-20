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
  update_available: boolean;
  updating: boolean;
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
