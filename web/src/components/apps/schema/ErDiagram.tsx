// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/**
 * ErDiagram — diagrama ER (mermaid `erDiagram`) das tabelas de uma pasta.
 * O mermaid é carregado sob demanda (chunk próprio).
 */
import { useEffect, useRef, useState } from "react";
import { useT, errorMessage } from "../../../i18n";
import { Button } from "../../Button";
import { resolvedTheme } from "../../../styles/theme";
import { getErDiagram } from "../api/datatable";
import "./schema.css";

interface MermaidApi {
  initialize: (config: object) => void;
  render: (id: string, code: string) => Promise<{ svg: string }>;
}

let mermaidPromise: Promise<MermaidApi> | null = null;
function loadMermaid(): Promise<MermaidApi> {
  mermaidPromise ??= import("mermaid").then((m) => (m.default ?? m) as unknown as MermaidApi);
  return mermaidPromise;
}

/** Lê um token de cor do tema ativo (mermaid não resolve `var(...)`). */
function token(name: string, fallback: string): string {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || fallback;
}

let renderId = 0;

function isStaleChunkError(err: unknown): boolean {
  const m = (err as Error)?.message ?? "";
  return /Failed to fetch dynamically imported module|Importing a module script failed|error loading dynamically imported module/i.test(m);
}

export default function ErDiagram({ folder, onClose }: { folder: string; onClose?: () => void }) {
  const { t } = useT();
  const [error, setError] = useState<string | null>(null);
  const [stale, setStale] = useState(false);
  const [empty, setEmpty] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let cancelled = false;
    setError(null);
    setStale(false);
    setEmpty(false);
    if (ref.current) ref.current.innerHTML = "";

    (async () => {
      try {
        const body = await getErDiagram(folder);
        if (cancelled) return;
        const code = body.mermaid || "";
        if (!code.trim() || code.trim() === "erDiagram") { setEmpty(true); return; }
        const mermaid = await loadMermaid();
        if (cancelled) return;
        const dark = resolvedTheme() === "dark";
        mermaid.initialize({
          startOnLoad: false,
          securityLevel: "strict",
          theme: "base",
          themeVariables: {
            darkMode: dark,
            background: token("--bg", dark ? "#16140f" : "#f5f2ec"),
            primaryColor: token("--surface", dark ? "#1d1a14" : "#fbf9f5"),
            primaryTextColor: token("--text", dark ? "#eee9df" : "#1f1c17"),
            primaryBorderColor: token("--border-strong", "#cfc6b6"),
            lineColor: token("--text-muted", "#6f675a"),
            secondaryColor: token("--accent-subtle", "#e1ecea"),
            tertiaryColor: token("--bg", "#f5f2ec"),
            fontFamily: token("--font-ui", "system-ui, sans-serif"),
          },
        });
        const { svg } = await mermaid.render(`ax-erd-${++renderId}`, code);
        if (cancelled) return;
        if (ref.current) ref.current.innerHTML = svg;
      } catch (e) {
        if (cancelled) return;
        if (isStaleChunkError(e)) { mermaidPromise = null; setStale(true); }
        else setError(errorMessage(e));
      }
    })();

    return () => { cancelled = true; };
  }, [folder]);

  return (
    <div className="ax-er">
      <div className="ax-er-head">
        <span className="ax-er-title">{t("apps.er.title", { folder: folder || t("apps.er.root") })}</span>
        {onClose && <Button size="compact" onClick={onClose}>{t("common.close")}</Button>}
      </div>
      {stale && (
        <div className="ax-er-note ax-er-error" role="alert">
          {t("apps.er.stale")}{" "}
          <Button size="compact" onClick={() => window.location.reload()}>{t("apps.er.reload")}</Button>
        </div>
      )}
      {error && !stale && <div className="ax-er-note ax-er-error" role="alert">{error}</div>}
      {empty && !error && (
        <div className="ax-er-note">
          {(() => {
            const [pre, post] = t("apps.er.empty", { type: "\u0000" }).split("\u0000");
            return <>{pre}<code>ref</code>{post}</>;
          })()}
        </div>
      )}
      <div ref={ref} className="ax-er-svg" />
    </div>
  );
}
