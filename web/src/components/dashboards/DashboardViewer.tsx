// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Maximize2, RefreshCw, TriangleAlert } from "lucide-react";
import { isRefreshValue, refreshKey } from "./refreshModel";
import { getToken, setToken } from "../../api";
import type { Me } from "../../types";
import { AuthScreen } from "../../screens/Auth";
import { useThemeEffect } from "../../styles/theme";
import { useT } from "../../i18n";
import { brandingToCssVars } from "../../branding";
import { DashboardGrid } from "./DashboardGrid";
import { backoffMs, createSseParser, isNewer } from "./liveModel";
import { formatStamp, isStale, safeFontUrl, versionChanged, type Snapshot } from "./model";
import "../../styles/dashboards.css";

const POLL_MS = 30_000;
const IDLE_MS = 3_000;

type State = { kind: "loading" } | { kind: "ok"; snap: Snapshot } | { kind: "auth" } | { kind: "missing" } | { kind: "error" };

// Gateway routes without the /api prefix (public read, or with Bearer if signed in).
async function get(path: string): Promise<Response> {
  const token = getToken();
  return fetch(path, { headers: token ? { Authorization: `Bearer ${token}` } : {}, cache: "no-store" });
}

export default function DashboardViewer({ slug }: { slug: string }) {
  const { t } = useT();
  useThemeEffect();
  const [state, setState] = useState<State>({ kind: "loading" });
  const [now, setNow] = useState(() => Date.now());
  const [idle, setIdle] = useState(false);
  const version = useRef<unknown>(null);
  const tv = useMemo(() => new URLSearchParams(window.location.search).get("tv") === "1", []);
  const [fs, setFs] = useState(false);
  const base = `/dashboards-pub/${encodeURIComponent(slug)}`;

  const load = useCallback(async () => {
    try {
      const res = await get(base);
      if (res.status === 401) { setToken(null); setState({ kind: "auth" }); return; }
      if (res.status === 404 || res.status === 403) { setState({ kind: "missing" }); return; }
      if (!res.ok) throw new Error(String(res.status));
      const snap = (await res.json()) as Snapshot;
      version.current = snap.version ?? snap.updated_at;
      setState({ kind: "ok", snap });
    } catch {
      setState((s) => (s.kind === "ok" ? s : { kind: "error" }));
    }
  }, [base]);

  useEffect(() => { void load(); }, [load]);

  // Light polling: only downloads the full snapshot when the version changed.
  useEffect(() => {
    if (state.kind !== "ok") return;
    const id = window.setInterval(async () => {
      setNow(Date.now());
      try {
        const res = await get(`${base}/version`);
        if (res.status === 401) { setToken(null); setState({ kind: "auth" }); return; }
        if (res.status === 404) { setState({ kind: "missing" }); return; }
        if (!res.ok) return;
        const v = (await res.json()) as { version?: unknown; updated_at?: unknown };
        if (versionChanged(version.current, v.version ?? v.updated_at)) await load();
      } catch { /* keep the last snapshot */ }
    }, POLL_MS);
    return () => window.clearInterval(id);
  }, [state.kind, base, load]);

  // Push (SSE via fetch-stream, to send the Bearer): updates in ~1s; the polling above is the fallback.
  useEffect(() => {
    if (state.kind !== "ok") return;
    let stop = false;
    let ctl: AbortController | null = null;
    let timer = 0;
    let attempt = 0;
    const run = async () => {
      ctl = new AbortController();
      try {
        const token = getToken();
        const res = await fetch(`${base}/events`, {
          headers: token ? { Authorization: `Bearer ${token}` } : {},
          cache: "no-store",
          signal: ctl.signal,
        });
        if (res.status === 404 || res.status === 403) { setState({ kind: "missing" }); stop = true; return; }
        if (res.status === 401) { setToken(null); setState({ kind: "auth" }); stop = true; return; }
        if (!res.ok || !res.body) throw new Error(String(res.status));
        attempt = 0;
        const parse = createSseParser();
        const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
        for (;;) {
          const { value, done } = await reader.read();
          if (done) break;
          for (const ev of parse(value)) {
            if (ev.type === "unpublished") { setState({ kind: "missing" }); stop = true; return; }
            if (isNewer(version.current, ev.version)) void load();
          }
        }
      } catch { /* falls into backoff; polling covers the gap */ }
      if (!stop) timer = window.setTimeout(() => void run(), backoffMs(attempt++));
    };
    void run();
    return () => { stop = true; window.clearTimeout(timer); ctl?.abort(); };
  }, [state.kind, base, load]);

  // F key toggles fullscreen; cursor hides after inactivity.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.key === "f" || e.key === "F") && !e.metaKey && !e.ctrlKey && !e.altKey) toggleFs();
    };
    const onFs = () => setFs(!!document.fullscreenElement);
    let timer = 0;
    const wake = () => { setIdle(false); window.clearTimeout(timer); timer = window.setTimeout(() => setIdle(true), IDLE_MS); };
    wake();
    window.addEventListener("keydown", onKey);
    window.addEventListener("mousemove", wake);
    document.addEventListener("fullscreenchange", onFs);
    return () => {
      window.clearTimeout(timer);
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("mousemove", wake);
      document.removeEventListener("fullscreenchange", onFs);
    };
  }, []);

  function toggleFs() {
    if (document.fullscreenElement) void document.exitFullscreen();
    else void document.documentElement.requestFullscreen?.().catch(() => undefined);
  }

  const snap = state.kind === "ok" ? state.snap : null;
  const fontUrl = safeFontUrl(snap?.branding?.font?.url);
  useEffect(() => {
    if (!fontUrl) return;
    const link = document.createElement("link");
    link.rel = "stylesheet";
    link.href = fontUrl;
    document.head.appendChild(link);
    return () => { link.remove(); };
  }, [fontUrl]);
  useEffect(() => { if (snap?.title) document.title = snap.title; }, [snap?.title]);

  if (state.kind === "auth")
    return <AuthScreen acceptToken={null} onAuthed={(_me: Me) => { setState({ kind: "loading" }); void load(); }} />;
  if (state.kind === "loading") return <div className="dash-screen dash-center">…</div>;
  if (state.kind === "missing")
    return <div className="dash-screen dash-center"><h1>{t("dashboards.notFound.title")}</h1><p>{t("dashboards.notFound.body")}</p></div>;
  if (!snap)
    return (
      <div className="dash-screen dash-center">
        <p>{t("dashboards.loadError")}</p>
        <button className="dash-link" onClick={() => { setState({ kind: "loading" }); void load(); }}>{t("dashboards.retry")}</button>
      </div>
    );

  const brand = snap.branding;
  const stale = isStale(snap.updated_at, now);
  const stamp = formatStamp(snap.updated_at);
  const kiosk = tv || fs;
  return (
    // `--brand-*` (branding.ts) live on the wrapper; `.dash-screen` maps them to the theme tokens.
    <div className="dash-brand-scope" style={brandingToCssVars(brand) as React.CSSProperties}>
    <div className={`dash-screen${brand?.colors?.primary ? " is-branded" : ""}${kiosk ? " is-tv" : ""}${kiosk && idle ? " is-idle" : ""}`}>
      <header className="dash-bar">
        <div className="dash-brand">
          {brand?.logo && /^(https:|data:image\/)/i.test(brand.logo) && <img src={brand.logo} alt={brand.name ?? ""} />}
          <span className="dash-title">{snap.title || brand?.name}</span>
        </div>
        <div className="dash-bar-right">
          <span className={`dash-stamp${stale ? " is-stale" : ""}`} title={stale ? t("dashboards.stale") : undefined}>
            {stale && <TriangleAlert size={12} aria-hidden />}
            {t("dashboards.updatedAt", { when: stamp })}
            {!kiosk && isRefreshValue(snap.refresh) && snap.refresh !== "off" && (
              <RefreshCw size={11} className="dash-stamp-auto" aria-label={t("dashboards.refresh.every", { x: t(refreshKey(snap.refresh) as never) })}>
                <title>{t("dashboards.refresh.every", { x: t(refreshKey(snap.refresh) as never) })}</title>
              </RefreshCw>
            )}
          </span>
          {!tv && (
            <button className="dash-icon" onClick={toggleFs} title={t("dashboards.fullscreen")} aria-label={t("dashboards.fullscreen")}>
              <Maximize2 size={13} />
            </button>
          )}
        </div>
      </header>
      <DashboardGrid widgets={snap.widgets} />
    </div>
    </div>
  );
}
