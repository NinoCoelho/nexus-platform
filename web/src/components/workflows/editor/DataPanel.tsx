// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useMemo, useState } from "react";
import { useT } from "../../../i18n";
import { Button } from "../../Button";
import { DRAG_TYPE, insertIntoActive } from "./dataMap";
import { type DataSource, type PathNode, joinPath, normPath, tokenOf } from "./variables";
import "../../../styles/editor.css";

interface Props {
  sources: DataSource[];
  /** Runs the workflow up to this step so upstream outputs become real data. */
  onRunUpTo: () => void;
  runDisabled?: boolean;
}

const MAX_ITEMS = 20;
const shortVal = (v: unknown) => {
  if (v === undefined) return "";
  const s = typeof v === "string" ? v : JSON.stringify(v);
  return s.length > 80 ? `${s.slice(0, 80)}…` : s;
};

function useDragInsert() {
  const { t } = useT();
  const [notice, setNotice] = useState(false);
  const insert = (token: string) => { setNotice(!insertIntoActive(token)); };
  const dragProps = (token: string) => ({
    draggable: true,
    onDragStart: (e: React.DragEvent) => {
      e.dataTransfer.setData(DRAG_TYPE, token);
      e.dataTransfer.setData("text/plain", token);
      e.dataTransfer.effectAllowed = "copy";
    },
  });
  return { insert, dragProps, notice, noticeText: t("workflows.ed.data.noField") };
}
type Drag = ReturnType<typeof useDragInsert>;

function Row({ name, path, value, type, drag }: { name: string; path: string; value?: unknown; type: string; drag: Drag }) {
  const token = tokenOf(path);
  return (
    <div className="jt-row dp-node" role="button" tabIndex={0} title={token} {...drag.dragProps(token)}
      onClick={() => drag.insert(token)} onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); drag.insert(token); } }}>
      <span className="jt-key">{name}</span>
      {value !== undefined ? <span className={`jt-${value === null ? "null" : typeof value}`}>{" "}{shortVal(value)}</span> : <span className="dp-type">{type}</span>}
    </div>
  );
}

function Node({ name, value, path, depth, drag }: { name: string; value: unknown; path: string; depth: number; drag: Drag }) {
  const { t } = useT();
  if (value === null || typeof value !== "object") return <Row name={name} path={path} value={value} type={typeof value} drag={drag} />;
  const isArr = Array.isArray(value);
  const entries: [string | number, unknown][] = isArr ? (value as unknown[]).slice(0, MAX_ITEMS).map((v, i) => [i, v]) : Object.entries(value as Record<string, unknown>);
  if (entries.length === 0) return <Row name={name} path={path} value={isArr ? "[]" : "{}"} type={isArr ? "array" : "object"} drag={drag} />;
  const token = tokenOf(path);
  return (
    <details className="jt-node" open={depth < 1}>
      <summary className="dp-node" title={token} {...drag.dragProps(token)}>
        <span className="jt-key" onClick={(e) => { e.preventDefault(); drag.insert(token); }}>{name}</span>
        <span className="jt-sum"> {isArr ? "[" : "{"} {t("workflows.ed.json.items", { n: entries.length })} {isArr ? "]" : "}"}</span>
      </summary>
      <div className="jt-children">
        {entries.map(([k, v]) => <Node key={k} name={String(k)} value={v} path={joinPath(path, k)} depth={depth + 1} drag={drag} />)}
      </div>
    </details>
  );
}

const rel = (src: DataSource, n: PathNode) => n.path.slice(src.prefix.length).replace(/^\./, "") || src.label;

/** Everything the step can read, per source (trigger, then upstream steps): click or drag a node to map it. */
export function DataPanel({ sources, onRunUpTo, runDisabled }: Props) {
  const { t } = useT();
  const [open, setOpen] = useState(true);
  const [view, setView] = useState<"tree" | "table">("tree");
  const [q, setQ] = useState("");
  const drag = useDragInsert();
  const needle = normPath(q).toLowerCase();
  const lacksData = sources.some((s) => s.origin === "schema");
  const rows = useMemo(() => sources.flatMap((s) => s.paths.filter((n) => n.leaf && (!needle || normPath(n.path).toLowerCase().includes(needle))).map((n) => ({ s, n }))), [sources, needle]);

  return (
    <section className="dp" aria-label={t("workflows.ed.data.title")}>
      <div className="dp-head">
        <button type="button" className="dp-toggle" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
          <span aria-hidden="true">{open ? "▾" : "▸"}</span> {t("workflows.ed.data.title")}
        </button>
        {open && (
          <div className="seg" role="group" aria-label={t("workflows.ed.data.title")}>
            <button type="button" className={view === "tree" ? "active" : ""} aria-pressed={view === "tree"} onClick={() => setView("tree")}>{t("workflows.ed.data.tree")}</button>
            <button type="button" className={view === "table" ? "active" : ""} aria-pressed={view === "table"} onClick={() => setView("table")}>{t("workflows.ed.data.table")}</button>
          </div>
        )}
      </div>
      {open && (
        <div className="dp-body">
          <input className="input cbx-search" type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder={t("workflows.ed.data.search")} aria-label={t("workflows.ed.data.search")} />
          <p className="help">{t("workflows.ed.data.hint")}</p>
          {drag.notice && <p className="error-text" role="status">{drag.noticeText}</p>}
          {sources.length === 0 && <p className="cbx-empty">{t("workflows.ed.varNone")}</p>}
          {lacksData && <div><Button size="compact" onClick={onRunUpTo} disabled={runDisabled}>{t("workflows.ed.data.runUpTo")}</Button></div>}
          {view === "table"
            ? (rows.length > 0 && (
              <div className="dp-tablewrap">
                <table className="dp-table">
                  <thead><tr><th>{t("workflows.ed.data.colSource")}</th><th>{t("workflows.ed.data.colPath")}</th><th>{t("workflows.ed.data.colType")}</th><th>{t("workflows.ed.data.colValue")}</th></tr></thead>
                  <tbody>
                    {rows.map(({ s, n }) => (
                      <tr key={n.path} className="dp-node" title={tokenOf(n.path)} {...drag.dragProps(tokenOf(n.path))} onClick={() => drag.insert(tokenOf(n.path))}>
                        <td>{s.label}</td><td className="mono">{rel(s, n)}</td><td>{n.type}</td><td className="mono">{shortVal(n.sample)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ))
            : sources.map((s) => {
              const hits = needle ? s.paths.filter((n) => n.leaf && normPath(n.path).toLowerCase().includes(needle)) : null;
              if (hits && hits.length === 0) return null;
              return (
                <div key={s.id} className="dp-src">
                  <div className="dp-srchead"><span className="mono">{s.label}</span><span className={`dp-badge ${s.origin}`}>{t(`workflows.ed.data.origin.${s.origin}`)}</span></div>
                  {hits ? hits.map((n) => <Row key={n.path} name={rel(s, n)} path={n.path} value={n.sample} type={n.type} drag={drag} />)
                    : s.origin === "schema" ? s.paths.map((n) => <Row key={n.path} name={rel(s, n)} path={n.path} type={n.type} drag={drag} />)
                    : <Node name={s.label} value={s.sample} path={s.prefix} depth={0} drag={drag} />}
                </div>
              );
            })}
          {view === "table" && rows.length === 0 && sources.length > 0 && <p className="cbx-empty">{t("workflows.ed.data.empty")}</p>}
        </div>
      )}
    </section>
  );
}
