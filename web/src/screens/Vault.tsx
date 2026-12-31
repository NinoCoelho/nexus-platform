// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { isStandalone } from "../edition";
import { useCallback, useEffect, useMemo, useState, type ReactElement } from "react";
import { api } from "../api";
import { fetchSessionsOverview } from "../apiSessions";
import { Button } from "../components/Button";
import { Input } from "../components/Input";
import { ConfirmDialog, Dialog, toast } from "../components/ui";
import { appFetch } from "../components/apps/http";
import FilePreview from "../components/vault/FilePreview";
import MarkdownEditor from "../components/markdown/MarkdownEditor";
import LinksPanel from "../components/vault/LinksPanel";
import HistoryPanel from "../components/vault/HistoryPanel";
import DispatchDialog from "../components/vault/DispatchDialog";
import PublishWidgetDialog from "../components/dashboards/PublishWidgetDialog";
import { useDashboardsAllowed } from "../components/dashboards/useDashboardsAllowed";
import PublishKbDialog from "../components/vault/PublishKbDialog";
import VisualizeDialog from "../components/vault/VisualizeDialog";
import { insertAfterTable, type MdTable } from "../components/markdown/chartSpec";
import { PathDialog } from "../components/vault/FolderDialogs";
import { previewKind } from "../components/vault/highlight";
import "../components/vault/vault.css";
import { vaultLinkFor } from "../vaultLink";
import { RichMarkdown } from "../components/markdown/RichMarkdown";
import VaultAppView from "../components/vault/VaultAppView";
import { APP_KINDS, detectVaultKind } from "../components/vault/kind";
import { useImportFlow } from "../components/apps/import/launcher";
import "../styles/vault.css";
import { errorMessage, fmtDate as fmtLocalDate, getLang, LOCALES, useT } from "../i18n";
import { useConfirm } from "../hooks/useConfirm";

type TreeEntry = { path: string; type: "file" | "dir"; size: number; mtime: number };
type SearchResult = { path: string; snippet?: string };

/** Renderiza o snippet do FTS5 (`<mark>…</mark>`) como elementos React — sem innerHTML. */
function Snippet({ text }: { text: string }) {
  const parts = text.replace(/\s+/g, " ").split(/<\/?mark>/);
  return <>{parts.map((p, i) => (i % 2 ? <mark key={i}>{p}</mark> : p))}</>;
}
type NoteMeta = {
  title?: string;
  tags?: string[];
  created?: string;
  updated?: string;
  source?: string;
};

/** "2026-12-14" → data no idioma corrente; outros formatos passam como vieram. */
function fmtDate(v?: string): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(v ?? ""));
  return m ? fmtLocalDate(new Date(+m[1], +m[2] - 1, +m[3])) : String(v ?? "");
}

function toMeta(fm: unknown): NoteMeta {
  if (!fm || typeof fm !== "object") return {};
  const o = fm as Record<string, unknown>;
  const str = (k: string) => (o[k] == null ? undefined : String(o[k]));
  const tags = Array.isArray(o.tags) ? o.tags.map(String).filter(Boolean) : [];
  return { title: str("title"), tags, created: str("created"), updated: str("updated"), source: str("source") };
}
type Node = { name: string; path: string; dirs: Node[]; files: TreeEntry[] };

const EXPANDED_KEY = "nxp_vault_expanded";

/** Nested tree built from the flat /vault/tree list (implicit folders
 * in file paths also become nodes). Folders first, by name. */
function buildTree(entries: TreeEntry[]): Node {
  const root: Node = { name: "", path: "", dirs: [], files: [] };
  const byPath = new Map<string, Node>([["", root]]);
  const ensure = (path: string): Node => {
    const hit = byPath.get(path);
    if (hit) return hit;
    const cut = path.lastIndexOf("/");
    const parent = ensure(cut === -1 ? "" : path.slice(0, cut));
    const node: Node = { name: path.slice(cut + 1), path, dirs: [], files: [] };
    parent.dirs.push(node);
    byPath.set(path, node);
    return node;
  };
  for (const e of entries) {
    if (e.type === "dir") ensure(e.path);
    else {
      const cut = e.path.lastIndexOf("/");
      ensure(cut === -1 ? "" : e.path.slice(0, cut)).files.push(e);
    }
  }
  const sort = (n: Node) => {
    n.dirs.sort((a, b) => a.name.localeCompare(b.name, LOCALES[getLang()]));
    n.files.sort((a, b) => a.path.localeCompare(b.path, LOCALES[getLang()]));
    n.dirs.forEach(sort);
  };
  sort(root);
  return root;
}

/** Folders that contain the path (to expand down to an open file). */
function ancestors(path: string): string[] {
  const parts = path.split("/").slice(0, -1);
  return parts.map((_, i) => parts.slice(0, i + 1).join("/"));
}

function loadExpanded(): Set<string> {
  try {
    const raw = JSON.parse(localStorage.getItem(EXPANDED_KEY) ?? "[]");
    return new Set(Array.isArray(raw) ? raw.filter((x) => typeof x === "string") : []);
  } catch {
    return new Set();
  }
}

const DRAG_MIME = "application/x-nexus-vault-path";
const baseName = (p: string) => p.split("/").pop() ?? p;
const fileLabel = (path: string) => (path.split("/").pop() ?? path).replace(/\.mdx?$/i, "");

export default function Vault({
  openPath,
  onConsumedOpenPath,
  onOpenInChat,
}: {
  /** Arquivo a abrir (popup do chat → "Abrir no Vault"); null quando nada pendente. */
  openPath?: string | null;
  onConsumedOpenPath?: () => void;
  /** The note's "Source conversation" → opens the session in Chat. */
  onOpenInChat?: (sessionId: string) => void;
} = {}) {
  const { t, lang } = useT();
  const [tree, setTree] = useState<TreeEntry[]>([]);
  const [expanded, setExpanded] = useState<Set<string>>(loadExpanded);
  const [sessionTitles, setSessionTitles] = useState<Map<string, string>>(new Map());
  const [sessionBots, setSessionBots] = useState<Map<string, string>>(new Map());
  const [meta, setMeta] = useState<NoteMeta>({});
  const [body, setBody] = useState<string | null>(null);
  const [vizTable, setVizTable] = useState<MdTable | null>(null);
  const [resultsInfo, setResultsInfo] = useState<{ tag: string } | { n: number }>({ n: 0 });
  const [moving, setMoving] = useState(false);
  const [movePath, setMovePath] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const [content, setContent] = useState<string | null>(null);
  const [binary, setBinary] = useState(false);
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState("");
  const [q, setQ] = useState("");
  const [results, setResults] = useState<SearchResult[]>([]);
  const [creating, setCreating] = useState(false);
  const [newPath, setNewPath] = useState("");
  const [error, setError] = useState("");
  const [tags, setTags] = useState<{ tag: string; count: number }[]>([]);
  const [fTag, setFTag] = useState("");
  const [fFolder, setFFolder] = useState("");
  const [folderSel, setFolderSel] = useState<string | null>(null);
  const [folderDlg, setFolderDlg] = useState<null | "new" | "rename">(null);
  const [folderDel, setFolderDel] = useState(false);
  const [dragTarget, setDragTarget] = useState<string | null>(null);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [dispatchOpen, setDispatchOpen] = useState(false);
  const [confirm, confirmEl] = useConfirm();
  const [publishOpen, setPublishOpen] = useState(false);
  const [dashPubOpen, setDashPubOpen] = useState(false);
  const dashboardsAllowed = useDashboardsAllowed();
  const [kbWritable, setKbWritable] = useState(false);
  const [linksKey, setLinksKey] = useState(0);

  const refreshTree = useCallback(async () => {
    const entries = await api<TreeEntry[]>("GET", "/api/vault/tree");
    setTree(Array.isArray(entries) ? entries : []);
  }, []);
  useEffect(() => { void refreshTree(); }, [refreshTree]);
  useEffect(() => {
    // the "Publish to KB" button only shows for those who can write to it (master / kb-editor)
    api<{ can_write: boolean }>("GET", "/kb/tree").then((r) => setKbWritable(!!r.can_write && !isStandalone())).catch(() => setKbWritable(false));
  }, []);
  useEffect(() => {
    api<{ tag: string; count: number }[]>("GET", "/api/vault/tags")
      .then((list) => setTags(Array.isArray(list) ? list : []))
      .catch(() => {});
  }, [tree]);
  const importFlow = useImportFlow(() => void refreshTree());
  const [dropOver, setDropOver] = useState(false);

  // eslint-disable-next-line react-hooks/exhaustive-deps
  const root = useMemo(() => buildTree(tree), [tree, lang]);

  useEffect(() => {
    localStorage.setItem(EXPANDED_KEY, JSON.stringify([...expanded]));
  }, [expanded]);

  // sessions/<sid> folders get the conversation title (label only: path unchanged).
  useEffect(() => {
    fetchSessionsOverview(500)
      .then((list) => {
        setSessionTitles(new Map(list.map((x) => [x.session_id, x.title])));
        setSessionBots(new Map(list.filter((x) => x.bot_name).map((x) => [x.session_id, x.bot_name as string])));
      })
      .catch(() => {});
  }, [tree]);

  /** Board/table write the file on their own: re-read before editing the raw markdown. */
  async function startEdit() {
    let text = content ?? "";
    if (selected && isApp) {
      try {
        const data = await api<{ content?: string }>("GET", `/api/vault/file?path=${encodeURIComponent(selected)}`);
        if (typeof data.content === "string") { text = data.content; setContent(text); }
      } catch (e) { setError(errorMessage(e)); return; }
    }
    setDraft(text);
    setEditing(true);
  }

  async function openFile(path: string) {
    setError("");
    try {
      const data = await api<Record<string, unknown>>("GET", `/api/vault/file?path=${encodeURIComponent(path)}`);
      setSelected(path);
      setExpanded((prev) => {
        const up = ancestors(path).filter((a) => !prev.has(a));
        return up.length ? new Set([...prev, ...up]) : prev;
      });
      setEditing(false);
      const isBinary = Boolean(data.binary);
      setBinary(isBinary);
      setContent(typeof data.content === "string" ? data.content : "");
      setMeta(toMeta(data.frontmatter));
      setBody(typeof data.body === "string" ? data.body : null);
    } catch (e) {
      setError(errorMessage(e));
    }
  }

  async function copyLink(path: string) {
    const url = vaultLinkFor(window.location.origin, path);
    const shared = /^Shared\/([^/]+)\//.exec(path)?.[1];
    try {
      await navigator.clipboard.writeText(url);
      toast(shared ? t("vault.link.copiedShared", { name: shared }) : t("vault.link.copiedPrivate"), "success");
    } catch {
      setError(t("vault.link.manual", { url })); // no clipboard on plain-http origins
    }
  }

  async function save() {
    if (!selected) return;
    setError("");
    try {
      await api("PUT", "/api/vault/file", { path: selected, content: draft });
      setEditing(false);
      void refreshTree();
      setLinksKey((k) => k + 1);
      await openFile(selected); // re-read: frontmatter/header reflect what was saved
    } catch (e) {
      setError(errorMessage(e));
    }
  }

  /** Grava os blocos ```chart escolhidos logo abaixo da tabela (linhas relativas ao texto renderizado). */
  async function addCharts(fences: string[]) {
    if (!selected || content === null || !vizTable || !fences.length) return;
    const shown = body ?? content;
    const off = body === null ? 0 : content.indexOf(body);
    if (off < 0) { toast(t("vault.chart.stale"), "error"); return; }
    const next = content.slice(0, off) + insertAfterTable(shown, vizTable, fences) + content.slice(off + shown.length);
    try {
      await api("PUT", "/api/vault/file", { path: selected, content: next });
      setVizTable(null);
      toast(t("vault.chart.added"), "success");
      await openFile(selected);
    } catch (e) {
      setError(errorMessage(e));
    }
  }

  async function remove() {
    if (!selected) return;
    if (!(await confirm({ title: t("vault.toolbar.delete"), message: t("vault.delete.confirm", { name: selected.split("/").pop() ?? selected }), confirmLabel: t("vault.toolbar.delete") }))) return;
    setError("");
    try {
      await api("DELETE", `/api/vault/file?path=${encodeURIComponent(selected)}`);
      setSelected(null);
      setContent(null);
      void refreshTree();
    } catch (e) {
      setError(errorMessage(e));
    }
  }

  async function create() {
    if (!newPath.trim()) return;
    setError("");
    try {
      await api("PUT", "/api/vault/file", { path: newPath.trim(), content: `# ${newPath.trim()}\n` });
      setCreating(false);
      setNewPath("");
      await refreshTree();
      void openFile(newPath.trim());
    } catch (e) {
      setError(errorMessage(e));
    }
  }

  async function search() {
    const term = q.trim();
    if (!term && !fTag && !fFolder) { setResults([]); return; }
    setError("");
    try {
      let list: SearchResult[];
      if (term) {
        const data = await api<{ results: SearchResult[] }>("GET", `/api/vault/search?q=${encodeURIComponent(term)}&limit=100&mode=hybrid`);
        list = Array.isArray(data.results) ? data.results : [];
      } else if (fTag) {
        list = [];
      } else {
        list = tree.filter((e) => e.type === "file").map((e) => ({ path: e.path }));
      }
      if (fTag) {
        const data = await api<{ files?: string[] }>("GET", `/api/vault/tags/${encodeURIComponent(fTag)}`);
        const files = new Set(data.files ?? []);
        list = term ? list.filter((r) => files.has(r.path)) : [...files].map((path) => ({ path }));
      }
      if (fFolder) list = list.filter((r) => r.path.startsWith(`${fFolder}/`));
      setResults(list);
      setResultsInfo(!term && fTag && !fFolder ? { tag: fTag } : { n: list.length });
    } catch (e) {
      setError(errorMessage(e));
    }
  }
  // filtros disparam a busca sozinhos
  useEffect(() => { if (fTag || fFolder) void search(); /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, [fTag, fFolder]);

  const showTag = (tag: string) => setFTag(tag);

  /** Moves a file or folder on the server and keeps the selection pointing at the same item. */
  async function moveItem(from: string, to: string) {
    if (!to || to === from || to.startsWith(`${from}/`)) return;
    setError("");
    try {
      await api("POST", "/api/vault/move", { from, to });
      await refreshTree();
      if (selected === from) await openFile(to);
      else if (selected?.startsWith(`${from}/`)) await openFile(to + selected.slice(from.length));
      if (folderSel === from) setFolderSel(to);
    } catch (e) {
      setError(errorMessage(e));
    }
  }

  async function move() {
    const target = movePath.trim().replace(/^\/+/, "");
    if (!selected || !target || target === selected) { setMoving(false); return; }
    setMoving(false);
    // move on the server: preserves binaries and large files (copy+delete
    // on the front end wrote truncated/empty content and deleted the original)
    await moveItem(selected, target);
  }

  async function createFolder(path: string) {
    setFolderDlg(null);
    setError("");
    try {
      await api("POST", "/api/vault/folder", { path });
      await refreshTree();
      setExpanded((prev) => new Set([...prev, ...ancestors(`${path}/x`)]));
      setFolderSel(path);
    } catch (e) {
      setError(errorMessage(e));
    }
  }

  async function renameFolder(path: string) {
    setFolderDlg(null);
    if (folderSel) await moveItem(folderSel, path);
  }

  async function deleteFolder() {
    if (!folderSel) return;
    setError("");
    try {
      await api("DELETE", `/api/vault/file?path=${encodeURIComponent(folderSel)}&recursive=true`);
      if (selected?.startsWith(`${folderSel}/`)) { setSelected(null); setContent(null); }
      setFolderSel(null);
      await refreshTree();
    } catch (e) {
      setError(errorMessage(e));
    }
  }

  async function exportPdf() {
    if (!selected) return;
    try {
      const r = await appFetch(`/api/vault/export/pdf?path=${encodeURIComponent(selected)}`);
      if (!r.ok) {
        let msg = `HTTP ${r.status}`;
        try {
          const body: unknown = await r.json();
          const detail = (body as { detail?: unknown })?.detail;
          if (typeof detail === "string" && detail) msg = detail;
        } catch { /* corpo não-JSON */ }
        throw new Error(msg);
      }
      const url = URL.createObjectURL(await r.blob());
      const a = document.createElement("a");
      a.href = url;
      a.download = baseName(selected).replace(/\.[^.]+$/, "") + ".pdf";
      a.click();
      URL.revokeObjectURL(url);
    } catch (e) {
      setError(t("vault.error.exportPdf", { error: errorMessage(e) }));
    }
  }

  function printNote() {
    const el = document.querySelector(".vault-content");
    if (!el) return;
    // Hidden same-origin iframe (srcdoc): never blocked like a popup, and the sandbox
    // (no allow-scripts) keeps any markup from the note inert.
    const esc = (s: string) =>
      s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#39;");
    const css = getComputedStyle(document.body);
    const frame = document.createElement("iframe");
    frame.setAttribute("sandbox", "allow-same-origin allow-modals");
    frame.setAttribute("aria-hidden", "true");
    frame.style.cssText = "position:fixed;right:0;bottom:0;width:0;height:0;border:0;visibility:hidden";
    const cleanup = () => frame.remove();
    frame.onload = () => {
      try {
        const w = frame.contentWindow;
        if (!w) throw new Error("no window");
        w.addEventListener("afterprint", cleanup);
        w.focus();
        w.print();
        window.setTimeout(cleanup, 60_000); // fallback if afterprint never fires
      } catch {
        cleanup();
        toast(t("vault.error.print"), "error");
      }
    };
    frame.srcdoc =
      `<!doctype html><meta charset="utf-8"><title>${esc(title)}</title>` +
      `<style>body{font-family:${css.fontFamily.replace(/[<>]/g, "")};max-width:44rem;margin:2rem auto;line-height:1.6;color:#111}` +
      `pre{background:#f5f5f5;padding:.8em;overflow:auto}table{border-collapse:collapse}td,th{border-bottom:1px solid #ccc;padding:.3em .6em}img{max-width:100%}</style>` +
      el.innerHTML;
    document.body.appendChild(frame);
  }

  useEffect(() => {
    if (!openPath) return;
    if (openPath.endsWith("/")) {
      // A trailing slash means "reveal this folder" (e.g. handover/<name>-<date>/).
      const dir = openPath.replace(/\/+$/, "");
      setFolderSel(dir);
      setExpanded((prev) => new Set([...prev, ...ancestors(`${dir}/x`)]));
    } else {
      void openFile(openPath);
    }
    onConsumedOpenPath?.();
    // openFile is stable enough: it only depends on setters
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [openPath]);

  function toggleFolder(path: string) {
    setExpanded((prev) => {
      const next = new Set(prev);
      if (next.has(path)) next.delete(path);
      else next.add(path);
      return next;
    });
  }

  function folderLabel(node: Node): string {
    if (node.path === "sessions") return t("vault.folder.sessions");
    if (node.path.startsWith("sessions/") && !node.path.slice(9).includes("/")) {
      const title = sessionTitles.get(node.name)?.trim();
      return title || t("vault.folder.session", { id: node.name.slice(0, 8) });
    }
    return node.name;
  }

  const dragProps = (path: string) => ({
    draggable: true,
    onDragStart: (e: React.DragEvent) => { e.dataTransfer.setData(DRAG_MIME, path); e.dataTransfer.effectAllowed = "move"; },
  });
  const isInternal = (e: React.DragEvent) => e.dataTransfer.types.includes(DRAG_MIME);
  const dropProps = (target: string) => ({
    onDragOver: (e: React.DragEvent) => {
      if (!isInternal(e)) return;
      e.preventDefault(); e.stopPropagation(); setDragTarget(target);
    },
    onDragLeave: () => setDragTarget((t) => (t === target ? null : t)),
    onDrop: (e: React.DragEvent) => {
      const from = e.dataTransfer.getData(DRAG_MIME);
      if (!from) return;
      e.preventDefault(); e.stopPropagation(); setDragTarget(null);
      void moveItem(from, target ? `${target}/${baseName(from)}` : baseName(from));
    },
  });

  function renderFile(f: TreeEntry, depth: number) {
    return (
      <button
        key={f.path}
        {...dragProps(f.path)}
        className={`vault-item ${f.path === selected ? "active" : ""}`}
        style={{ paddingLeft: 8 + depth * 14 }}
        onClick={() => void openFile(f.path)}
        title={f.path}
        aria-current={f.path === selected ? "true" : undefined}
      >
        {fileLabel(f.path)}
      </button>
    );
  }

  function renderFolder(node: Node, depth: number): ReactElement {
    const isOpen = expanded.has(node.path);
    return (
      <div key={node.path} role="group">
        <button
          className={`vault-item vault-folder${node.path === "Shared" || node.path.startsWith("Shared/") ? " vault-shared" : ""}${folderSel === node.path ? " selected" : ""}${dragTarget === node.path ? " drop-target" : ""}`}
          style={{ paddingLeft: 8 + depth * 14 }}
          {...dragProps(node.path)}
          {...dropProps(node.path)}
          onClick={() => { toggleFolder(node.path); setFolderSel(node.path); }}
          aria-expanded={isOpen}
          title={node.path}
        >
          <span className="vault-caret" aria-hidden="true">{isOpen ? "▾" : "▸"}</span>{folderLabel(node)}
        </button>
        {isOpen && (
          <>
            {node.dirs.map((d) => renderFolder(d, depth + 1))}
            {node.files.map((f) => renderFile(f, depth + 1))}
          </>
        )}
      </div>
    );
  }

  const sourceSid = /^conversation:(.+)$/.exec(meta.source ?? "")?.[1] ?? null;
  const title = selected ? (selected.split("/").pop() ?? selected).replace(/\.md$/i, "") : "";
  const dir = selected && selected.includes("/") ? selected.slice(0, selected.lastIndexOf("/")) : "";
  const rawKind = selected ? previewKind(selected) : "binary";
  // unknown extension but readable as text → treat as text
  const kind = rawKind === "binary" && !binary ? "text" : rawKind;
  const isMd = kind === "markdown";
  const detected = selected && !binary ? detectVaultKind(selected, content) : null;
  const appKind = detected && APP_KINDS.includes(detected) ? detected : null;
  const isApp = appKind !== null;
  const hasFiles = tree.some((e) => e.type === "file");

  const [moveHintA, moveHintB] = t("vault.move.hint", { example: "\u0001", folders: "notes, research, docs, people, areas, meetings, journal" }).split("\u0001");
  return (
    <div className="vault-wrap">
      <aside
        className={`vault-sidebar${dropOver ? " vault-drop-over" : ""}`}
        onDragOver={(e) => { if (isInternal(e)) return; e.preventDefault(); setDropOver(true); }}
        onDragLeave={(e) => { if (!e.currentTarget.contains(e.relatedTarget as globalThis.Node | null)) setDropOver(false); }}
        onDrop={(e) => { setDropOver(false); if (!isInternal(e)) void importFlow.handleDrop(e); }}
      >
        <div className="vault-search">
          <Input
            placeholder={t("vault.search.placeholder")}
            aria-label={t("vault.search.aria")}
            value={q}
            onChange={(e) => { setQ(e.target.value); if (!e.target.value.trim() && !fTag && !fFolder) setResults([]); }}
            onKeyDown={(e) => { if (e.key === "Enter") void search(); }}
          />
          <Button variant="secondary" size="compact" onClick={() => void search()}>{t("vault.search.button")}</Button>
        </div>
        <div className="vault-filters">
          <select aria-label={t("vault.filter.folderAria")} value={fFolder} onChange={(e) => setFFolder(e.target.value)}>
            <option value="">{t("vault.filter.allFolders")}</option>
            {tree.filter((e) => e.type === "dir").map((e) => e.path).sort().map((p) => <option key={p} value={p}>{p}</option>)}
          </select>
          <select aria-label={t("vault.filter.tagAria")} value={fTag} onChange={(e) => setFTag(e.target.value)}>
            <option value="">{t("vault.filter.allTags")}</option>
            {tags.map((x) => <option key={x.tag} value={x.tag}>#{x.tag} ({x.count})</option>)}
          </select>
        </div>
        {results.length > 0 && (
          <div className="vault-results">
            <div className="vault-label vault-label-row">
              <span>{"tag" in resultsInfo ? t("vault.results.tagLabel", { tag: resultsInfo.tag }) : t("vault.results.label", { n: resultsInfo.n })}</span>
              <button className="link" onClick={() => { setResults([]); setQ(""); setFTag(""); setFFolder(""); }}>{t("vault.results.clear")}</button>
            </div>
            <div className="vault-results-list">
            {results.map((r) => (
              <button key={r.path} className={`vault-item vault-result ${r.path === selected ? "active" : ""}`} title={r.path} onClick={() => void openFile(r.path)}>
                <span className="vault-result-name">{r.path.split("/").pop()}</span>
                {r.path.includes("/") && <span className="vault-result-dir">{r.path.slice(0, r.path.lastIndexOf("/"))}</span>}
                {r.snippet && <span className="vault-snippet"><Snippet text={String(r.snippet)} /></span>}
              </button>
            ))}
            </div>
          </div>
        )}
        <div className="vault-label vault-label-row">
          <span>{t("vault.tree.notes")}</span>
          <span className="vault-label-actions">
            <button className="link" onClick={importFlow.pickFiles} title={t("vault.tree.importTitle")}>
              {t("vault.tree.import")}
            </button>
            <button className="link" onClick={() => setCreating((v) => !v)}>
              {creating ? t("vault.tree.cancel") : t("vault.tree.newNote")}
            </button>
          </span>
        </div>
        {creating && (
          <div className="vault-search">
            <Input
              placeholder="pasta/nome.md"
              aria-label={t("vault.tree.newNoteAria")}
              value={newPath}
              onChange={(e) => setNewPath(e.target.value)}
              onKeyDown={(e) => { if (e.key === "Enter") void create(); }}
              autoFocus
            />
            <Button variant="primary" size="compact" onClick={() => void create()}>{t("vault.tree.create")}</Button>
          </div>
        )}
        <div className="vault-folder-actions">
          <button className="link" onClick={() => setFolderDlg("new")}>{t("vault.tree.newFolder")}</button>
          {folderSel && (
            <>
              <button className="link" onClick={() => void copyLink(`${folderSel}/`)}>{t("vault.toolbar.copyLink")}</button>
              <button className="link" onClick={() => setFolderDlg("rename")}>{t("vault.tree.renameFolder")}</button>
              <button className="link" onClick={() => setFolderDel(true)}>{t("vault.tree.deleteFolder")}</button>
            </>
          )}
        </div>
        <div className={`vault-tree${dragTarget === "" ? " drop-target" : ""}`} {...dropProps("")}>
          {root.dirs.map((d) => renderFolder(d, 0))}
          {root.files.map((f) => renderFile(f, 0))}
          {!hasFiles && <p className="vault-tree-empty">{t("vault.tree.empty")}</p>}
        </div>
      </aside>
      <div className="vault-main">
        {error && (
          <div className="banner vault-banner" role="alert">
            <span>{error}</span>
            <button className="banner-dismiss" onClick={() => setError("")} aria-label={t("vault.error.dismiss")}>✕</button>
          </div>
        )}
        {selected && content !== null ? (
          <>
            <div className="vault-toolbar">
              <div className="vault-crumb">
                {dir && <span className="vault-dir">{dir}</span>}
                <span className="vault-name">{selected.split("/").pop()}</span>
              </div>
              {!binary && kind !== "binary" && !editing && <Button size="compact" onClick={() => void startEdit()}>{t("vault.toolbar.edit")}</Button>}
              {!editing && <Button variant="ghost" size="compact" onClick={() => void copyLink(selected)}>{t("vault.toolbar.copyLink")}</Button>}
              {!editing && <Button variant="ghost" size="compact" onClick={() => { setMovePath(selected); setMoving(true); }}>{t("vault.toolbar.move")}</Button>}
              {!editing && isMd && <Button variant="ghost" size="compact" onClick={() => setDispatchOpen(true)}>{t("vault.toolbar.sendToBot")}</Button>}
              {!editing && isMd && kbWritable && <Button variant="ghost" size="compact" onClick={() => setPublishOpen(true)}>{t("vault.toolbar.publishKb")}</Button>}
              {!editing && isMd && dashboardsAllowed && <Button variant="ghost" size="compact" onClick={() => setDashPubOpen(true)}>{t("vault.toolbar.publishDashboard")}</Button>}
              {!editing && isMd && <Button variant="ghost" size="compact" onClick={() => void exportPdf()}>{t("vault.toolbar.pdf")}</Button>}
              {!editing && isMd && <Button variant="ghost" size="compact" onClick={printNote}>{t("vault.toolbar.print")}</Button>}
              {!editing && <Button variant="ghost" size="compact" onClick={() => setHistoryOpen(true)}>{t("vault.toolbar.history")}</Button>}
              {editing && <Button variant="primary" size="compact" onClick={() => void save()}>{t("vault.toolbar.save")}</Button>}
              {editing && <Button variant="ghost" size="compact" onClick={() => setEditing(false)}>{t("vault.toolbar.cancel")}</Button>}
              <Button variant="destructive" size="compact" onClick={() => void remove()}>{t("vault.toolbar.delete")}</Button>
            </div>
            {appKind && !editing ? (
              <div className="vault-csv">
                <VaultAppView
                  kind={appKind}
                  path={selected}
                  onNavigate={(p) => void openFile(p)}
                  onClose={() => { setSelected(null); setContent(null); }}
                  onGone={() => { setSelected(null); setContent(null); void refreshTree(); }}
                  onOpenVaultPath={(p) => void openFile(p)}
                />
              </div>
            ) : (
            <div className="vault-scroll">
              {editing ? (
                isMd ? (
                  <MarkdownEditor label={t("vault.editor.aria", { title })} value={draft} onChange={setDraft} defaultMode={isApp ? "code" : "visual"} />
                ) : (
                  <textarea
                    className="vault-editor"
                    aria-label={t("vault.editor.aria", { title })}
                    value={draft}
                    onChange={(e) => setDraft(e.target.value)}
                    spellCheck={false}
                  />
                )
              ) : !isMd ? (
                <FilePreview key={selected} path={selected} kind={kind} content={content} />
              ) : binary ? (
                <p className="vault-empty-note">{t("vault.note.binary")}</p>
              ) : (
                <article className="vault-content markdown">
                  {(meta.title || meta.tags?.length || meta.source || meta.updated) && (
                    <header className="vault-meta">
                      {meta.title && !/^#\s/m.test((body ?? content).slice(0, 400)) && <h1>{meta.title}</h1>}
                      {meta.tags && meta.tags.length > 0 && (
                        <div className="vault-tags">
                          {meta.tags.map((tg) => (
                            <button key={tg} className="vault-tag" onClick={() => void showTag(tg)} title={t("vault.note.tagTitle", { tag: tg })}>#{tg}</button>
                          ))}
                        </div>
                      )}
                      <p className="vault-meta-line">
                        {sourceSid && sessionBots.get(sourceSid) && <span>{t("vault.note.by", { name: sessionBots.get(sourceSid) as string })}</span>}
                        {meta.created && <span>{t("vault.note.created", { date: fmtDate(meta.created) })}</span>}
                        {meta.updated && meta.updated !== meta.created && <span>{t("vault.note.updated", { date: fmtDate(meta.updated) })}</span>}
                        {sourceSid && onOpenInChat && (
                          <button className="link" onClick={() => onOpenInChat(sourceSid)}>
                            {sessionTitles.get(sourceSid) ? t("vault.note.sourceConversation", { title: sessionTitles.get(sourceSid) as string }) : t("vault.note.sourceConversationDefault")} ↗
                          </button>
                        )}
                      </p>
                    </header>
                  )}
                  <RichMarkdown text={body ?? content} onVaultLink={(p) => void openFile(p)} onProposeCharts={setVizTable} />
                  <VisualizeDialog table={vizTable} onClose={() => setVizTable(null)} onAdd={addCharts} />
                </article>
              )}
              {!editing && isMd && !binary && (
                <LinksPanel path={selected} reloadKey={linksKey} onOpen={(p) => void openFile(p)} />
              )}
            </div>
            )}
          </>
        ) : (
          <div className="vault-empty">
            <h2>{t("vault.empty.title")}</h2>
            <p>
              {hasFiles
                ? t("vault.empty.pick")
                : t("vault.empty.none")}
            </p>
            {!hasFiles && <Button variant="secondary" size="compact" onClick={() => setCreating(true)}>{t("vault.empty.createFirst")}</Button>}
          </div>
        )}
      </div>
      {importFlow.modal}
      <PathDialog
        open={folderDlg === "new"}
        title={t("vault.folderDialog.newTitle")}
        hint={folderSel ? t("vault.folderDialog.hintWithParent", { parent: folderSel }) : t("vault.folderDialog.hint")}
        initial={folderSel ? `${folderSel}/` : ""}
        confirm={t("vault.folderDialog.create")}
        onClose={() => setFolderDlg(null)}
        onSubmit={(p) => void createFolder(p)}
      />
      <PathDialog
        open={folderDlg === "rename"}
        title={t("vault.folderDialog.renameTitle")}
        hint={t("vault.folderDialog.renameHint")}
        initial={folderSel ?? ""}
        confirm={t("vault.folderDialog.rename")}
        onClose={() => setFolderDlg(null)}
        onSubmit={(p) => void renameFolder(p)}
      />
      {confirmEl}
      <ConfirmDialog
        open={folderDel}
        title={t("vault.folderDelete.title")}
        message={t("vault.folderDelete.message", { name: folderSel ?? "" })}
        confirmLabel={t("vault.folderDelete.confirm")}
        destructive
        onConfirm={() => void deleteFolder()}
        onClose={() => setFolderDel(false)}
      />
      {selected && (
        <HistoryPanel
          open={historyOpen}
          path={selected}
          onClose={() => setHistoryOpen(false)}
          onRestored={() => { void refreshTree(); void openFile(selected); setLinksKey((k) => k + 1); }}
        />
      )}
      {selected && content !== null && (
        <PublishKbDialog
          open={publishOpen}
          vaultPath={selected}
          content={content}
          onClose={() => setPublishOpen(false)}
          onPublished={() => undefined}
        />
      )}
      {selected && isMd && dashboardsAllowed && (
        <PublishWidgetDialog open={dashPubOpen} md={{ path: selected }} onClose={() => setDashPubOpen(false)} />
      )}
      {selected && (
        <DispatchDialog
          open={dispatchOpen}
          path={selected}
          onClose={() => setDispatchOpen(false)}
          onSent={(sid) => {
            if (sid && onOpenInChat) onOpenInChat(sid);
            else toast(t("vault.dispatch.sent"), "success");
          }}
        />
      )}
      <Dialog
        open={moving}
        title={t("vault.move.title")}
        onClose={() => setMoving(false)}
        actions={
          <>
            <Button variant="ghost" onClick={() => setMoving(false)}>{t("vault.move.cancel")}</Button>
            <Button variant="primary" onClick={() => void move()}>{t("vault.move.confirm")}</Button>
          </>
        }
      >
        <p className="vault-move-hint">{moveHintA}<code>research/tema.md</code>{moveHintB}</p>
        <Input
          aria-label={t("vault.move.pathAria")}
          value={movePath}
          onChange={(e) => setMovePath(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter") void move(); }}
          autoFocus
        />
      </Dialog>
    </div>
  );
}
