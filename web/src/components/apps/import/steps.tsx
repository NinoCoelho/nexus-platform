// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useCallback, useMemo, useState } from "react";
import { ChevronDown, ChevronRight, File, FileSpreadsheet, FileText, Folder, Package, TriangleAlert } from "lucide-react";
import type { ImportCsvInfo, ImportTreeNode } from "../api/vault";
import { useT, fmtBytes, fmtNumber } from "../../../i18n";

export const SOURCE_LABELS: Record<string, string> = { chatgpt: "ChatGPT", claude: "Claude", gemini: "Gemini" };

function collectPaths(node: ImportTreeNode): string[] {
  const paths = [node.path];
  for (const c of node.children ?? []) paths.push(...collectPaths(c));
  return paths;
}

function FileIcon({ node }: { node: ImportTreeNode }) {
  if (node.type === "dir") return <Folder size={14} />;
  const ext = node.name.split(".").pop()?.toLowerCase() ?? "";
  if (["md", "mdx", "markdown", "txt"].includes(ext)) return <FileText size={14} />;
  if (["csv", "tsv"].includes(ext)) return <FileSpreadsheet size={14} />;
  if (["zip", "tar", "gz"].includes(ext)) return <Package size={14} />;
  return <File size={14} />;
}

// ── 1. Seleção de arquivos ───────────────────────────────────────────────────

export function FileSelectStep({ tree, checkedPaths, onCheck, fileCount, totalSize }: {
  tree: ImportTreeNode[];
  checkedPaths: Set<string>;
  onCheck: (paths: Set<string>) => void;
  fileCount: number;
  totalSize: number;
}) {
  const { t } = useT();
  const allPaths = useMemo(() => tree.flatMap(collectPaths), [tree]);
  const allChecked = allPaths.every((p) => checkedPaths.has(p));

  const toggle = useCallback((node: ImportTreeNode) => {
    const next = new Set(checkedPaths);
    if (node.type === "dir" && node.children) {
      const all = collectPaths(node);
      const allIn = all.every((p) => next.has(p));
      for (const p of all) { if (allIn) next.delete(p); else next.add(p); }
    } else if (next.has(node.path)) next.delete(node.path);
    else next.add(node.path);
    onCheck(next);
  }, [checkedPaths, onCheck]);

  return (
    <div className="ax-imp-select">
      <div className="ax-imp-select-head">
        <button className="link" onClick={() => onCheck(allChecked ? new Set() : new Set(allPaths))}>
          {allChecked ? t("apps.import.deselectAll") : t("apps.import.selectAll")}
        </button>
        <span className="ax-imp-muted">{t("apps.import.filesTotal", { n: fileCount, size: fmtBytes(totalSize) })}</span>
      </div>
      <div className="ax-imp-tree" role="tree">
        {tree.map((n) => (
          <TreeNode key={n.path} node={n} depth={0} checked={checkedPaths} onToggle={toggle} />
        ))}
      </div>
    </div>
  );
}

function TreeNode({ node, depth, checked, onToggle }: {
  node: ImportTreeNode;
  depth: number;
  checked: Set<string>;
  onToggle: (node: ImportTreeNode) => void;
}) {
  const { t } = useT();
  const [open, setOpen] = useState(depth < 1);
  const childPaths = node.children ? collectPaths(node) : [];
  const n = childPaths.filter((p) => checked.has(p)).length;
  const indeterminate = childPaths.length > 0 && n > 0 && n < childPaths.length;
  return (
    <div>
      <div className="ax-imp-row" style={{ paddingLeft: depth * 20 + 8 }} onClick={() => onToggle(node)}>
        {node.type === "dir" ? (
          <button
            className="ax-imp-caret"
            aria-label={open ? t("apps.import.collapse") : t("apps.import.expand")}
            onClick={(e) => { e.stopPropagation(); setOpen(!open); }}
          >
            {open ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
          </button>
        ) : <span className="ax-imp-caret" />}
        <input
          type="checkbox"
          aria-label={node.name}
          checked={checked.has(node.path) || indeterminate}
          ref={(el) => { if (el) el.indeterminate = indeterminate; }}
          onChange={() => onToggle(node)}
          onClick={(e) => e.stopPropagation()}
        />
        <span className="ax-imp-icon"><FileIcon node={node} /></span>
        <span className="ax-imp-name">{node.name}</span>
        {node.type === "file" && node.size != null && <span className="ax-imp-size">{fmtBytes(node.size)}</span>}
      </div>
      {open && node.children?.map((c) => (
        <TreeNode key={c.path} node={c} depth={depth + 1} checked={checked} onToggle={onToggle} />
      ))}
    </div>
  );
}

// ── 2. Formato de exportação ─────────────────────────────────────────────────

export function ExportFormatStep({ format, count, mode, onChange }: {
  format: string;
  count: number;
  mode: "conversations" | "raw";
  onChange: (m: "conversations" | "raw") => void;
}) {
  const { t } = useT();
  const label = SOURCE_LABELS[format] || format;
  const opts: { id: "conversations" | "raw"; title: string; desc: string }[] = [
    { id: "conversations", title: t("apps.import.asConversations"), desc: t("apps.import.asConversationsDesc") },
    { id: "raw", title: t("apps.import.asRaw"), desc: t("apps.import.asRawDesc") },
  ];
  return (
    <div className="ax-imp-stack">
      <div className="ax-imp-banner">
        <Package size={20} />
        <div>
          <div className="ax-imp-strong">{t("apps.import.exportDetected", { label, n: count })}</div>
          <div className="ax-imp-muted">{t("apps.import.exportContains", { label })}</div>
        </div>
      </div>
      {opts.map((o) => (
        <label key={o.id} className={`ax-imp-option${mode === o.id ? " on" : ""}`}>
          <input type="radio" name="ax-export-mode" checked={mode === o.id} onChange={() => onChange(o.id)} />
          <div>
            <div className="ax-imp-strong">{o.title}</div>
            <div className="ax-imp-muted">{o.desc}</div>
          </div>
        </label>
      ))}
    </div>
  );
}

// ── 3. Opções de CSV ─────────────────────────────────────────────────────────

export function CsvOptionsStep({ csvs, modes, onChange }: {
  csvs: ImportCsvInfo[];
  modes: Record<string, "as_is" | "app">;
  onChange: (m: Record<string, "as_is" | "app">) => void;
}) {
  const { t } = useT();
  return (
    <div className="ax-imp-stack">
      <div className="ax-imp-strong">{t("apps.import.csvDetected")}</div>
      <div className="ax-imp-muted">{t("apps.import.csvChoose")}</div>
      <table className="ax-imp-table">
        <thead>
          <tr><th>{t("apps.import.colFile")}</th><th>{t("apps.import.colColumns")}</th><th>{t("apps.import.colRows")}</th><th>{t("apps.import.colSize")}</th><th>{t("apps.import.colAction")}</th></tr>
        </thead>
        <tbody>
          {csvs.map((c) => (
            <tr key={c.path}>
              <td title={c.path}>{c.name}</td>
              <td>{c.column_count}</td>
              <td>~{fmtNumber(c.estimated_rows)}</td>
              <td>{fmtBytes(c.size)}</td>
              <td>
                <select
                  className="ax-imp-select-ctl"
                  aria-label={t("apps.import.actionFor", { name: c.name })}
                  value={modes[c.path] || "as_is"}
                  onChange={(e) => onChange({ ...modes, [c.path]: e.target.value as "as_is" | "app" })}
                >
                  <option value="as_is">{t("apps.import.asIs")}</option>
                  <option value="app">{t("apps.import.asApp")}</option>
                </select>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {csvs.some((c) => modes[c.path] === "app") && (
        <div className="ax-imp-note">
          {t("apps.import.csvAppNote")}
        </div>
      )}
    </div>
  );
}

// ── 4. Processamento + destino ───────────────────────────────────────────────

export function ProcessStep(p: {
  prompt: string;
  onPromptChange: (v: string) => void;
  keepOriginals: boolean;
  onKeepOriginalsChange: (v: boolean) => void;
  destDir: string;
  onDestDirChange: (v: string) => void;
  fileCount: number;
}) {
  const { t } = useT();
  return (
    <div className="ax-imp-stack">
      <label className="ax-imp-strong" htmlFor="ax-imp-prompt">{t("apps.import.promptLabel")}</label>
      <textarea
        id="ax-imp-prompt"
        className="ax-imp-textarea"
        value={p.prompt}
        onChange={(e) => p.onPromptChange(e.target.value)}
        placeholder={t("apps.import.promptPh")}
        rows={3}
      />
      <div className="ax-imp-muted">{t("apps.import.promptEmpty")}</div>
      {p.prompt.trim() && (
        <>
          <div className="ax-imp-banner ax-imp-warn">
            <TriangleAlert size={18} />
            <div>
              <div>{t("apps.import.perFile", { n: p.fileCount })}</div>
              <div className="ax-imp-muted">{t("apps.import.cloudWarn")}</div>
              <div className="ax-imp-muted">{t("apps.import.noReasoning")}</div>
            </div>
          </div>
          <label className="ax-imp-check">
            <input type="checkbox" checked={p.keepOriginals} onChange={(e) => p.onKeepOriginalsChange(e.target.checked)} />
            {t("apps.import.keepOriginals")}
          </label>
        </>
      )}
      <label className="ax-imp-strong" htmlFor="ax-imp-dest">{t("apps.import.destFolder")}</label>
      <input
        id="ax-imp-dest"
        className="ax-imp-input"
        value={p.destDir}
        onChange={(e) => p.onDestDirChange(e.target.value)}
        placeholder={t("apps.import.destPh")}
      />
    </div>
  );
}

// ── 5. Confirmação ───────────────────────────────────────────────────────────

export function ConfirmStep(p: {
  fileCount: number;
  totalSize: number;
  processPrompt: string;
  csvApps: string[];
  exportFormat?: { format: string; conversation_count: number } | null;
  exportMode: "conversations" | "raw";
  destDir: string;
  keepOriginals: boolean;
}) {
  const { t } = useT();
  const items: { label: string; value: string }[] = [
    { label: t("apps.import.sumFiles"), value: t("apps.import.sumFilesValue", { n: p.fileCount, size: fmtBytes(p.totalSize) }) },
  ];
  if (p.processPrompt.trim()) {
    items.push({ label: t("apps.import.sumProcess"), value: p.keepOriginals ? t("apps.import.sumKeep") : t("apps.import.sumReplace") });
  }
  if (p.csvApps.length > 0) {
    items.push({ label: t("apps.import.sumCsv"), value: t("apps.import.sumCsvValue", { n: p.csvApps.length }) });
  }
  if (p.exportFormat && p.exportMode === "conversations") {
    items.push({
      label: t("apps.import.sumConversations"),
      value: t("apps.import.sumConversationsValue", { n: p.exportFormat.conversation_count, source: SOURCE_LABELS[p.exportFormat.format] || p.exportFormat.format }),
    });
  }
  items.push({ label: t("apps.import.sumDest"), value: p.destDir ? `vault/${p.destDir}/` : "vault/" });
  return (
    <div className="ax-imp-stack">
      <div className="ax-imp-strong">{t("apps.import.ready")}</div>
      <dl className="ax-imp-dl">
        {items.map((it) => (
          <div key={it.label} className="ax-imp-dl-row">
            <dt>{it.label}</dt>
            <dd>{it.value}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}
