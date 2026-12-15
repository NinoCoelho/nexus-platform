import "../styles/vault.css";
import "../styles/knowledge.css";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api } from "../api";
import { Button } from "../components/Button";
import { ConfirmDialog, Dialog, EmptyState, toast } from "../components/ui";
import { RichMarkdown } from "../components/markdown/RichMarkdown";

type KbDocRef = { path: string; title: string; uri: string };
type Tree = {
  spaces: { space: string; docs: KbDocRef[] }[];
  can_write: boolean;
  is_master: boolean;
  sharepoint_docs: number;
  sharepoint: { uri: string; title: string; url: string }[];
};
type Hit = { uri: string; title: string; snippet: string; source: string; url: string };
type Doc = { uri: string; title: string; content: string; url: string; source: string; space: string; path: string };
type Group = { id: string; name: string };

/** Realce do snippet FTS ("[termo]") sem injetar HTML. */
function Snippet({ text }: { text: string }) {
  const parts = text.split(/(\[[^\]]+\])/g);
  return (
    <span className="vault-snippet">
      {parts.map((p, i) =>
        /^\[[^\]]+\]$/.test(p) ? <mark key={i}>{p.slice(1, -1)}</mark> : <span key={i}>{p}</span>,
      )}
    </span>
  );
}

export default function Knowledge({
  openUri,
  onConsumedOpenUri,
}: {
  openUri?: string | null;
  onConsumedOpenUri?: () => void;
}) {
  const [tree, setTree] = useState<Tree | null>(null);
  const [error, setError] = useState("");
  const [query, setQuery] = useState("");
  const [hits, setHits] = useState<Hit[] | null>(null);
  const [doc, setDoc] = useState<Doc | null>(null);
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState("");
  const [newDoc, setNewDoc] = useState<{ space: string; path: string } | null>(null);
  const [newSpace, setNewSpace] = useState<string | null>(null);
  const [permSpace, setPermSpace] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState<"doc" | "space" | null>(null);
  const [openSpaces, setOpenSpaces] = useState<Record<string, boolean>>({});
  const searchSeq = useRef(0);

  const refresh = useCallback(async () => {
    try {
      setTree(await api<Tree>("GET", "/kb/tree"));
      setError("");
    } catch (e) {
      setError(String(e));
    }
  }, []);
  useEffect(() => {
    void refresh();
  }, [refresh]);

  const open = useCallback(async (uri: string) => {
    try {
      const d = await api<Doc>("GET", `/kb/doc?uri=${encodeURIComponent(uri)}`);
      setDoc(d);
      setEditing(false);
      setDraft(d.content);
      setError("");
    } catch {
      setDoc(null);
      setError("Documento não encontrado — ele pode ter sido removido ou você não tem acesso.");
    }
  }, []);

  useEffect(() => {
    if (!openUri) return;
    void open(openUri);
    onConsumedOpenUri?.();
  }, [openUri, open, onConsumedOpenUri]);

  // busca com debounce; descarta respostas atrasadas
  useEffect(() => {
    const q = query.trim();
    if (!q) {
      setHits(null);
      return;
    }
    const seq = ++searchSeq.current;
    const t = setTimeout(() => {
      api<{ results: Hit[] }>("GET", `/kb/search?q=${encodeURIComponent(q)}&limit=20`)
        .then((r) => seq === searchSeq.current && setHits(r.results))
        .catch(() => seq === searchSeq.current && setHits([]));
    }, 250);
    return () => clearTimeout(t);
  }, [query]);

  const isKbDoc = doc?.source === "kb";
  const canEdit = !!tree?.can_write && isKbDoc;

  async function save() {
    if (!doc) return;
    try {
      await api("PUT", "/kb/doc", { space: doc.space, path: doc.path, content: draft });
      toast("Documento salvo e reindexado");
      setEditing(false);
      await open(doc.uri);
      void refresh();
    } catch (e) {
      toast(String(e), "error");
    }
  }

  async function create() {
    if (!newDoc) return;
    const path = newDoc.path.trim().replace(/^\/+/, "");
    const full = path.toLowerCase().endsWith(".md") ? path : `${path}.md`;
    try {
      const r = await api<{ uri: string }>("PUT", "/kb/doc", {
        space: newDoc.space,
        path: full,
        content: `# ${full.replace(/\.md$/i, "").split("/").pop()}\n\n`,
      });
      setNewDoc(null);
      await refresh();
      await open(r.uri);
      setEditing(true);
    } catch (e) {
      toast(String(e), "error");
    }
  }

  async function createSpace() {
    if (newSpace === null) return;
    try {
      await api("POST", "/kb/spaces", { name: newSpace });
      setNewSpace(null);
      void refresh();
      toast("Espaço criado — conceda leitura a um grupo em “Permissões”");
    } catch (e) {
      toast(String(e), "error");
    }
  }

  async function remove() {
    try {
      if (confirmDelete === "doc" && doc) {
        await api("DELETE", `/kb/doc?uri=${encodeURIComponent(doc.uri)}`);
        setDoc(null);
      } else if (confirmDelete === "space" && permSpace) {
        await api("DELETE", `/kb/spaces/${encodeURIComponent(permSpace)}`);
        setPermSpace(null);
        setDoc(null);
      }
      setConfirmDelete(null);
      void refresh();
    } catch (e) {
      toast(String(e), "error");
    }
  }

  const spaces = useMemo(() => tree?.spaces ?? [], [tree]);

  return (
    <div className="vault-wrap kb-wrap">
      <aside className="vault-sidebar" aria-label="Base de Conhecimento">
        <div className="vault-search">
          <input
            className="input"
            placeholder="Buscar na base…"
            aria-label="Buscar na Base de Conhecimento"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        </div>
        {hits !== null ? (
          <div className="vault-results">
            <div className="vault-label">Resultados</div>
            {hits.length === 0 && <p className="vault-tree-empty">Nada encontrado.</p>}
            {hits.map((h) => (
              <button
                key={h.uri}
                type="button"
                className="vault-item vault-result"
                onClick={() => void open(h.uri)}
              >
                <strong>{h.title}</strong>
                {h.source === "sp" && <span className="kb-badge">SharePoint</span>}
                <Snippet text={h.snippet} />
              </button>
            ))}
          </div>
        ) : (
          <>
            <div className="vault-label vault-label-row">
              <span>Espaços</span>
              {tree?.can_write && (
                <button type="button" className="link" onClick={() => setNewSpace("")}>
                  + espaço
                </button>
              )}
            </div>
            <nav className="vault-tree">
              {tree && spaces.length === 0 && (
                <p className="vault-tree-empty">Nenhum espaço disponível para você.</p>
              )}
              {spaces.map((s) => (
                <div key={s.space}>
                  <button
                    type="button"
                    className="vault-item vault-folder"
                    aria-expanded={!!openSpaces[s.space]}
                    onClick={() => setOpenSpaces({ ...openSpaces, [s.space]: !openSpaces[s.space] })}
                  >
                    <span className="vault-caret">{openSpaces[s.space] ? "▾" : "▸"}</span>
                    {s.space}
                    <span className="kb-count">{s.docs.length}</span>
                  </button>
                  {openSpaces[s.space] &&
                    s.docs.map((d) => (
                      <button
                        key={d.uri}
                        type="button"
                        className={`vault-item ${doc?.uri === d.uri ? "active" : ""}`}
                        style={{ paddingLeft: "calc(var(--space-3) * 2)" }}
                        title={d.path}
                        onClick={() => void open(d.uri)}
                      >
                        {d.title}
                      </button>
                    ))}
                </div>
              ))}
              {tree && tree.sharepoint_docs > 0 && (
                <div>
                  <button
                    type="button"
                    className="vault-item vault-folder"
                    aria-expanded={!!openSpaces["@sp"]}
                    onClick={() => setOpenSpaces({ ...openSpaces, "@sp": !openSpaces["@sp"] })}
                  >
                    <span className="vault-caret">{openSpaces["@sp"] ? "▾" : "▸"}</span>
                    SharePoint
                    <span className="kb-count">{tree.sharepoint_docs}</span>
                  </button>
                  {openSpaces["@sp"] &&
                    tree.sharepoint.map((d) => (
                      <button
                        key={d.uri}
                        type="button"
                        className={`vault-item ${doc?.uri === d.uri ? "active" : ""}`}
                        style={{ paddingLeft: "calc(var(--space-3) * 2)" }}
                        onClick={() => void open(d.uri)}
                      >
                        {d.title}
                      </button>
                    ))}
                </div>
              )}
            </nav>
          </>
        )}
      </aside>

      <section className="vault-main">
        <div className="vault-toolbar">
          <div className="vault-crumb">
            <span className="vault-dir">{doc ? (doc.source === "sp" ? "SharePoint" : doc.space) : "Conhecimento"}</span>
            <span className="vault-name">{doc ? doc.title : "Selecione um documento"}</span>
          </div>
          {doc?.url && (
            <a className="link" href={doc.url} target="_blank" rel="noopener noreferrer">
              Abrir no SharePoint
            </a>
          )}
          {doc && (
            <Button size="compact" variant="ghost" onClick={() => {
              void navigator.clipboard?.writeText(`[${doc.title}](${doc.uri})`);
              toast("Citação kb:// copiada");
            }}>
              Copiar citação
            </Button>
          )}
          {tree?.can_write && (
            <Button
              size="compact"
              variant="secondary"
              disabled={spaces.length === 0}
              onClick={() => setNewDoc({ space: doc?.source === "kb" ? doc.space : spaces[0]?.space ?? "", path: "" })}
            >
              Novo documento
            </Button>
          )}
          {canEdit && !editing && (
            <Button size="compact" variant="secondary" onClick={() => setEditing(true)}>
              Editar
            </Button>
          )}
          {canEdit && editing && (
            <>
              <Button size="compact" variant="ghost" onClick={() => { setEditing(false); setDraft(doc?.content ?? ""); }}>
                Cancelar
              </Button>
              <Button size="compact" variant="primary" onClick={() => void save()}>
                Salvar
              </Button>
            </>
          )}
          {canEdit && !editing && (
            <Button size="compact" variant="ghost" onClick={() => setConfirmDelete("doc")}>
              Excluir
            </Button>
          )}
          {tree?.is_master && doc?.source === "kb" && (
            <Button size="compact" variant="ghost" onClick={() => setPermSpace(doc.space)}>
              Permissões
            </Button>
          )}
        </div>
        {error && <div className="banner vault-banner">{error}</div>}
        <div className="vault-scroll">
          {!doc ? (
            <EmptyState message={tree && spaces.length + tree.sharepoint_docs === 0
              ? "Nenhum conteúdo disponível para o seu acesso ainda."
              : "Escolha um documento à esquerda ou busque pelo conteúdo."} />
          ) : editing ? (
            <div className="kb-editor">
              <textarea
                aria-label="Conteúdo do documento (markdown)"
                value={draft}
                onChange={(e) => setDraft(e.target.value)}
                spellCheck={false}
              />
            </div>
          ) : (
            <article className="vault-content">
              <RichMarkdown text={doc.content} />
            </article>
          )}
        </div>
      </section>

      <Dialog
        open={newDoc !== null}
        title="Novo documento"
        onClose={() => setNewDoc(null)}
        actions={
          <>
            <Button variant="ghost" onClick={() => setNewDoc(null)}>Cancelar</Button>
            <Button variant="primary" disabled={!newDoc?.path.trim()} onClick={() => void create()}>Criar</Button>
          </>
        }
      >
        <div className="admin-form-grid">
          <label className="settings-field">
            <span>Espaço</span>
            <select value={newDoc?.space ?? ""} onChange={(e) => newDoc && setNewDoc({ ...newDoc, space: e.target.value })}>
              {spaces.map((s) => <option key={s.space} value={s.space}>{s.space}</option>)}
            </select>
          </label>
          <label className="settings-field">
            <span>Caminho</span>
            <input
              value={newDoc?.path ?? ""}
              placeholder="politicas/ferias.md"
              onChange={(e) => newDoc && setNewDoc({ ...newDoc, path: e.target.value })}
            />
          </label>
        </div>
      </Dialog>

      <Dialog
        open={newSpace !== null}
        title="Novo espaço"
        onClose={() => setNewSpace(null)}
        actions={
          <>
            <Button variant="ghost" onClick={() => setNewSpace(null)}>Cancelar</Button>
            <Button variant="primary" disabled={!newSpace?.trim()} onClick={() => void createSpace()}>Criar</Button>
          </>
        }
      >
        <p className="settings-help">
          Um espaço é uma coleção com permissão própria. Minúsculas, números, “-” e “_”.
          Sem grant de grupo, só admin e editores da KB enxergam o espaço.
        </p>
        <label className="settings-field">
          <span>Nome</span>
          <input value={newSpace ?? ""} placeholder="rh" onChange={(e) => setNewSpace(e.target.value)} />
        </label>
      </Dialog>

      {permSpace && (
        <SpacePermissions
          space={permSpace}
          onClose={() => setPermSpace(null)}
          onDelete={() => setConfirmDelete("space")}
        />
      )}

      <ConfirmDialog
        open={confirmDelete !== null}
        title={confirmDelete === "space" ? "Excluir espaço" : "Excluir documento"}
        message={
          confirmDelete === "space"
            ? `Apaga o espaço “${permSpace}” inteiro, com todos os documentos e permissões. Não dá para desfazer.`
            : `Apaga “${doc?.title ?? ""}” da Base de Conhecimento. Não dá para desfazer.`
        }
        confirmLabel="Excluir"
        destructive
        onConfirm={() => void remove()}
        onClose={() => setConfirmDelete(null)}
      />
    </div>
  );
}

/** Permissões de leitura por grupo (só master): quem lê o espaço. */
function SpacePermissions({
  space,
  onClose,
  onDelete,
}: {
  space: string;
  onClose: () => void;
  onDelete: () => void;
}) {
  const [groups, setGroups] = useState<Group[]>([]);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    Promise.all([
      api<Group[]>("GET", "/admin/groups"),
      api<{ grants: Record<string, string[]> }>("GET", "/kb/grants"),
    ])
      .then(([g, grants]) => {
        setGroups(g);
        setSelected(new Set(grants.grants[space] ?? []));
      })
      .catch((e) => toast(String(e), "error"))
      .finally(() => setLoading(false));
  }, [space]);

  const toggle = (id: string) => {
    const next = new Set(selected);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    setSelected(next);
  };

  async function save() {
    try {
      await api("PUT", `/kb/spaces/${encodeURIComponent(space)}/grants`, { subjects: [...selected] });
      toast("Permissões salvas");
      onClose();
    } catch (e) {
      toast(String(e), "error");
    }
  }

  return (
    <Dialog
      open
      title={`Permissões — ${space}`}
      onClose={onClose}
      actions={
        <>
          <Button variant="destructive" onClick={onDelete}>Excluir espaço</Button>
          <Button variant="ghost" onClick={onClose}>Cancelar</Button>
          <Button variant="primary" onClick={() => void save()} disabled={loading}>Salvar</Button>
        </>
      }
    >
      <p className="settings-help">
        Quem pode LER este espaço. Master e editores da KB sempre leem e escrevem.
        Sem nenhum grupo marcado, mais ninguém enxerga o conteúdo.
      </p>
      <label className="kb-check">
        <input type="checkbox" checked={selected.has("*")} onChange={() => toggle("*")} />
        <span>Todos os usuários autenticados</span>
      </label>
      {groups.map((g) => (
        <label key={g.id} className="kb-check">
          <input type="checkbox" checked={selected.has(g.id)} onChange={() => toggle(g.id)} />
          <span>{g.name}</span>
        </label>
      ))}
    </Dialog>
  );
}
