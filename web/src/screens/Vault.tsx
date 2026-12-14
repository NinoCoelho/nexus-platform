import { useCallback, useEffect, useMemo, useState, type ReactElement } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { api } from "../api";
import { fetchSessionsOverview } from "../apiSessions";
import { Button } from "../components/Button";
import { Input } from "../components/Input";
import { Dialog } from "../components/ui";
import { MarkdownLink, vaultUrlTransform } from "../components/chat/VaultLink";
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

  const refreshTree = useCallback(async () => {
    const entries = await api<TreeEntry[]>("GET", "/api/vault/tree");
    setTree(Array.isArray(entries) ? entries : []);
  }, []);
  useEffect(() => { void refreshTree(); }, [refreshTree]);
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
    if (!q.trim()) { setResults([]); return; }
    setError("");
    try {
      const data = await api<{ results: SearchResult[] }>("GET", `/api/vault/search?q=${encodeURIComponent(q.trim())}&limit=30`);
      setResults(Array.isArray(data.results) ? data.results : []);
      setResultsLabel("Resultados");
    } catch (e) {
      setError(String(e));
    }
  }

  async function showTag(tag: string) {
    setError("");
    try {
      const data = await api<{ files?: string[] }>("GET", `/api/vault/tags/${encodeURIComponent(tag)}`);
      setResults((data.files ?? []).map((path) => ({ path })));
      setResultsLabel(`Notas com #${tag}`);
    } catch (e) {
      setError(String(e));
    }
  }

  async function move() {
    const target = movePath.trim().replace(/^\/+/, "");
    if (!selected || !target || target === selected) { setMoving(false); return; }
    setError("");
    try {
      // move no servidor: preserva binários e arquivos grandes (copiar+apagar
      // pelo front gravava o conteúdo truncado/vazio e apagava o original)
      await api("POST", "/api/vault/move", { from: selected, to: target });
      setMoving(false);
      await refreshTree();
      await openFile(target);
    } catch (e) {
      setError(String(e));
    }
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

  function renderFile(f: TreeEntry, depth: number) {
    return (
      <button
        key={f.path}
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
          className="vault-item vault-folder"
          style={{ paddingLeft: 8 + depth * 14 }}
          onClick={() => toggleFolder(node.path)}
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
  const hasFiles = tree.some((e) => e.type === "file");

  return (
    <div className="vault-wrap">
      <aside
        className={`vault-sidebar${dropOver ? " vault-drop-over" : ""}`}
        onDragOver={(e) => { e.preventDefault(); setDropOver(true); }}
        onDragLeave={(e) => { if (!e.currentTarget.contains(e.relatedTarget as globalThis.Node | null)) setDropOver(false); }}
        onDrop={(e) => { setDropOver(false); void importFlow.handleDrop(e); }}
      >
        <div className="vault-search">
          <Input
            placeholder="Buscar nas notas…"
            aria-label="Buscar nas notas"
            value={q}
            onChange={(e) => { setQ(e.target.value); if (!e.target.value.trim()) setResults([]); }}
            onKeyDown={(e) => { if (e.key === "Enter") void search(); }}
          />
          <Button variant="secondary" size="compact" onClick={() => void search()}>Buscar</Button>
        </div>
        {results.length > 0 && (
          <div className="vault-results">
            <div className="vault-label vault-label-row">
              <span>{resultsLabel}</span>
              <button className="link" onClick={() => { setResults([]); setQ(""); }}>Limpar</button>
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
        <div className="vault-tree">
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
              {!binary && !editing && <Button size="compact" onClick={() => { setDraft(content); setEditing(true); }}>Editar</Button>}
              {!editing && <Button variant="ghost" size="compact" onClick={() => { setMovePath(selected); setMoving(true); }}>Mover</Button>}
              {editing && <Button variant="primary" size="compact" onClick={() => void save()}>Salvar</Button>}
              {editing && <Button variant="ghost" size="compact" onClick={() => setEditing(false)}>Cancelar</Button>}
              <Button variant="destructive" size="compact" onClick={() => void remove()}>Apagar</Button>
            </div>
            {isCsv && !editing ? (
              <div className="vault-csv"><CsvEditor key={selected} path={selected} /></div>
            ) : (
            <div className="vault-scroll">
              {editing ? (
                <textarea
                  className="vault-editor"
                  aria-label={`Editar ${title}`}
                  value={draft}
                  onChange={(e) => setDraft(e.target.value)}
                  spellCheck={false}
                />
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
                  <ReactMarkdown remarkPlugins={[remarkGfm]} urlTransform={vaultUrlTransform} components={{ a: MarkdownLink }}>
                    {body ?? content}
                  </ReactMarkdown>
                </article>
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
