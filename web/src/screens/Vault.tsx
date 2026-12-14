import { useCallback, useEffect, useMemo, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { api } from "../api";
import { Button } from "../components/Button";
import { Input } from "../components/Input";
import "../styles/vault.css";

type TreeEntry = { path: string; type: "file" | "dir"; size: number; mtime: number };
type SearchResult = { path: string; snippet?: string };

export default function Vault() {
  const [tree, setTree] = useState<TreeEntry[]>([]);
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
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

  const folders = useMemo(
    () => tree.filter((e) => e.type === "dir").map((e) => e.path).sort(),
    [tree],
  );

  async function openFile(path: string) {
    setError("");
    try {
      const data = await api<Record<string, unknown>>("GET", `/api/vault/file?path=${encodeURIComponent(path)}`);
      setSelected(path);
      setEditing(false);
      const isBinary = Boolean(data.binary);
      setBinary(isBinary);
      setContent(typeof data.content === "string" ? data.content : "");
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
      setContent(draft);
      void refreshTree();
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
    } catch (e) {
      setError(String(e));
    }
  }

  const filesByFolder = useMemo(() => {
    const map = new Map<string, TreeEntry[]>();
    for (const e of tree.filter((x) => x.type === "file")) {
      const folder = e.path.includes("/") ? e.path.slice(0, e.path.lastIndexOf("/")) : "";
      if (!map.has(folder)) map.set(folder, []);
      map.get(folder)!.push(e);
    }
    return map;
  }, [tree]);

  const visibleFolders = useMemo(() => {
    if (expanded.size === 0) return folders.filter((f) => !f.includes("/"));
    return folders;
  }, [folders, expanded]);

  function toggleFolder(path: string) {
    setExpanded((prev) => {
      const next = new Set(prev);
      if (next.has(path)) next.delete(path);
      else next.add(path);
      return next;
    });
  }

  function renderFolder(folder: string, depth: number) {
    const isOpen = expanded.has(folder);
    const files = filesByFolder.get(folder) ?? [];
    const children = folders.filter((f) => f.startsWith(folder + "/") && f.slice(folder.length + 1).indexOf("/") === -1);
    return (
      <div key={folder}>
        <button
          className="vault-item vault-folder"
          style={{ paddingLeft: 8 + depth * 14 }}
          onClick={() => toggleFolder(folder)}
        >
          <span className="vault-caret" aria-hidden="true">{isOpen ? "▾" : "▸"}</span>{folder.split("/").pop()}
        </button>
        {isOpen && (
          <>
            {children.map((child) => renderFolder(child, depth + 1))}
            {files.map((f) => (
              <button
                key={f.path}
                className={`vault-item ${f.path === selected ? "active" : ""}`}
                style={{ paddingLeft: 8 + (depth + 1) * 14 }}
                onClick={() => void openFile(f.path)}
              >
                {f.path.split("/").pop()}
              </button>
            ))}
          </>
        )}
      </div>
    );
  }

  const title = selected ? (selected.split("/").pop() ?? selected).replace(/\.md$/i, "") : "";
  const dir = selected && selected.includes("/") ? selected.slice(0, selected.lastIndexOf("/")) : "";
  const hasFiles = tree.some((e) => e.type === "file");

  return (
    <div className="vault-wrap">
      <aside className="vault-sidebar">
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
            <div className="vault-label">Resultados</div>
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
          <button className="link" onClick={() => setCreating((v) => !v)}>
            {creating ? "Cancelar" : "+ Nova nota"}
          </button>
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
          {visibleFolders.map((folder) => renderFolder(folder, 0))}
          {(filesByFolder.get("") ?? []).map((f) => (
            <button key={f.path} className={`vault-item ${f.path === selected ? "active" : ""}`} onClick={() => void openFile(f.path)}>
              {f.path}
            </button>
          ))}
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
              {editing && <Button variant="primary" size="compact" onClick={() => void save()}>Salvar</Button>}
              {editing && <Button variant="ghost" size="compact" onClick={() => setEditing(false)}>Cancelar</Button>}
              <Button variant="destructive" size="compact" onClick={() => void remove()}>Apagar</Button>
            </div>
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
                  <ReactMarkdown remarkPlugins={[remarkGfm]}>{content}</ReactMarkdown>
                </article>
              )}
            </div>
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
    </div>
  );
}
