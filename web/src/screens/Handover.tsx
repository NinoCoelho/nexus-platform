// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Handover (recipient): read-only view of an offboarded colleague's account, with
// a selection basket that copies chosen files (and, if granted, chats) into the
// recipient's own vault. Only shown when the user holds an active grant.

import { useCallback, useEffect, useMemo, useState } from "react";
import { api, ApiError } from "../api";
import { errorMessage, useT, type I18nKey } from "../i18n";
import { Button } from "../components/Button";
import { Tabs } from "../components/Tabs";
import { Badge, EmptyState, Skeleton } from "../components/ui";
import TreePane from "../components/handover/TreePane";
import {
  EMPTY_FILTERS, EMPTY_SELECTION, TYPE_FILTERS, addFiles, baseName, buildSearchQuery, checkLimits, classifyError,
  fmtBytes, groupSkipped, hasActiveFilter, isEmptySelection, previewMode, removeItem, selectionStats,
  toImportRequest, toggleFile, toggleFolder,
  type Filters, type Limits, type Selection, type Skipped, type TreeEntry,
} from "../components/handover/model";
import "../styles/handover.css";

export type HandoverGrant = {
  id: string; source_user_id: string; source_email: string; source_name: string;
  include_history: boolean; created_at: string;
};
type GrantsResp = { grants: HandoverGrant[]; limits: Limits };
type Hit = { path: string; snippet: string; size: number | null; mtime: number | null };
type Preview = { path: string; binary: boolean; truncated: boolean; content: string };
type SessionRow = { id: string; title: string; updated_at: string | null };
type DryRun = { dry_run: true; dest_dir: string; files: number; sessions: number; bytes: number; skipped: Skipped[] };
type ImportResult = {
  dest_dir: string; count: number; bytes: number; skipped: Skipped[];
  imported: { src: string; dest: string; bytes: number; kind: string }[];
};

/** FTS5 snippet (`<mark>…</mark>`) as React elements — no innerHTML. */
function Snippet({ text }: { text: string }) {
  const parts = text.replace(/\s+/g, " ").split(/<\/?mark>/);
  return <>{parts.map((p, i) => (i % 2 ? <mark key={i}>{p}</mark> : p))}</>;
}

export default function Handover({ onOpenInVault, onGoToVault, onGrantsChanged }: {
  onOpenInVault: (path: string) => void;
  onGoToVault: () => void;
  onGrantsChanged?: (n: number) => void;
}) {
  const { t } = useT();
  const [grants, setGrants] = useState<HandoverGrant[] | null>(null);
  const [limits, setLimits] = useState<Limits>({ max_import_files: 300, max_import_bytes: 64 * 1024 * 1024 });
  const [loadError, setLoadError] = useState("");
  const [srcId, setSrcId] = useState("");
  // Revoked grant / deleted account detected while browsing: keep the notice even
  // though the refreshed grant list no longer contains the source.
  const [gone, setGone] = useState(false);

  const loadGrants = useCallback(async () => {
    try {
      const r = await api<GrantsResp>("GET", "/api/handover/grants");
      setGrants(r.grants);
      setLimits(r.limits);
      setSrcId((cur) => (r.grants.some((g) => g.source_user_id === cur) ? cur : (r.grants[0]?.source_user_id ?? "")));
      onGrantsChanged?.(r.grants.length);
    } catch (e) {
      setLoadError(errorMessage(e));
      setGrants([]);
    }
  }, [onGrantsChanged]);
  useEffect(() => { void loadGrants(); }, [loadGrants]);

  const grant = grants?.find((g) => g.source_user_id === srcId) ?? null;

  if (grants === null) {
    return <div className="ho"><Skeleton style={{ height: 34 }} /></div>;
  }
  if (gone) {
    return (
      <div className="ho">
        <h2 className="ho-title">{t("handover.goneTitle")}</h2>
        <p>{t("handover.goneText")}</p>
        <div className="ho-actions">
          <Button variant="primary" onClick={onGoToVault}>{t("handover.goneVault")}</Button>
          {grant && <Button variant="ghost" onClick={() => setGone(false)}>{t("common.back")}</Button>}
        </div>
      </div>
    );
  }
  if (!grant) {
    return (
      <div className="ho">
        <h2 className="ho-title">{t("handover.title")}</h2>
        {loadError && <div className="banner" role="alert">{loadError}</div>}
        <EmptyState message={t("handover.none")} />
      </div>
    );
  }
  return (
    <SourceView
      key={grant.source_user_id}
      grant={grant}
      grants={grants}
      limits={limits}
      onPickSource={setSrcId}
      onOpenInVault={onOpenInVault}
      onGone={() => { setGone(true); void loadGrants(); }}
    />
  );
}

function SourceView({ grant, grants, limits, onPickSource, onOpenInVault, onGone }: {
  grant: HandoverGrant; grants: HandoverGrant[]; limits: Limits;
  onPickSource: (id: string) => void; onOpenInVault: (path: string) => void; onGone: () => void;
}) {
  const { t } = useT();
  const base = `/api/handover/${encodeURIComponent(grant.source_user_id)}`;
  const [tab, setTab] = useState("files");
  const [entries, setEntries] = useState<TreeEntry[] | null>(null);
  const [selection, setSelection] = useState<Selection>(EMPTY_SELECTION);
  const [sessionSel, setSessionSel] = useState<ReadonlySet<string>>(new Set());
  const [sessions, setSessions] = useState<SessionRow[] | null>(null);
  const [filters, setFilters] = useState<Filters>(EMPTY_FILTERS);
  const [hits, setHits] = useState<Hit[] | null>(null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [dry, setDry] = useState<DryRun | null>(null);
  const [result, setResult] = useState<ImportResult | null>(null);
  const [busy, setBusy] = useState<"" | "search" | "dry" | "import">("");
  const [error, setError] = useState("");

  /** Shared failure path: revoked/deleted grant -> friendly state; else the message. */
  const fail = useCallback((e: unknown) => {
    const kind = e instanceof ApiError ? classifyError(e.status, String((e.body as { code?: string } | null)?.code ?? "")) : "other";
    if (kind === "gone") { onGone(); return; }
    setError(errorMessage(e));
  }, [onGone]);

  useEffect(() => {
    let off = false;
    api<{ entries: TreeEntry[] }>("GET", `${base}/tree`).then(
      (r) => { if (!off) setEntries(r.entries); },
      (e) => { if (!off) { setEntries([]); fail(e); } },
    );
    return () => { off = true; };
  }, [base, fail]);

  useEffect(() => {
    if (tab !== "sessions" || sessions !== null) return;
    api<{ sessions: SessionRow[] }>("GET", `${base}/sessions`).then(
      (r) => setSessions(r.sessions),
      (e) => { setSessions([]); fail(e); },
    );
  }, [tab, sessions, base, fail]);

  const all = useMemo(() => entries ?? [], [entries]);
  const stats = useMemo(() => selectionStats(selection, all), [selection, all]);
  const limitCheck = checkLimits(stats, sessionSel.size, limits);
  const folders = useMemo(() => all.filter((e) => e.type === "dir").map((e) => e.path).sort(), [all]);
  const nothing = isEmptySelection(selection) && sessionSel.size === 0;

  const resetOutcome = () => { setDry(null); setResult(null); setError(""); };
  const changeSelection = (s: Selection) => { setSelection(s); resetOutcome(); };

  async function runSearch() {
    setBusy("search"); setError("");
    try {
      const r = await api<{ results: Hit[] }>("GET", `${base}/search?${buildSearchQuery(filters)}`);
      setHits(r.results);
    } catch (e) { fail(e); } finally { setBusy(""); }
  }

  async function openPreview(path: string) {
    setError("");
    try {
      setPreview(await api<Preview>("GET", `${base}/file?path=${encodeURIComponent(path)}`));
    } catch (e) { fail(e); }
  }

  async function runImport(dryRun: boolean) {
    setBusy(dryRun ? "dry" : "import"); setError("");
    try {
      const r = await api<DryRun | ImportResult>("POST", `${base}/import`, toImportRequest(selection, sessionSel, dryRun));
      if (dryRun) { setDry(r as DryRun); setResult(null); } else { setResult(r as ImportResult); setDry(null); }
    } catch (e) { fail(e); } finally { setBusy(""); }
  }

  const reasonLabel = (reason: string) => {
    const k = `handover.reason.${reason}` as I18nKey;
    return ["not_found", "not_allowed", "too_large"].includes(reason) ? t(k) : t("handover.reason.other", { reason });
  };
  const skippedView = (skipped: Skipped[]) => skipped.length > 0 && (
    <div className="ho-skipped">
      <strong>{t("handover.skippedTitle", { n: skipped.length })}</strong>
      <ul>
        {groupSkipped(skipped).map((g) => (
          <li key={g.reason}>{reasonLabel(g.reason)}: <span className="muted">{g.paths.slice(0, 5).join(", ")}{g.paths.length > 5 ? ` +${g.paths.length - 5}` : ""}</span></li>
        ))}
      </ul>
    </div>
  );

  const filesPane = (
    <div className="ho-cols">
      <section className="ho-pane">
        <h3>{t("handover.treeTitle")}</h3>
        {entries === null ? <Skeleton style={{ height: 34 }} /> : (
          <TreePane
            entries={entries}
            selection={selection}
            onToggleFile={(p) => changeSelection(toggleFile(selection, p))}
            onToggleFolder={(p) => changeSelection(toggleFolder(selection, p))}
            onPreview={(p) => void openPreview(p)}
          />
        )}
      </section>

      <section className="ho-pane">
        <form className="ho-search" onSubmit={(e) => { e.preventDefault(); void runSearch(); }}>
          <input
            type="search" value={filters.q} placeholder={t("handover.searchPh")} aria-label={t("handover.searchPh")}
            onChange={(e) => setFilters({ ...filters, q: e.target.value })}
          />
          <select aria-label={t("handover.filterType")} value={filters.type} onChange={(e) => setFilters({ ...filters, type: e.target.value })}>
            <option value="">{t("handover.typeAny")}</option>
            {TYPE_FILTERS.map((k) => <option key={k} value={k}>{t(`handover.type.${k}` as I18nKey)}</option>)}
          </select>
          <select aria-label={t("handover.filterFolder")} value={filters.folder} onChange={(e) => setFilters({ ...filters, folder: e.target.value })}>
            <option value="">{t("handover.folderAny")}</option>
            {folders.map((f) => <option key={f} value={f}>{f}</option>)}
          </select>
          <label className="ho-date"><span>{t("handover.since")}</span><input type="date" value={filters.since} onChange={(e) => setFilters({ ...filters, since: e.target.value })} /></label>
          <label className="ho-date"><span>{t("handover.until")}</span><input type="date" value={filters.until} onChange={(e) => setFilters({ ...filters, until: e.target.value })} /></label>
          <Button type="submit" variant="primary" size="compact" loading={busy === "search"} disabled={!hasActiveFilter(filters)}>{t("handover.searchBtn")}</Button>
          {(hits !== null || hasActiveFilter(filters)) && (
            <Button type="button" variant="ghost" size="compact" onClick={() => { setFilters(EMPTY_FILTERS); setHits(null); }}>{t("handover.clearFilters")}</Button>
          )}
        </form>

        {hits !== null && (
          <>
            <div className="ho-results-head">
              <strong>{t("handover.resultsTitle", { n: hits.length })}</strong>
              {hits.length > 0 && (
                <Button size="compact" variant="secondary" onClick={() => changeSelection(addFiles(selection, hits.map((h) => h.path)))}>{t("handover.addAll")}</Button>
              )}
            </div>
            {hits.length === 0 ? <p className="muted">{t("handover.noResults")}</p> : (
              <ul className="ho-hits">
                {hits.map((h) => {
                  const picked = selection.files.has(h.path);
                  return (
                    <li key={h.path}>
                      <div className="ho-hit-head">
                        <button type="button" className="link ho-name" onClick={() => void openPreview(h.path)} title={t("handover.preview")}>{h.path}</button>
                        <span className="muted ho-size">{fmtBytes(h.size)}</span>
                        <Button size="compact" variant="ghost" disabled={picked} onClick={() => changeSelection(addFiles(selection, [h.path]))}>
                          {picked ? t("handover.added") : t("handover.add")}
                        </Button>
                      </div>
                      {h.snippet && <div className="muted ho-snippet"><Snippet text={h.snippet} /></div>}
                    </li>
                  );
                })}
              </ul>
            )}
          </>
        )}

        {preview && (
          <div className="ho-preview">
            <div className="ho-results-head">
              <strong>{t("handover.previewTitle", { path: preview.path })}</strong>
              <Button size="compact" variant="ghost" onClick={() => setPreview(null)}>{t("common.close")}</Button>
            </div>
            {previewMode(preview) === "binary" ? (
              <p className="muted">{t("handover.previewBinary")}</p>
            ) : (
              <>
                {preview.truncated && <p className="muted">{t("handover.previewTruncated")}</p>}
                <pre>{preview.content}</pre>
              </>
            )}
          </div>
        )}
      </section>
    </div>
  );

  const sessionsPane = (
    <section className="ho-pane">
      <p className="settings-help">{t("handover.sessionsHelp")}</p>
      {sessions === null ? <Skeleton style={{ height: 34 }} /> : sessions.length === 0 ? (
        <p className="muted">{t("handover.sessionsEmpty")}</p>
      ) : (
        <ul className="ho-hits">
          {sessions.map((s) => (
            <li key={s.id}>
              <label className="ho-hit-head">
                <input
                  type="checkbox" checked={sessionSel.has(s.id)}
                  onChange={() => {
                    const n = new Set(sessionSel);
                    if (n.has(s.id)) n.delete(s.id); else n.add(s.id);
                    setSessionSel(n); resetOutcome();
                  }}
                />
                <span className="ho-name">{s.title || t("handover.untitled")}</span>
              </label>
            </li>
          ))}
        </ul>
      )}
    </section>
  );

  const basket = (
    <aside className="ho-basket" aria-label={t("handover.basketTitle")}>
      <h3>{t("handover.basketTitle")}</h3>
      {nothing ? <p className="muted">{t("handover.basketEmpty")}</p> : (
        <>
          <p><strong>{t("handover.basketSummary", { files: stats.files, size: fmtBytes(stats.bytes) })}</strong>
            {sessionSel.size > 0 && <><br />{t("handover.basketSessions", { n: sessionSel.size })}</>}</p>
          <ul className="ho-basket-list">
            {[...selection.folders].sort().map((f) => (
              <li key={`d:${f}`}><span title={t("handover.basketFolder")}>{f}/</span>
                <button type="button" className="link" onClick={() => changeSelection(removeItem(selection, f, "dir"))}>{t("handover.remove")}</button></li>
            ))}
            {[...selection.files].sort().map((f) => (
              <li key={`f:${f}`}><span title={f}>{baseName(f)}</span>
                <button type="button" className="link" onClick={() => changeSelection(removeItem(selection, f, "file"))}>{t("handover.remove")}</button></li>
            ))}
          </ul>
          <Button size="compact" variant="ghost" onClick={() => { changeSelection(EMPTY_SELECTION); setSessionSel(new Set()); }}>{t("handover.clearAll")}</Button>
        </>
      )}
      <p className="muted ho-limits">{t("handover.limits", { files: limits.max_import_files, size: fmtBytes(limits.max_import_bytes) })}</p>
      {limitCheck.tooManyFiles && <div className="banner" role="alert">{t("handover.overFiles")}</div>}
      {limitCheck.tooLarge && <div className="banner" role="alert">{t("handover.overSize")}</div>}
      <div className="ho-actions">
        <Button variant="secondary" loading={busy === "dry"} disabled={nothing || !limitCheck.ok || busy !== ""} onClick={() => void runImport(true)}>{t("handover.dryRun")}</Button>
        <Button variant="primary" loading={busy === "import"} disabled={nothing || !limitCheck.ok || busy !== ""} onClick={() => void runImport(false)}>
          {busy === "import" ? t("handover.importing") : t("handover.import")}
        </Button>
      </div>

      {dry && (
        <div className="ho-outcome" role="status">
          <strong>{t("handover.dryTitle")}</strong>
          <p>{dry.files + dry.sessions === 0 ? t("handover.dryNothing") : t("handover.dryText", { files: dry.files, sessions: dry.sessions, size: fmtBytes(dry.bytes), dir: dry.dest_dir })}</p>
          {skippedView(dry.skipped)}
        </div>
      )}
      {result && (
        <div className="ho-outcome" role="status">
          <strong>{t("handover.resultTitle")}</strong>
          <p>{t("handover.resultText", { count: result.count, size: fmtBytes(result.bytes), dir: result.dest_dir })}</p>
          {skippedView(result.skipped)}
          <div className="ho-actions">
            {result.imported[0] && <Button size="compact" variant="primary" onClick={() => onOpenInVault(`${result.dest_dir}/`)}>{t("handover.openInVault")}</Button>}
            <Button size="compact" variant="secondary" onClick={() => { setSelection(EMPTY_SELECTION); setSessionSel(new Set()); resetOutcome(); }}>{t("handover.importMore")}</Button>
          </div>
        </div>
      )}
    </aside>
  );

  return (
    <div className="ho">
      <header className="ho-head">
        <h2 className="ho-title">{t("handover.title")}</h2>
        {grants.length > 1 ? (
          <label className="ho-source">
            <span>{t("handover.source")}</span>
            <select value={grant.source_user_id} onChange={(e) => onPickSource(e.target.value)}>
              {grants.map((g) => <option key={g.id} value={g.source_user_id}>{g.source_email}</option>)}
            </select>
          </label>
        ) : <Badge>{grant.source_email}</Badge>}
      </header>
      <p className="banner ho-readonly" role="note">{t("handover.readOnly")}</p>
      {error && <div className="banner" role="alert">{error}</div>}
      <div className="ho-layout">
        <div className="ho-main">
          {grant.include_history ? (
            <Tabs label={t("handover.title")} active={tab} onChange={setTab} tabs={[
              { id: "files", label: t("handover.tabFiles") },
              { id: "sessions", label: t("handover.tabSessions") },
            ]}>
              {tab === "files" ? filesPane : sessionsPane}
            </Tabs>
          ) : filesPane}
        </div>
        {basket}
      </div>
    </div>
  );
}
