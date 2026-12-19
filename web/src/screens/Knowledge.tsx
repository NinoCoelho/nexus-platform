// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import "../styles/vault.css";
import "../styles/knowledge.css";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api } from "../api";
import { Button } from "../components/Button";
import { ConfirmDialog, Dialog, EmptyState, toast } from "../components/ui";
import { RichMarkdown } from "../components/markdown/RichMarkdown";
import ProposalsDialog from "../components/kb/ProposalsDialog";
import { errorMessage, useT } from "../i18n";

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
  const { t } = useT();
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
  const [propOpen, setPropOpen] = useState(false);
  const [pending, setPending] = useState(0);
  const searchSeq = useRef(0);

  const refresh = useCallback(async () => {
    try {
      setTree(await api<Tree>("GET", "/kb/tree"));
      setError("");
    } catch (e) {
      setError(errorMessage(e));
    }
  }, []);
  useEffect(() => {
    void refresh();
  }, [refresh]);
  const canWrite = !!tree?.can_write;
  const refreshPending = useCallback(() => {
    if (!canWrite) return;
    api<{ pending: number }>("GET", "/kb/proposals/count").then((r) => setPending(r.pending)).catch(() => setPending(0));
  }, [canWrite]);
  useEffect(() => { refreshPending(); }, [refreshPending]);

  const open = useCallback(async (uri: string) => {
    try {
      const d = await api<Doc>("GET", `/kb/doc?uri=${encodeURIComponent(uri)}`);
      setDoc(d);
      setEditing(false);
      setDraft(d.content);
      setError("");
    } catch {
      setDoc(null);
      setError(t("kb.err.notFound"));
    }
  }, [t]);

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
    const timer = setTimeout(() => {
      api<{ results: Hit[] }>("GET", `/kb/search?q=${encodeURIComponent(q)}&limit=20`)
        .then((r) => seq === searchSeq.current && setHits(r.results))
        .catch(() => seq === searchSeq.current && setHits([]));
    }, 250);
    return () => clearTimeout(timer);
  }, [query]);

  const isKbDoc = doc?.source === "kb";
  const canEdit = !!tree?.can_write && isKbDoc;

  async function save() {
    if (!doc) return;
    try {
      await api("PUT", "/kb/doc", { space: doc.space, path: doc.path, content: draft });
      toast(t("kb.toast.saved"));
      setEditing(false);
      await open(doc.uri);
      void refresh();
    } catch (e) {
      toast(errorMessage(e), "error");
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
      toast(errorMessage(e), "error");
    }
  }

  async function createSpace() {
    if (newSpace === null) return;
    try {
      await api("POST", "/kb/spaces", { name: newSpace });
      setNewSpace(null);
      void refresh();
      toast(t("kb.toast.spaceCreated"));
    } catch (e) {
      toast(errorMessage(e), "error");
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
      toast(errorMessage(e), "error");
    }
  }

  const spaces = useMemo(() => tree?.spaces ?? [], [tree]);

  return (
    <div className="vault-wrap kb-wrap">
      <aside className="vault-sidebar" aria-label={t("kb.sidebar.aria")}>
        <div className="vault-search">
          <input
            className="input"
            placeholder={t("kb.search.placeholder")}
            aria-label={t("kb.search.aria")}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        </div>
        {hits !== null ? (
          <div className="vault-results">
            <div className="vault-label">{t("kb.results")}</div>
            {hits.length === 0 && <p className="vault-tree-empty">{t("kb.noResults")}</p>}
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
              <span>{t("kb.spaces")}</span>
              {tree?.can_write && (
                <button type="button" className="link" onClick={() => setNewSpace("")}>
                  {t("kb.newSpaceLink")}
                </button>
              )}
            </div>
            {canWrite && (
              <div className="vault-label vault-label-row">
                <button type="button" className="link" onClick={() => setPropOpen(true)}>
                  {t("kb.prop.button", { n: pending })}
                </button>
              </div>
            )}
            <nav className="vault-tree">
              {tree && spaces.length === 0 && (
                <p className="vault-tree-empty">{t("kb.noSpaces")}</p>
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
            <span className="vault-dir">{doc ? (doc.source === "sp" ? "SharePoint" : doc.space) : t("kb.crumb.default")}</span>
            <span className="vault-name">{doc ? doc.title : t("kb.crumb.select")}</span>
          </div>
          {doc?.url && (
            <a className="link" href={doc.url} target="_blank" rel="noopener noreferrer">
              {t("kb.openSharepoint")}
            </a>
          )}
          {doc && (
            <Button size="compact" variant="ghost" onClick={() => {
              void navigator.clipboard?.writeText(`[${doc.title}](${doc.uri})`);
              toast(t("kb.citationCopied"));
            }}>
              {t("kb.copyCitation")}
            </Button>
          )}
          {tree?.can_write && (
            <Button
              size="compact"
              variant="secondary"
              disabled={spaces.length === 0}
              onClick={() => setNewDoc({ space: doc?.source === "kb" ? doc.space : spaces[0]?.space ?? "", path: "" })}
            >
              {t("kb.newDoc")}
            </Button>
          )}
          {canEdit && !editing && (
            <Button size="compact" variant="secondary" onClick={() => setEditing(true)}>
              {t("kb.edit")}
            </Button>
          )}
          {canEdit && editing && (
            <>
              <Button size="compact" variant="ghost" onClick={() => { setEditing(false); setDraft(doc?.content ?? ""); }}>
                {t("kb.cancel")}
              </Button>
              <Button size="compact" variant="primary" onClick={() => void save()}>
                {t("kb.save")}
              </Button>
            </>
          )}
          {canEdit && !editing && (
            <Button size="compact" variant="ghost" onClick={() => setConfirmDelete("doc")}>
              {t("kb.delete")}
            </Button>
          )}
          {tree?.is_master && doc?.source === "kb" && (
            <Button size="compact" variant="ghost" onClick={() => setPermSpace(doc.space)}>
              {t("kb.permissions")}
            </Button>
          )}
        </div>
        {error && <div className="banner vault-banner">{error}</div>}
        <div className="vault-scroll">
          {!doc ? (
            <EmptyState message={tree && spaces.length + tree.sharepoint_docs === 0
              ? t("kb.empty.none")
              : t("kb.empty.pick")} />
          ) : editing ? (
            <div className="kb-editor">
              <textarea
                aria-label={t("kb.editor.aria")}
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

      {canWrite && (
        <ProposalsDialog
          open={propOpen}
          spaces={spaces.map((s) => s.space)}
          onClose={() => { setPropOpen(false); refreshPending(); }}
          onChanged={() => { void refresh(); refreshPending(); }}
        />
      )}
      <Dialog
        open={newDoc !== null}
        title={t("kb.newDoc")}
        onClose={() => setNewDoc(null)}
        actions={
          <>
            <Button variant="ghost" onClick={() => setNewDoc(null)}>{t("kb.cancel")}</Button>
            <Button variant="primary" disabled={!newDoc?.path.trim()} onClick={() => void create()}>{t("kb.create")}</Button>
          </>
        }
      >
        <div className="admin-form-grid">
          <label className="settings-field">
            <span>{t("kb.field.space")}</span>
            <select value={newDoc?.space ?? ""} onChange={(e) => newDoc && setNewDoc({ ...newDoc, space: e.target.value })}>
              {spaces.map((s) => <option key={s.space} value={s.space}>{s.space}</option>)}
            </select>
          </label>
          <label className="settings-field">
            <span>{t("kb.field.path")}</span>
            <input
              value={newDoc?.path ?? ""}
              placeholder={t("kb.field.pathPlaceholder")}
              onChange={(e) => newDoc && setNewDoc({ ...newDoc, path: e.target.value })}
            />
          </label>
        </div>
      </Dialog>

      <Dialog
        open={newSpace !== null}
        title={t("kb.newSpace.title")}
        onClose={() => setNewSpace(null)}
        actions={
          <>
            <Button variant="ghost" onClick={() => setNewSpace(null)}>{t("kb.cancel")}</Button>
            <Button variant="primary" disabled={!newSpace?.trim()} onClick={() => void createSpace()}>{t("kb.create")}</Button>
          </>
        }
      >
        <p className="settings-help">
          {t("kb.newSpace.help")}
        </p>
        <label className="settings-field">
          <span>{t("kb.field.name")}</span>
          <input value={newSpace ?? ""} placeholder={t("kb.field.namePlaceholder")} onChange={(e) => setNewSpace(e.target.value)} />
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
        title={confirmDelete === "space" ? t("kb.deleteSpace") : t("kb.deleteDoc")}
        message={
          confirmDelete === "space"
            ? t("kb.confirm.deleteSpace", { name: permSpace ?? "" })
            : t("kb.confirm.deleteDoc", { title: doc?.title ?? "" })
        }
        confirmLabel={t("kb.delete")}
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
  const { t } = useT();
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
      .catch((e) => toast(errorMessage(e), "error"))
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
      toast(t("kb.toast.permSaved"));
      onClose();
    } catch (e) {
      toast(errorMessage(e), "error");
    }
  }

  return (
    <Dialog
      open
      title={t("kb.perm.title", { space })}
      onClose={onClose}
      actions={
        <>
          <Button variant="destructive" onClick={onDelete}>{t("kb.deleteSpace")}</Button>
          <Button variant="ghost" onClick={onClose}>{t("kb.cancel")}</Button>
          <Button variant="primary" onClick={() => void save()} disabled={loading}>{t("kb.save")}</Button>
        </>
      }
    >
      <p className="settings-help">
        {t("kb.perm.help")}
      </p>
      <label className="kb-check">
        <input type="checkbox" checked={selected.has("*")} onChange={() => toggle("*")} />
        <span>{t("kb.perm.all")}</span>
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
