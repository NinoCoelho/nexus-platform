// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useEffect, useMemo, useRef, useState } from "react";
import { useT } from "../../../i18n";
import { Badge, Dialog } from "../../ui";
import type { CatalogAction, Connector, RecommendedMcp } from "../api";
import { iconFor } from "./FlowCanvas";
import "../../../styles/editor.css";

interface Props {
  open: boolean;
  catalog: Connector[];
  /** Servidores MCP sugeridos ainda não configurados (lista curada do catálogo). */
  recommended?: RecommendedMcp[];
  onPick: (connector: Connector, action: CatalogAction) => void;
  onClose: () => void;
}

const CATS: Connector["category"][] = ["native", "tools", "mcp"];

/** Modal de busca: o que esta etapa faz? Nativos, ferramentas do agente e um grupo por servidor MCP. */
export function StepPicker({ open, catalog, recommended = [], onPick, onClose }: Props) {
  const { t } = useT();
  const [q, setQ] = useState("");
  const [idx, setIdx] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => { if (open) { setQ(""); setIdx(0); } }, [open]);

  const rows = useMemo(() => {
    const s = q.trim().toLowerCase();
    const out: { c: Connector; a: CatalogAction; disabled: boolean }[] = [];
    for (const cat of CATS) {
      for (const c of catalog.filter((x) => x.category === cat)) {
        for (const a of c.actions) {
          if (s && !`${c.name} ${a.label} ${a.description}`.toLowerCase().includes(s)) continue;
          out.push({ c, a, disabled: c.kind === "mcp" && c.connected === false });
        }
      }
    }
    return out;
  }, [catalog, q]);
  const empty = useMemo(() => catalog.filter((c) => c.kind === "mcp" && c.actions.length === 0), [catalog]);
  /** Curados que ainda não têm servidor configurado (caso por substring no nome). */
  const recs = useMemo(() => {
    const names = catalog.filter((c) => c.kind === "mcp").map((c) => c.name.toLowerCase());
    return recommended.filter((r) => !r.match.some((m) => names.some((n) => n.includes(m.toLowerCase()))));
  }, [catalog, recommended]);
  const label = (c: Connector) => (c.category === "native" ? t("workflows.ed.picker.native") : c.category === "tools" ? `${t("workflows.ed.picker.tools")} · ${c.name}` : `MCP · ${c.name}`);
  const pick = (i: number) => { const r = rows[i]; if (r && !r.disabled) onPick(r.c, r.a); };
  let last = "";

  return (
    <Dialog open={open} title={t("workflows.ed.picker.title")} onClose={onClose} wide>
      <input ref={input} autoFocus className="input" value={q} placeholder={t("workflows.ed.picker.search")} aria-label={t("workflows.ed.picker.search")}
        onChange={(e) => { setQ(e.target.value); setIdx(0); }}
        onKeyDown={(e) => {
          if (e.key === "ArrowDown") { e.preventDefault(); setIdx((i) => Math.min(i + 1, rows.length - 1)); }
          else if (e.key === "ArrowUp") { e.preventDefault(); setIdx((i) => Math.max(i - 1, 0)); }
          else if (e.key === "Enter") { e.preventDefault(); pick(idx); }
        }} />
      <ul className="stp-list" role="listbox" aria-label={t("workflows.ed.picker.title")}>
        {rows.map((r, i) => {
          const head = label(r.c);
          const g = head !== last ? <li className="cbx-group" role="presentation" key={`g${i}`}>{head}{r.c.kind === "mcp" && r.c.connected === false ? ` · ${t("workflows.ed.picker.disconnected")}` : ""}</li> : null;
          last = head;
          const I = iconFor(r.c.icon);
          return (
            <span key={`${r.c.id}:${r.a.id}`} style={{ display: "contents" }}>
              {g}
              <li role="option" aria-selected={i === idx} aria-disabled={r.disabled || undefined}
                className={`stp-item ${i === idx ? "active" : ""} ${r.disabled ? "disabled" : ""}`}
                onMouseEnter={() => setIdx(i)} onClick={() => pick(i)}>
                <I size={16} aria-hidden />
                <span className="stp-text"><strong>{r.a.label}</strong>{r.a.description && <small>{r.a.description}</small>}</span>
                {r.a.mutating && r.c.category !== "native" && <Badge tone="warning">{t("workflows.ed.picker.changes")}</Badge>}
              </li>
            </span>
          );
        })}
        {rows.length === 0 && <li className="cbx-empty">{t("workflows.ed.noResults")}</li>}
      </ul>
      {!q && recs.length > 0 && (
        <div className="stp-rec" aria-label={t("workflows.ed.picker.recommended")}>
          <div className="cbx-group">{t("workflows.ed.picker.recommended")}</div>
          <ul>
            {recs.map((r) => {
              const I = iconFor(r.icon);
              return (
                <li key={r.id} className="stp-item rec">
                  <I size={16} aria-hidden />
                  <span className="stp-text"><strong>{r.name}</strong><small>{r.description}</small></span>
                  <code className="stp-host">{r.host}</code>
                </li>
              );
            })}
          </ul>
          <p className="help">{t("workflows.ed.picker.recHint")}</p>
        </div>
      )}
      {!q && empty.length > 0 && <p className="help">{t("workflows.ed.picker.emptyMcp", { names: empty.map((c) => c.name).join(", ") })}</p>}
    </Dialog>
  );
}
