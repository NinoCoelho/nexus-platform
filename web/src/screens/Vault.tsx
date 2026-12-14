import { useCallback, useEffect, useMemo, useState, type ReactElement } from "react";
import { api } from "../api";
import { fetchSessionsOverview } from "../apiSessions";
import { Button } from "../components/Button";
import { Input } from "../components/Input";
import { ConfirmDialog, Dialog, toast } from "../components/ui";
import { appFetch } from "../components/apps/http";
import FilePreview from "../components/vault/FilePreview";
import MdEditor from "../components/vault/MdEditor";
import LinksPanel from "../components/vault/LinksPanel";
import HistoryPanel from "../components/vault/HistoryPanel";
import DispatchDialog from "../components/vault/DispatchDialog";
import { PathDialog } from "../components/vault/FolderDialogs";
import { previewKind } from "../components/vault/highlight";
import "../components/vault/vault.css";
import { RichMarkdown } from "../components/markdown/RichMarkdown";
import CsvEditor from "../components/apps/csv/CsvEditor";
import { useImportFlow } from "../components/apps/import/launcher";
import "../styles/vault.css";

type TreeEntry = { path: string; type: "file" | "dir"; size: number; mtime: number };
type SearchResult = { path: string; snippet?: string };
type NoteMeta = {
  title?: string;
  tags?: string[];
  created?: string;
  updated?: string;
  source?: string;
};

/** "2026-12-14" → "14/12/2026"; outros formatos passam como vieram. */
function fmtDate(v?: string): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(v ?? ""));
  return m ? `${m[3]}/${m[2]}/${m[1]}` : String(v ?? "");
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

/** Árvore aninhada a partir da lista plana do /vault/tree (pastas implícitas
 * nos caminhos de arquivo também viram nós). Pastas primeiro, por nome. */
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
    n.dirs.sort((a, b) => a.name.localeCompare(b.name, "pt-BR"));
    n.files.sort((a, b) => a.path.localeCompare(b.path, "pt-BR"));
    n.dirs.forEach(sort);
  };
  sort(root);
  return root;
}

/** Pastas que contêm o caminho (para expandir até um arquivo aberto). */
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
  /** "Conversa de origem" da nota → abre a sessão no Chat. */
  onOpenInChat?: (sessionId: string) => void;
} = {}) {
  const [tree, setTree] = useState<TreeEntry[]>([]);
  const [expanded, setExpanded] = useState<Set<string>>(loadExpanded);
  const [sessionTitles, setSessionTitles] = useState<Map<string, string>>(new Map());
  const [sessionBots, setSessionBots] = useState<Map<string, string>>(new Map());
  const [meta, setMeta] = useState<NoteMeta>({});
  const [body, setBody] = useState<string | null>(null);
  const [resultsLabel, setResultsLabel] = useState("Resultados");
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
  const [linksKey, setLinksKey] = useState(0);

  const refreshTree = useCallback(async () => {
    const entries = await api<TreeEntry[]>("GET", "/api/vault/tree");
    setTree(Array.isArray(entries) ? entries : []);
  }, []);
  useEffect(() => { void refreshTree(); }, [refreshTree]);
  useEffect(() => {
    api<{ tag: string; count: number }[]>("GET", "/api/vault/tags")
      .then((t) => setTags(Array.isArray(t) ? t : []))
      .catch(() => {});
  }, [tree]);
  const importFlow = useImportFlow(() => void refreshTree());
  const [dropOver, setDropOver] = useState(false);

  const root = useMemo(() => buildTree(tree), [tree]);

  useEffect(() => {
    localStorage.setItem(EXPANDED_KEY, JSON.stringify([...expanded]));
  }, [expanded]);

  // Pastas sessions/<sid> ganham o título da conversa (só rótulo: caminho igual).
  useEffect(() => {
    fetchSessionsOverview(500)
      .then((list) => {
        setSessionTitles(new Map(list.map((x) => [x.session_id, x.title])));
        setSessionBots(new Map(list.filter((x) => x.bot_name).map((x) => [x.session_id, x.bot_name as string])));
      })
      .catch(() => {});
  }, [tree]);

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
      setError(String(e));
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
      await openFile(selected); // relê: frontmatter/cabeçalho refletem o que foi salvo
    } catch (e) {
      setError(String(e));
    }
  }

  async function remove() {
    if (!selected) return;
    setError("");
    try {
      await api("DELETE", `/api/vault/file?path=${encodeURIComponent(selected)}`);
      setSelected(null);
      setContent(null);
      void refreshTree();
    } catch (e) {
      setError(String(e));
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
      setError(String(e));
    }
  }

  async function search() {
    const term = q.trim();
    if (!term && !fTag && !fFolder) { setResults([]); return; }
    setError("");
    try {
      let list: SearchResult[];
      if (term) {
        const data = await api<{ results: SearchResult[] }>("GET", `/api/vault/search?q=${encodeURIComponent(term)}&limit=100`);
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
      setResultsLabel(!term && fTag && !fFolder ? `Notas com #${fTag}` : `Resultados (${list.length})`);
    } catch (e) {
      setError(String(e));
    }
  }
  // filtros disparam a busca sozinhos
  useEffect(() => { if (fTag || fFolder) void search(); /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, [fTag, fFolder]);

  const showTag = (tag: string) => setFTag(tag);

  /** Move arquivo ou pasta no servidor e mantém a seleção apontando para o mesmo item. */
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
      setError(String(e));
    }
  }

  async function move() {
    const target = movePath.trim().replace(/^\/+/, "");
    if (!selected || !target || target === selected) { setMoving(false); return; }
    setMoving(false);
    // move no servidor: preserva binários e arquivos grandes (copiar+apagar
    // pelo front gravava o conteúdo truncado/vazio e apagava o original)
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
      setError(String(e));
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
      setError(String(e));
    }
  }

  async function exportPdf() {
    if (!selected) return;
    try {
      const r = await appFetch(`/api/vault/export/pdf?path=${encodeURIComponent(selected)}`);
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const url = URL.createObjectURL(await r.blob());
      const a = document.createElement("a");
      a.href = url;
      a.download = baseName(selected).replace(/\.[^.]+$/, "") + ".pdf";
      a.click();
      URL.revokeObjectURL(url);
    } catch (e) {
      setError(`Não foi possível exportar o PDF: ${String(e)}`);
    }
  }

  function printNote() {
    const el = document.querySelector(".vault-content");
    const w = el && window.open("", "_blank", "noopener,noreferrer,width=800,height=900");
    if (!el || !w) return;
    const css = getComputedStyle(document.body);
    w.document.write(
      `<!doctype html><meta charset="utf-8"><title>${title.replace(/</g, "&lt;")}</title>` +
      `<style>body{font-family:${css.fontFamily};max-width:44rem;margin:2rem auto;line-height:1.6;color:#111}` +
      `pre{background:#f5f5f5;padding:.8em;overflow:auto}table{border-collapse:collapse}td,th{border-bottom:1px solid #ccc;padding:.3em .6em}img{max-width:100%}</style>` +
      el.innerHTML,
    );
    w.document.close();
    w.focus();
    w.print();
  }

  useEffect(() => {
    if (!openPath) return;
    void openFile(openPath);
    onConsumedOpenPath?.();
    // openFile é estável o bastante: depende só de setters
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
    if (node.path === "sessions") return "Conversas";
    if (node.path.startsWith("sessions/") && !node.path.slice(9).includes("/")) {
      const t = sessionTitles.get(node.name)?.trim();
      return t || `Conversa ${node.name.slice(0, 8)}`;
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
          className={`vault-item vault-folder${folderSel === node.path ? " selected" : ""}${dragTarget === node.path ? " drop-target" : ""}`}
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
  const isCsv = !!selected && /\.(csv|tsv)$/i.test(selected);
  const rawKind = selected ? previewKind(selected) : "binary";
  // extensão desconhecida mas legível como texto → trata como texto
  const kind = rawKind === "binary" && !binary ? "text" : rawKind;
  const isMd = kind === "markdown";
  const hasFiles = tree.some((e) => e.type === "file");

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
            placeholder="Buscar nas notas…"
            aria-label="Buscar nas notas"
            value={q}
            onChange={(e) => { setQ(e.target.value); if (!e.target.value.trim() && !fTag && !fFolder) setResults([]); }}
            onKeyDown={(e) => { if (e.key === "Enter") void search(); }}
          />
          <Button variant="secondary" size="compact" onClick={() => void search()}>Buscar</Button>
        </div>
        <div className="vault-filters">
          <select aria-label="Filtrar por pasta" value={fFolder} onChange={(e) => setFFolder(e.target.value)}>
            <option value="">Todas as pastas</option>
            {tree.filter((e) => e.type === "dir").map((e) => e.path).sort().map((p) => <option key={p} value={p}>{p}</option>)}
          </select>
          <select aria-label="Filtrar por tag" value={fTag} onChange={(e) => setFTag(e.target.value)}>
            <option value="">Todas as tags</option>
            {tags.map((t) => <option key={t.tag} value={t.tag}>#{t.tag} ({t.count})</option>)}
          </select>
        </div>
        {results.length > 0 && (
          <div className="vault-results">
            <div className="vault-label vault-label-row">
              <span>{resultsLabel}</span>
              <button className="link" onClick={() => { setResults([]); setQ(""); setFTag(""); setFFolder(""); }}>Limpar</button>
            </div>
            {results.map((r) => (
              <button key={r.path} className="vault-item vault-result" onClick={() => void openFile(r.path)}>
                <span>{r.path.split("/").pop()}</span>
                {r.snippet && <span className="vault-snippet">{String(r.snippet).slice(0, 80)}…</span>}
              </button>
            ))}
          </div>
        )}
        <div className="vault-label vault-label-row">
          <span>Notas</span>
          <span className="vault-label-actions">
            <button className="link" onClick={importFlow.pickFiles} title="Importar zip, arquivos ou pastas (também dá para arrastar para cá)">
              Importar
            </button>
            <button className="link" onClick={() => setCreating((v) => !v)}>
              {creating ? "Cancelar" : "+ Nova nota"}
            </button>
          </span>
        </div>
        {creating && (
          <div className="vault-search">
            <Input
              placeholder="pasta/nome.md"
              aria-label="Caminho da nova nota"
              value={newPath}
              onChange={(e) => setNewPath(e.target.value)}
              onKeyDown={(e) => { if (e.key === "Enter") void create(); }}
              autoFocus
            />
            <Button variant="primary" size="compact" onClick={() => void create()}>Criar</Button>
          </div>
        )}
        <div className="vault-folder-actions">
          <button className="link" onClick={() => setFolderDlg("new")}>+ Nova pasta</button>
          {folderSel && (
            <>
              <button className="link" onClick={() => setFolderDlg("rename")}>Renomear pasta</button>
              <button className="link" onClick={() => setFolderDel(true)}>Apagar pasta</button>
            </>
          )}
        </div>
        <div className={`vault-tree${dragTarget === "" ? " drop-target" : ""}`} {...dropProps("")}>
          {root.dirs.map((d) => renderFolder(d, 0))}
          {root.files.map((f) => renderFile(f, 0))}
          {!hasFiles && <p className="vault-tree-empty">Nenhuma nota ainda.</p>}
        </div>
      </aside>
      <div className="vault-main">
        {error && (
          <div className="banner vault-banner" role="alert">
            <span>{error}</span>
            <button className="banner-dismiss" onClick={() => setError("")} aria-label="dispensar erro">✕</button>
          </div>
        )}
        {selected && content !== null ? (
          <>
            <div className="vault-toolbar">
              <div className="vault-crumb">
                {dir && <span className="vault-dir">{dir}</span>}
                <span className="vault-name">{selected.split("/").pop()}</span>
              </div>
              {!binary && kind !== "binary" && !editing && <Button size="compact" onClick={() => { setDraft(content); setEditing(true); }}>Editar</Button>}
              {!editing && <Button variant="ghost" size="compact" onClick={() => { setMovePath(selected); setMoving(true); }}>Mover</Button>}
              {!editing && isMd && <Button variant="ghost" size="compact" onClick={() => setDispatchOpen(true)}>Enviar ao bot</Button>}
              {!editing && isMd && <Button variant="ghost" size="compact" onClick={() => void exportPdf()}>PDF</Button>}
              {!editing && isMd && <Button variant="ghost" size="compact" onClick={printNote}>Imprimir</Button>}
              {!editing && <Button variant="ghost" size="compact" onClick={() => setHistoryOpen(true)}>Histórico</Button>}
              {editing && <Button variant="primary" size="compact" onClick={() => void save()}>Salvar</Button>}
              {editing && <Button variant="ghost" size="compact" onClick={() => setEditing(false)}>Cancelar</Button>}
              <Button variant="destructive" size="compact" onClick={() => void remove()}>Apagar</Button>
            </div>
            {isCsv && !editing ? (
              <div className="vault-csv"><CsvEditor key={selected} path={selected} /></div>
            ) : (
            <div className="vault-scroll">
              {editing ? (
                isMd ? (
                  <MdEditor label={`Editar ${title}`} value={draft} onChange={setDraft} />
                ) : (
                  <textarea
                    className="vault-editor"
                    aria-label={`Editar ${title}`}
                    value={draft}
                    onChange={(e) => setDraft(e.target.value)}
                    spellCheck={false}
                  />
                )
              ) : !isMd ? (
                <FilePreview key={selected} path={selected} kind={kind} content={content} />
              ) : binary ? (
                <p className="vault-empty-note">Este arquivo é binário e não pode ser exibido aqui.</p>
              ) : (
                <article className="vault-content markdown">
                  {(meta.title || meta.tags?.length || meta.source || meta.updated) && (
                    <header className="vault-meta">
                      {meta.title && !/^#\s/m.test((body ?? content).slice(0, 400)) && <h1>{meta.title}</h1>}
                      {meta.tags && meta.tags.length > 0 && (
                        <div className="vault-tags">
                          {meta.tags.map((t) => (
                            <button key={t} className="vault-tag" onClick={() => void showTag(t)} title={`Notas com #${t}`}>#{t}</button>
                          ))}
                        </div>
                      )}
                      <p className="vault-meta-line">
                        {sourceSid && sessionBots.get(sourceSid) && <span>por {sessionBots.get(sourceSid)}</span>}
                        {meta.created && <span>criada em {fmtDate(meta.created)}</span>}
                        {meta.updated && meta.updated !== meta.created && <span>atualizada em {fmtDate(meta.updated)}</span>}
                        {sourceSid && onOpenInChat && (
                          <button className="link" onClick={() => onOpenInChat(sourceSid)}>
                            {sessionTitles.get(sourceSid) ? `conversa: ${sessionTitles.get(sourceSid)}` : "conversa de origem"} ↗
                          </button>
                        )}
                      </p>
                    </header>
                  )}
                  <RichMarkdown text={body ?? content} onVaultLink={(p) => void openFile(p)} />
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
            <h2>Cofre de notas</h2>
            <p>
              {hasFiles
                ? "Escolha uma nota no índice ao lado ou busque por uma palavra. O conteúdo é indexado continuamente."
                : "Ainda não há notas. Crie a primeira para começar a montar sua base de conhecimento."}
            </p>
            {!hasFiles && <Button variant="secondary" size="compact" onClick={() => setCreating(true)}>Criar primeira nota</Button>}
          </div>
        )}
      </div>
      {importFlow.modal}
      <PathDialog
        open={folderDlg === "new"}
        title="Nova pasta"
        hint={folderSel ? `Caminho completo da pasta (ex.: ${folderSel}/subpasta).` : "Caminho completo da pasta (ex.: research/tema)."}
        initial={folderSel ? `${folderSel}/` : ""}
        confirm="Criar"
        onClose={() => setFolderDlg(null)}
        onSubmit={(p) => void createFolder(p)}
      />
      <PathDialog
        open={folderDlg === "rename"}
        title="Renomear pasta"
        hint="Novo caminho da pasta. O conteúdo vai junto."
        initial={folderSel ?? ""}
        confirm="Renomear"
        onClose={() => setFolderDlg(null)}
        onSubmit={(p) => void renameFolder(p)}
      />
      <ConfirmDialog
        open={folderDel}
        title="Apagar pasta"
        message={`Apagar a pasta "${folderSel ?? ""}" e tudo o que ela contém? Esta ação não pode ser desfeita.`}
        confirmLabel="Apagar"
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
      {selected && (
        <DispatchDialog
          open={dispatchOpen}
          path={selected}
          onClose={() => setDispatchOpen(false)}
          onSent={(sid) => {
            if (sid && onOpenInChat) onOpenInChat(sid);
            else toast("Nota enviada ao bot.", "success");
          }}
        />
      )}
      <Dialog
        open={moving}
        title="Mover nota"
        onClose={() => setMoving(false)}
        actions={
          <>
            <Button variant="ghost" onClick={() => setMoving(false)}>Cancelar</Button>
            <Button variant="primary" onClick={() => void move()}>Mover</Button>
          </>
        }
      >
        <p className="vault-move-hint">Novo caminho no vault (ex.: <code>research/tema.md</code>). Pastas de primeiro nível: notes, research, docs, people, areas, meetings, journal.</p>
        <Input
          aria-label="Novo caminho"
          value={movePath}
          onChange={(e) => setMovePath(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter") void move(); }}
          autoFocus
        />
      </Dialog>
    </div>
  );
}
