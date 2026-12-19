// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useEffect, useMemo, useState } from "react";
import { X } from "lucide-react";
import { getVaultTree, type VaultNode } from "../apps/api/vault";
import { errorMessage, useT } from "../../i18n";

const LIMIT = 80;

/** Seletor de caminhos do vault (árvore de `/vault/tree`, filtro por texto). Um ou vários arquivos, ou uma pasta. */
export default function VaultPicker({ value, onChange, kind = "file", multiple = false, label, accept, withFolders = false }: {
  value: string[];
  onChange: (v: string[]) => void;
  kind?: "file" | "dir";
  multiple?: boolean;
  label: string;
  /** Extensões compatíveis (minúsculas, com ponto). Sem isso, lista todo arquivo do vault. */
  accept?: string[];
  /** Com `multiple`: mostra pastas que contêm arquivos compatíveis; clicar adiciona todos de uma vez. */
  withFolders?: boolean;
}) {
  const { t } = useT();
  const [nodes, setNodes] = useState<VaultNode[] | null>(null);
  const [err, setErr] = useState("");
  const [q, setQ] = useState("");

  useEffect(() => {
    let off = false;
    getVaultTree().then((n) => { if (!off) setNodes(n); }).catch((e) => { if (!off) setErr(errorMessage(e)); });
    return () => { off = true; };
  }, []);

  const compatible = useMemo(() => {
    const ok = (p: string) => !accept || accept.some((e) => p.toLowerCase().endsWith(e));
    return (nodes ?? []).filter((n) => n.type === "file" && ok(n.path) && !n.path.split("/").some((s) => s.startsWith(".") || s === "_system"));
  }, [nodes, accept]);

  const needle = q.trim().toLowerCase();
  const shown = useMemo(() => {
    if (kind === "dir") return (nodes ?? []).filter((n) => n.type === "dir" && (!needle || n.path.toLowerCase().includes(needle))).slice(0, LIMIT);
    return compatible.filter((n) => !needle || n.path.toLowerCase().includes(needle)).slice(0, LIMIT);
  }, [nodes, compatible, needle, kind]);

  // Pastas com arquivos compatíveis (contagem recursiva), para adicionar tudo de uma vez.
  const folders = useMemo(() => {
    if (!withFolders || !multiple || kind !== "file") return [] as { path: string; files: string[] }[];
    const m = new Map<string, string[]>();
    for (const n of compatible) {
      const parts = n.path.split("/");
      for (let i = 1; i < parts.length; i++) {
        const d = parts.slice(0, i).join("/");
        (m.get(d) ?? m.set(d, []).get(d)!).push(n.path);
      }
    }
    return [...m].map(([path, files]) => ({ path, files }))
      .filter((f) => !needle || f.path.toLowerCase().includes(needle))
      .sort((a, b) => a.path.localeCompare(b.path)).slice(0, 20);
  }, [compatible, withFolders, multiple, kind, needle]);

  const addAll = (files: string[]) => onChange([...new Set([...value, ...files.slice(0, 50)])]);

  const toggle = (p: string) => {
    if (!multiple) return onChange([p]);
    onChange(value.includes(p) ? value.filter((x) => x !== p) : [...value, p]);
  };

  return (
    <div className="de-picker">
      {value.length > 0 && (
        <ul className="de-chips" aria-label={label}>
          {value.map((p) => (
            <li key={p} className="de-chip">
              <code>{p}</code>
              <button type="button" onClick={() => onChange(value.filter((x) => x !== p))} aria-label={t("dashboards.picker.remove", { path: p })}><X size={11} /></button>
            </li>
          ))}
        </ul>
      )}
      <input className="input" value={q} onChange={(e) => setQ(e.target.value)} placeholder={t("dashboards.picker.filter")} aria-label={label} />
      {err && <p className="de-err" role="alert">{err}</p>}
      <ul className="de-picker-list" role="listbox" aria-label={label} aria-multiselectable={multiple}>
        {folders.map((f) => (
          <li key={"d:" + f.path} role="option" aria-selected={f.files.every((x) => value.includes(x))}>
            <button type="button" className="is-folder" onClick={() => addAll(f.files)}>
              {f.path}/ <small>{t("dashboards.picker.addFolder", { n: f.files.length })}</small>
            </button>
          </li>
        ))}
        {nodes && shown.length === 0 && folders.length === 0 && <li className="de-picker-empty">{t("dashboards.picker.empty")}</li>}
        {shown.map((n) => (
          <li key={n.path} role="option" aria-selected={value.includes(n.path)}>
            <button type="button" className={value.includes(n.path) ? "is-on" : ""} onClick={() => toggle(n.path)}>{n.path}</button>
          </li>
        ))}
      </ul>
    </div>
  );
}
