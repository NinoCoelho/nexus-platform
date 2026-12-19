// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/** Diagrama de um bloco ```mermaid. Mermaid é carregado sob demanda (chunk próprio). */
import { useEffect, useRef, useState } from "react";
import { resolvedTheme } from "../../styles/theme";
import { useT } from "../../i18n";

interface MermaidApi {
  initialize: (config: object) => void;
  render: (id: string, code: string) => Promise<{ svg: string }>;
}

let mermaidPromise: Promise<MermaidApi> | null = null;
function loadMermaid(): Promise<MermaidApi> {
  mermaidPromise ??= import("mermaid").then((m) => (m.default ?? m) as unknown as MermaidApi);
  return mermaidPromise;
}

function token(name: string, fallback: string): string {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || fallback;
}

let renderId = 0;
// mermaid.initialize é global; render() é assíncrono — serializa para não misturar temas.
let queue: Promise<unknown> = Promise.resolve();

function renderDiagram(code: string): Promise<string> {
  const job = queue.then(async () => {
    const mermaid = await loadMermaid();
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
    const id = `rm-mmd-${++renderId}`;
    try {
      return (await mermaid.render(id, code)).svg;
    } finally {
      document.getElementById(`d${id}`)?.remove(); // mermaid deixa lixo no body em caso de erro
    }
  });
  queue = job.catch(() => undefined);
  return job;
}

function useTheme(): string {
  const [theme, setTheme] = useState(() => document.documentElement.dataset.theme ?? "");
  useEffect(() => {
    const obs = new MutationObserver(() => setTheme(document.documentElement.dataset.theme ?? ""));
    obs.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    return () => obs.disconnect();
  }, []);
  return theme;
}

export default function MermaidBlock({ code, fallback }: { code: string; fallback: React.ReactNode }) {
  const { t } = useT();
  const theme = useTheme();
  const [svg, setSvg] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  const last = useRef("");

  useEffect(() => {
    let cancelled = false;
    setFailed(false);
    renderDiagram(code).then(
      (s) => { if (!cancelled) { last.current = s; setSvg(s); } },
      () => { if (!cancelled) setFailed(true); },
    );
    return () => { cancelled = true; };
  }, [code, theme]);

  if (failed) return <>{fallback}</>;
  if (svg === null) return <div className="rm-mermaid rm-loading">{t("common.diagram.rendering")}</div>;
  return <div className="rm-mermaid" dangerouslySetInnerHTML={{ __html: svg }} />;
}
