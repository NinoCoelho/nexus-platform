// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Sessions screen (#/sessions) — overview of all conversations with actions.
//
// Consumes GET /api/sessions/overview (contract pinned in apiSessions.ts) and the
// session routes that already exist in the worker (archive / archive-bulk /
// clear-context). The overview endpoint may not exist yet (404) — the
// screen treats it as local state and never breaks.
//
// UX patterns: whole row is clickable and opens a dialog (zero inline editing),
// wide dialog with uppercase h3 sections + muted help + "Close" footer,
// bulk actions via checkbox, client-side search/filters.

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { Button } from "../components/Button";
import { Input } from "../components/Input";
import { Badge, ConfirmDialog, Dialog, EmptyState } from "../components/ui";
import {
  archiveSession,
  archiveSessionsBulk,
  clearSessionContext,
  describeSessionError,
  fetchSessionsOverview,
  type SessionOverview,
} from "../apiSessions";
import { fmtDate, fmtTime as fmtClock, useT, t as tNow } from "../i18n";
import "../styles/sessions.css";

type ArchiveFilter = "ativas" | "arquivadas" | "todas";
type Notice = { tone: "success" | "error"; text: string };

export default function Sessions({ onOpenInChat }: { onOpenInChat: (sessionId: string) => void }) {
  const { t } = useT();
  const [sessions, setSessions] = useState<SessionOverview[] | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [notice, setNotice] = useState<Notice | null>(null);
  const [query, setQuery] = useState("");
  const [archFilter, setArchFilter] = useState<ArchiveFilter>("ativas");
  const [botFilter, setBotFilter] = useState("");
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [dialogFor, setDialogFor] = useState<SessionOverview | null>(null);
  // clear-context targets (1 via dialog, N via bulk) — always goes through ConfirmDialog
  const [confirmClear, setConfirmClear] = useState<SessionOverview[] | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setLoadError("");
    try {
      setSessions(await fetchSessionsOverview(200));
    } catch (e) {
      setSessions(null);
      setLoadError(describeSessionError(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  /** Reloads and keeps the dialog in sync with the updated data. */
  const refresh = useCallback(async () => {
    try {
      const fresh = await fetchSessionsOverview(200);
      setSessions(fresh);
      setLoadError("");
      if (dialogFor) {
        const updated = fresh.find((s) => s.session_id === dialogFor.session_id);
        if (updated) setDialogFor(updated);
        else setDialogFor(null); // saiu da lista (ex.: virou thread sucessor)
      }
    } catch (e) {
      setLoadError(describeSessionError(e));
    }
  }, [dialogFor]);

  // ---- derivados ---------------------------------------------------------

  const bots = useMemo(() => {
    const map = new Map<string, string>();
    for (const s of sessions ?? []) {
      if (s.bot_id && s.bot_name && !map.has(s.bot_id)) map.set(s.bot_id, s.bot_name);
    }
    return [...map.entries()].map(([id, name]) => ({ id, name }));
  }, [sessions]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return (sessions ?? []).filter((s) => {
      if (archFilter === "ativas" && s.archived) return false;
      if (archFilter === "arquivadas" && !s.archived) return false;
      if (botFilter && s.bot_id !== botFilter) return false;
      if (!q) return true;
      const hay = [s.title, s.bot_name ?? "", s.email, s.last_message_preview]
        .join(" ")
        .toLowerCase();
      return hay.includes(q);
    });
  }, [sessions, query, archFilter, botFilter]);

  const groups = useMemo(() => {
    const out: { key: string; label: string; items: SessionOverview[] }[] = [];
    for (const s of filtered) {
      const key = dayKey(s.last_activity);
      const last = out[out.length - 1];
      if (last && last.key === key) last.items.push(s);
      else out.push({ key, label: dayLabel(s.last_activity), items: [s] });
    }
    return out;
  }, [filtered]);

  const filteredIds = useMemo(() => filtered.map((s) => s.session_id), [filtered]);
  const allSelected = filteredIds.length > 0 && filteredIds.every((id) => selected.has(id));
  const someSelected = filteredIds.some((id) => selected.has(id));

  // ---- selection ---------------------------------------------------------

  const toggleOne = (id: string) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const selectAllRef = useRef<HTMLInputElement | null>(null);
  useEffect(() => {
    if (selectAllRef.current) selectAllRef.current.indeterminate = someSelected && !allSelected;
  }, [someSelected, allSelected]);

  const toggleAll = () => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (allSelected) filteredIds.forEach((id) => next.delete(id));
      else filteredIds.forEach((id) => next.add(id));
      return next;
    });
  };

  // ---- bulk actions ------------------------------------------------------

  const selectedTargets = useMemo(
    () => (sessions ?? []).filter((s) => selected.has(s.session_id)),
    [sessions, selected],
  );

  const bulkArchive = async () => {
    const ids = [...selected];
    if (ids.length === 0) return;
    setBusy(true);
    setNotice(null);
    try {
      // endpoint dedicado do worker — ignora o master do coordenador no servidor
      const n = await archiveSessionsBulk(ids);
      setSelected(new Set());
      setNotice({ tone: "success", text: t("sessions.notice.archivedBulk", { n }) });
      await refresh();
    } catch (e) {
      setNotice({ tone: "error", text: describeSessionError(e) });
    } finally {
      setBusy(false);
    }
  };

  const bulkRestore = async () => {
    const ids = [...selected];
    if (ids.length === 0) return;
    setBusy(true);
    setNotice(null);
    try {
      const results = await Promise.allSettled(ids.map((id) => archiveSession(id, false)));
      const ok = results.filter((r) => r.status === "fulfilled").length;
      const fail = results.length - ok;
      setSelected(new Set());
      setNotice(
        fail === 0
          ? { tone: "success", text: t("sessions.notice.restoredBulk", { n: ok }) }
          : { tone: "error", text: t("sessions.notice.restorePartial", { ok, fail }) },
      );
      await refresh();
    } finally {
      setBusy(false);
    }
  };

  const bulkClearContext = () => setConfirmClear(selectedTargets);

  const runClearContext = async (targets: SessionOverview[]) => {
    setBusy(true);
    setNotice(null);
    try {
      const results = await Promise.allSettled(
        targets.map((x) => clearSessionContext(x.session_id)),
      );
      const ok = results.filter((r) => r.status === "fulfilled").length;
      const fail = results.length - ok;
      setSelected(new Set());
      setDialogFor(null);
      setNotice(
        fail === 0
          ? {
              tone: "success",
              text: t("sessions.notice.clearedBulk", { n: ok }),
            }
          : { tone: "error", text: t("sessions.notice.clearPartial", { ok, fail }) },
      );
      await refresh();
    } finally {
      setBusy(false);
    }
  };

  // ---- dialog actions ----------------------------------------------------

  const toggleArchiveSingle = async (s: SessionOverview) => {
    setBusy(true);
    setNotice(null);
    try {
      await archiveSession(s.session_id, !s.archived);
      setNotice({
        tone: "success",
        text: s.archived ? t("sessions.notice.restored") : t("sessions.notice.archived"),
      });
      await refresh();
    } catch (e) {
      setNotice({ tone: "error", text: describeSessionError(e) });
    } finally {
      setBusy(false);
    }
  };

  const openInChat = (sessionId: string) => {
    setDialogFor(null);
    onOpenInChat(sessionId);
  };

  // ---- render ------------------------------------------------------------

  return (
    <div className="sessions">
      {loadError && (
        <div className="banner sessions-banner error" role="alert">
          <span>{loadError}</span>
          <button
            className="banner-dismiss"
            onClick={() => setLoadError("")}
            aria-label={t("sessions.banner.dismissError")}
            title={t("sessions.banner.dismiss")}
          >
            ✕
          </button>
        </div>
      )}
      {notice && (
        <div className={`banner sessions-banner ${notice.tone}`} role="status">
          <span>{notice.text}</span>
          <button
            className="banner-dismiss"
            onClick={() => setNotice(null)}
            aria-label={t("sessions.banner.dismissNotice")}
            title={t("sessions.banner.dismiss")}
          >
            ✕
          </button>
        </div>
      )}

      <div className="sessions-toolbar">
        <Input
          className="sessions-search"
          placeholder={t("sessions.search.placeholder")}
          aria-label={t("sessions.search.label")}
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        <select
          aria-label={t("sessions.filter.stateLabel")}
          value={archFilter}
          onChange={(e) => setArchFilter(e.target.value as ArchiveFilter)}
        >
          <option value="ativas">{t("sessions.filter.active")}</option>
          <option value="arquivadas">{t("sessions.filter.archived")}</option>
          <option value="todas">{t("sessions.filter.all")}</option>
        </select>
        <select
          aria-label={t("sessions.filter.botLabel")}
          value={botFilter}
          onChange={(e) => setBotFilter(e.target.value)}
        >
          <option value="">{t("sessions.filter.allBots")}</option>
          {bots.map((b) => (
            <option key={b.id} value={b.id}>
              {b.name}
            </option>
          ))}
        </select>
        <Button variant="ghost" size="compact" onClick={() => void load()} loading={loading}>
          {t("sessions.refresh")}
        </Button>
        <span className="sessions-count">
          {t("sessions.count", { shown: filtered.length, total: (sessions ?? []).length })}
        </span>
      </div>

      {selected.size > 0 && (
        <div className="sessions-bulkbar" role="toolbar" aria-label={t("sessions.bulk.label")}>
          <span className="sessions-bulk-note">{t("sessions.bulk.selected", { n: selected.size })}</span>
          <Button size="compact" onClick={() => void bulkArchive()} disabled={busy}>
            {t("sessions.action.archive")}
          </Button>
          <Button size="compact" onClick={() => void bulkRestore()} disabled={busy}>
            {t("sessions.action.restore")}
          </Button>
          <Button
            variant="destructive"
            size="compact"
            onClick={bulkClearContext}
            disabled={busy}
          >
            {t("sessions.action.clearContext")}
          </Button>
          <Button variant="ghost" size="compact" onClick={() => setSelected(new Set())} disabled={busy}>
            {t("sessions.bulk.deselect")}
          </Button>
        </div>
      )}

      <div className="sessions-tablewrap">
        {loading && (sessions ?? []).length === 0 ? (
          <div className="sessions-loading" aria-label={t("sessions.loading")}>
            {[0, 1, 2, 3].map((i) => (
              <div key={i} className="skeleton-row" />
            ))}
          </div>
        ) : sessions === null ? (
          // load failure (overview 404, network...) — the banner above explains why
          <EmptyState message={t("sessions.empty.loadFailed")} action={{ label: t("sessions.empty.retry"), onClick: () => void load() }} />
        ) : sessions.length === 0 && !loadError ? (
          <EmptyState message={t("sessions.empty.none")} action={{ label: t("sessions.refresh"), onClick: () => void load() }} />
        ) : filtered.length === 0 ? (
          <EmptyState message={t("sessions.empty.noMatch")} action={{ label: t("sessions.empty.clearFilters"), onClick: () => { setQuery(""); setBotFilter(""); setArchFilter("todas"); } }} />
        ) : (
          <table className="table sessions-table">
            <thead>
              <tr>
                <th className="cell-check">
                  <input
                    ref={selectAllRef}
                    type="checkbox"
                    checked={allSelected}
                    onChange={toggleAll}
                    aria-label={t("sessions.table.selectAll")}
                  />
                </th>
                <th>{t("sessions.table.conversation")}</th>
                <th className="col-user">{t("sessions.table.user")}</th>
                <th className="col-time">{t("sessions.table.time")}</th>
                <th className="num col-tokens">{t("sessions.table.tokens")}</th>
                <th className="num col-cost">{t("sessions.table.cost")}</th>
              </tr>
            </thead>
            {groups.map((g) => (
              <tbody key={g.key}>
                <tr className="day-row">
                  <th colSpan={6} scope="colgroup">
                    {g.label}
                    <span className="day-count">{g.items.length}</span>
                  </th>
                </tr>
                {g.items.map((s) => (
                  <tr
                    key={s.session_id}
                    className={`${s.running ? "is-running" : ""} ${selected.has(s.session_id) ? "is-selected" : ""}`}
                    tabIndex={0}
                    role="button"
                    aria-label={t("sessions.row.open", { title: s.title || s.session_id })}
                    onClick={() => setDialogFor(s)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" || e.key === " ") {
                        e.preventDefault();
                        setDialogFor(s);
                      }
                    }}
                  >
                    <td className="cell-check" onClick={(e) => e.stopPropagation()}>
                      <input
                        type="checkbox"
                        checked={selected.has(s.session_id)}
                        onChange={() => toggleOne(s.session_id)}
                        aria-label={t("sessions.row.select", { title: s.title || s.session_id })}
                      />
                    </td>
                    <td className="cell-title">
                      <span className={`cell-bot${s.bot_name ? "" : " is-none"}`}>{s.bot_name ?? t("sessions.row.noBot")}</span>
                      <strong>{s.title || t("sessions.row.untitled")}</strong>
                      {s.archived && <span className="archived-tag">{t("sessions.status.archived")}</span>}
                      {s.last_message_preview && (
                        <span className="cell-preview">{s.last_message_preview}</span>
                      )}
                    </td>
                    <td className="cell-user">{s.email || "—"}</td>
                    <td className="cell-activity" title={fmtAbsolute(s.last_activity)}>
                      {s.running && <span className="running-dot" aria-label={t("sessions.status.running")} />}
                      {fmtTime(s.last_activity)}
                    </td>
                    <td className="num">{s.tokens ? fmtTokens(s.tokens) : <span className="zero">—</span>}</td>
                    <td className="num">{s.cost_usd ? fmtUsd(s.cost_usd) : <span className="zero">—</span>}</td>
                  </tr>
                ))}
              </tbody>
            ))}
          </table>
        )}
      </div>

      {dialogFor && (
        <SessionDialog
          session={dialogFor}
          busy={busy}
          onClose={() => setDialogFor(null)}
          onToggleArchive={() => void toggleArchiveSingle(dialogFor)}
          onClearContext={() => setConfirmClear([dialogFor])}
          onOpenInChat={() => openInChat(dialogFor.session_id)}
        />
      )}

      <ConfirmDialog
        open={confirmClear !== null}
        title={t("sessions.action.clearContext")}
        destructive
        confirmLabel={t("sessions.action.clearContext")}
        message={
          (confirmClear?.length ?? 0) === 1
            ? t("sessions.confirm.clearOne")
            : t("sessions.confirm.clearMany", { n: confirmClear?.length ?? 0 })
        }
        onConfirm={() => {
          if (confirmClear) void runClearContext(confirmClear);
        }}
        onClose={() => setConfirmClear(null)}
      />
    </div>
  );
}

/* ---- details dialog (wide — metadata, never transcript) ---------------- */

function SessionDialog({
  session,
  busy,
  onClose,
  onToggleArchive,
  onClearContext,
  onOpenInChat,
}: {
  session: SessionOverview;
  busy: boolean;
  onClose: () => void;
  onToggleArchive: () => void;
  onClearContext: () => void;
  onOpenInChat: () => void;
}) {
  const { t } = useT();
  return (
    <Dialog
      open
      wide
      title={session.bot_name ? t("sessions.dialog.titleWithBot", { bot: session.bot_name }) : t("sessions.dialog.title")}
      onClose={onClose}
    >
      <div className="session-dialog-body">
        <section className="session-dialog-section">
          <h3>{t("sessions.table.conversation")}</h3>
          <p className="session-dialog-help">{t("sessions.dialog.convHelp")}</p>
          <div className="session-dialog-grid">
            <div>
              <span className="stat-label">{t("sessions.dialog.bot")}</span>
              <span className="stat-value">{session.bot_name ?? "—"}</span>
            </div>
            <div>
              <span className="stat-label">{t("sessions.table.user")}</span>
              <span className="stat-value">{session.email || "—"}</span>
            </div>
            <div>
              <span className="stat-label">{t("sessions.dialog.titleField")}</span>
              <span className="stat-value">{session.title || t("sessions.row.untitled")}</span>
            </div>
            <div>
              <span className="stat-label">{t("sessions.dialog.createdAt")}</span>
              <span className="stat-value">{fmtAbsolute(session.created_at)}</span>
            </div>
            <div>
              <span className="stat-label">{t("sessions.dialog.lastActivity")}</span>
              <span className="stat-value">
                {fmtRelative(session.last_activity)} ({fmtAbsolute(session.last_activity)})
              </span>
            </div>
          </div>
        </section>

        <section className="session-dialog-section">
          <h3>{t("sessions.dialog.usage")}</h3>
          <p className="session-dialog-help">{t("sessions.dialog.usageHelp")}</p>
          <div className="session-dialog-grid">
            <div>
              <span className="stat-label">{t("sessions.table.tokens")}</span>
              <span className="stat-value">{fmtTokens(session.tokens)}</span>
            </div>
            <div>
              <span className="stat-label">{t("sessions.table.cost")}</span>
              <span className="stat-value">{fmtUsd(session.cost_usd)}</span>
            </div>
            <div>
              <span className="stat-label">{t("sessions.dialog.calls")}</span>
              <span className="stat-value">{session.calls}</span>
            </div>
          </div>
        </section>

        <section className="session-dialog-section">
          <h3>{t("sessions.dialog.state")}</h3>
          <div className="session-dialog-badges">
            {session.archived ? <Badge tone="warning">{t("sessions.status.archived")}</Badge> : <Badge tone="success">{t("sessions.status.active")}</Badge>}
            {session.running && <Badge tone="accent">{t("sessions.status.running")}</Badge>}
            {!session.archived && !session.running && <Badge>{t("sessions.status.idle")}</Badge>}
          </div>
        </section>

        <div className="session-dialog-actions">
          {session.archived ? (
            <Button onClick={onToggleArchive} disabled={busy}>
              {t("sessions.action.restore")}
            </Button>
          ) : (
            <Button onClick={onToggleArchive} disabled={busy}>
              {t("sessions.action.archive")}
            </Button>
          )}
          <Button variant="destructive" onClick={onClearContext} disabled={busy}>
            {t("sessions.action.clearContext")}
          </Button>
          <Button variant="primary" onClick={onOpenInChat}>
            {t("sessions.dialog.openInChat")}
          </Button>
        </div>

        <footer className="session-dialog-footer">
          <Button variant="secondary" onClick={onClose}>
            {t("sessions.dialog.close")}
          </Button>
        </footer>
      </div>
    </Dialog>
  );
}

/* ---- helpers locais ----------------------------------------------------- */

/** Relative dates: "5 min ago", "yesterday", absolute > 7 days. */
function fmtRelative(iso: string): string {
  const then = new Date(iso).getTime();
  if (!Number.isFinite(then)) return "—";
  const diffMin = Math.round((Date.now() - then) / 60_000);
  if (diffMin < 1) return tNow("sessions.rel.now");
  if (diffMin < 60) return tNow("sessions.rel.minutes", { n: diffMin });
  const hours = Math.round(diffMin / 60);
  if (hours < 24) return tNow("sessions.rel.hours", { n: hours });
  const days = Math.round(hours / 24);
  if (days === 1) return tNow("sessions.rel.yesterday");
  if (days <= 7) return tNow("sessions.rel.days", { n: days });
  return fmtAbsolute(iso);
}

function fmtAbsolute(iso: string): string {
  const d = new Date(iso);
  return Number.isFinite(d.getTime())
    ? fmtDate(d, { day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit" })
    : "—";
}

function dayKey(iso: string): string {
  const d = new Date(iso);
  return Number.isFinite(d.getTime()) ? `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}` : "sem-data";
}

/** "Hoje", "Ontem" ou data por extenso. */
function dayLabel(iso: string): string {
  const d = new Date(iso);
  if (!Number.isFinite(d.getTime())) return tNow("sessions.day.noDate");
  const now = new Date();
  const start = (x: Date) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const diff = Math.round((start(now) - start(d)) / 86_400_000);
  if (diff === 0) return tNow("sessions.day.today");
  if (diff === 1) return tNow("sessions.day.yesterday");
  return fmtDate(
    d,
    d.getFullYear() === now.getFullYear()
      ? { weekday: "long", day: "numeric", month: "long" }
      : { day: "numeric", month: "long", year: "numeric" },
  );
}

function fmtTime(iso: string): string {
  const d = new Date(iso);
  return Number.isFinite(d.getTime()) ? fmtClock(d, { hour: "2-digit", minute: "2-digit" }) : "—";
}

/** Tokens compactos: 1234 → "1,2k". */
function fmtTokens(n: number): string {
  const v = Number(n) || 0;
  if (v >= 1000) return `${(v / 1000).toFixed(1).replace(".", ",")}k`;
  return String(v);
}

/** USD no estilo do app ($ prefixo); centavos extra quando < $0,01. */
function fmtUsd(v: number): string {
  const n = Number(v) || 0;
  return `$${n >= 0.01 ? n.toFixed(2) : n.toFixed(4)}`;
}
