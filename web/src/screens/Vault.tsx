import { useCallback, useEffect, useMemo, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { api } from "../api";
import { Button } from "../components/Button";
import { Input } from "../components/Input";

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
          {isOpen ? "▾" : "▸"} {folder.split("/").pop()}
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

  return (
    <div className="vault-wrap">
      <aside className="vault-sidebar">
        <div className="row">
          <Input placeholder="busca no vault (FTS)" value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") void search(); }} />
          <Button variant="secondary" size="compact" onClick={() => void search()}>Buscar</Button>
        </div>
        {results.length > 0 && (
          <div className="vault-results">
            {results.map((r) => (
              <button key={r.path} className="vault-item" onClick={() => void openFile(r.path)}>
                {r.path.split("/").pop()}
                {r.snippet && <span className="muted"> — {String(r.snippet).slice(0, 60)}…</span>}
              </button>
            ))}
          </div>
        )}
        <div className="row">
          <Button variant="secondary" size="compact" onClick={() => setCreating((v) => !v)}>+ Novo arquivo</Button>
        </div>
        {creating && (
          <div className="row">
            <Input placeholder="caminho/nome.md" value={newPath} onChange={(e) => setNewPath(e.target.value)} />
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
        </div>
        {error && <p className="error">{error}</p>}
      </aside>
      <div className="vault-main">
        {selected && content !== null ? (
          <>
            <div className="vault-toolbar">
              <strong>{selected}</strong>
              {!binary && !editing && <Button size="compact" onClick={() => { setDraft(content); setEditing(true); }}>Editar</Button>}
              {editing && <Button variant="primary" size="compact" onClick={() => void save()}>Salvar</Button>}
              {editing && <Button variant="ghost" size="compact" onClick={() => setEditing(false)}>Cancelar</Button>}
              <Button variant="destructive" size="compact" onClick={() => void remove()}>Apagar</Button>
            </div>
            {editing ? (
              <textarea
                className="vault-editor"
                value={draft}
                onChange={(e) => setDraft(e.target.value)}
                spellCheck={false}
              />
            ) : binary ? (
              <p className="muted">arquivo binário — visualização não suportada</p>
            ) : (
              <div className="vault-content markdown">
                <ReactMarkdown remarkPlugins={[remarkGfm]}>{content}</ReactMarkdown>
              </div>
            )}
          </>
        ) : (
          <p className="muted" style={{ padding: "1.5rem" }}>
            Selecione um arquivo do vault — ou faça uma busca. O vault é indexado
            continuamente (FTS + tags + graph).
          </p>
        )}
      </div>
    </div>
  );
}
