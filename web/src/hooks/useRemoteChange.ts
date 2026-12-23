// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/**
 * Notices edits made by someone else on shared vault files (the vault SSE only
 * reaches the owner's own worker). Polls `POST /vault/versions` (cheap change
 * tokens, no content) while the tab is visible. On a change it calls `onChange`
 * when `isIdle()` is true; otherwise it raises `stale` so the UI can offer a
 * refresh without clobbering what the person is doing.
 *
 * Call `mark()` right BEFORE every (re)load: it records the tokens the loaded data
 * corresponds to and clears `stale`, so our own writes never count as remote.
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { BASE, appFetch } from "../components/apps/http";

export const REMOTE_POLL_MS = 6000;

export async function fetchVersions(paths: string[]): Promise<Record<string, string | null> | null> {
  if (paths.length === 0) return {};
  try {
    const res = await appFetch(`${BASE}/vault/versions`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ paths }),
    });
    if (!res.ok) return null;
    return ((await res.json()) as { versions?: Record<string, string | null> }).versions ?? {};
  } catch {
    return null;
  }
}

/** Paths whose token differs from the baseline (a baseline of undefined means "unknown": no signal). */
export function changedPaths(base: Record<string, string | null>, now: Record<string, string | null>): string[] {
  return Object.keys(now).filter((p) => p in base && base[p] !== now[p]);
}

export function useRemoteChange(
  paths: string[],
  opts: { isIdle: () => boolean; onChange: () => void; intervalMs?: number },
): { stale: boolean; mark: () => Promise<void> } {
  const [stale, setStale] = useState(false);
  const base = useRef<Record<string, string | null>>({});
  const key = paths.join("\n");
  const pathsRef = useRef(paths);
  pathsRef.current = paths;
  const optsRef = useRef(opts);
  optsRef.current = opts;

  const mark = useCallback(async () => {
    setStale(false);
    const v = await fetchVersions(pathsRef.current);
    if (v) base.current = v;
  }, []);

  // Paths that appear after the first mark() (e.g. the calendar list arrives after
  // the first load) get their baseline right away, not at the next tick.
  useEffect(() => {
    const missing = pathsRef.current.filter((p) => !(p in base.current));
    if (missing.length === 0) return;
    void fetchVersions(missing).then((v) => {
      if (!v) return;
      for (const p of missing) if (!(p in base.current) && p in v) base.current[p] = v[p];
    });
  }, [key]);

  useEffect(() => {
    const every = optsRef.current.intervalMs ?? REMOTE_POLL_MS;
    let busy = false;
    const tick = async () => {
      if (busy || document.hidden || pathsRef.current.length === 0) return;
      busy = true;
      try {
        const now = await fetchVersions(pathsRef.current);
        if (!now) return;
        if (changedPaths(base.current, now).length === 0) {
          // Paths we had no baseline for yet (just appeared): adopt, don't signal.
          for (const p of Object.keys(now)) if (!(p in base.current)) base.current[p] = now[p];
          return;
        }
        if (optsRef.current.isIdle()) optsRef.current.onChange();
        else setStale(true);
      } finally {
        busy = false;
      }
    };
    const t = window.setInterval(() => void tick(), every);
    const onVis = () => { if (!document.hidden) void tick(); };
    document.addEventListener("visibilitychange", onVis);
    return () => { window.clearInterval(t); document.removeEventListener("visibilitychange", onVis); };
  }, [key]);

  return { stale, mark };
}
