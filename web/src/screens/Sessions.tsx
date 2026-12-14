// Tela de Sessões (#/sessions) — overview de todas as conversas com ações.
//
// Consome GET /api/sessions/overview (contrato pinado em apiSessions.ts) e as
// rotas de sessão já existentes no worker (archive / archive-bulk /
// clear-context). O endpoint de overview pode ainda não existir (404) — a
// tela trata como estado local, nunca quebra.
//
// Padrões de UX: linha inteira clicável abre diálogo (zero edição inline),
// diálogo wide com seções h3 uppercase + ajuda muted + rodapé "Fechar",
// ações em massa via checkbox, busca/filtros client-side.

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
import "../styles/sessions.css";

type ArchiveFilter = "ativas" | "arquivadas" | "todas";
type Notice = { tone: "success" | "error"; text: string };

export default function Sessions({ onOpenInChat }: { onOpenInChat: (sessionId: string) => void }) {
  const [sessions, setSessions] = useState<SessionOverview[] | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [notice, setNotice] = useState<Notice | null>(null);
  const [query, setQuery] = useState("");
  const [archFilter, setArchFilter] = useState<ArchiveFilter>("ativas");
  const [botFilter, setBotFilter] = useState("");
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [dialogFor, setDialogFor] = useState<SessionOverview | null>(null);
  // alvos do clear-context (1 via diálogo, N via massa) — sempre passa pelo ConfirmDialog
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

  /** Recarrega e mantém o diálogo sincronizado com o dado atualizado. */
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

  // ---- seleção -----------------------------------------------------------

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

  // ---- ações em massa ----------------------------------------------------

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
      setNotice({ tone: "success", text: `${n} sessão(ões) arquivada(s).` });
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
          ? { tone: "success", text: `${ok} sessão(ões) restaurada(s).` }
          : { tone: "error", text: `${ok} restaurada(s), ${fail} falharam — veja o banner e tente de novo.` },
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
        targets.map((t) => clearSessionContext(t.session_id)),
      );
      const ok = results.filter((r) => r.status === "fulfilled").length;
      const fail = results.length - ok;
      setSelected(new Set());
      setDialogFor(null);
      setNotice(
        fail === 0
          ? {
              tone: "success",
              text: `Contexto limpo em ${ok} sessão(ões) — novo thread criado com a memória anterior.`,
            }
          : { tone: "error", text: `${ok} limpo(s), ${fail} falharam (turno em andamento bloqueia).` },
      );
      await refresh();
    } finally {
      setBusy(false);
    }
  };

  // ---- ações do diálogo --------------------------------------------------

  const toggleArchiveSingle = async (s: SessionOverview) => {
    setBusy(true);
    setNotice(null);
    try {
      await archiveSession(s.session_id, !s.archived);
      setNotice({
        tone: "success",
        text: s.archived ? "Sessão restaurada." : "Sessão arquivada.",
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
            aria-label="dispensar erro"
            title="dispensar"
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
            aria-label="dispensar aviso"
            title="dispensar"
          >
            ✕
          </button>
        </div>
      )}

      <div className="sessions-toolbar">
        <Input
          className="sessions-search"
          placeholder="Buscar conversas…"
          aria-label="Buscar sessões"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        <select
          aria-label="Filtrar por estado"
          value={archFilter}
          onChange={(e) => setArchFilter(e.target.value as ArchiveFilter)}
        >
          <option value="ativas">Ativas</option>
          <option value="arquivadas">Arquivadas</option>
          <option value="todas">Todas</option>
        </select>
        <select
          aria-label="Filtrar por bot"
          value={botFilter}
          onChange={(e) => setBotFilter(e.target.value)}
        >
          <option value="">Todos os bots</option>
          {bots.map((b) => (
            <option key={b.id} value={b.id}>
              {b.name}
            </option>
          ))}
        </select>
        <Button variant="ghost" size="compact" onClick={() => void load()} loading={loading}>
          Atualizar
        </Button>
        <span className="sessions-count">
          {filtered.length} de {(sessions ?? []).length} conversas
        </span>
      </div>

      {selected.size > 0 && (
        <div className="sessions-bulkbar" role="toolbar" aria-label="Ações em massa">
          <span className="sessions-bulk-note">{selected.size} {selected.size === 1 ? "selecionada" : "selecionadas"}</span>
          <Button size="compact" onClick={() => void bulkArchive()} disabled={busy}>
            Arquivar
          </Button>
          <Button size="compact" onClick={() => void bulkRestore()} disabled={busy}>
            Restaurar
          </Button>
          <Button
            variant="destructive"
            size="compact"
            onClick={bulkClearContext}
            disabled={busy}
          >
            Limpar contexto
          </Button>
          <Button variant="ghost" size="compact" onClick={() => setSelected(new Set())} disabled={busy}>
            Desmarcar
          </Button>
        </div>
      )}

      <div className="sessions-tablewrap">
        {loading && (sessions ?? []).length === 0 ? (
          <div className="sessions-loading" aria-label="Carregando sessões">
            {[0, 1, 2, 3].map((i) => (
              <div key={i} className="skeleton-row" />
            ))}
          </div>
        ) : sessions === null ? (
          // falha de carga (404 do overview, rede…) — o banner acima explica o porquê
          <EmptyState message="Não foi possível carregar as conversas." action={{ label: "Tentar de novo", onClick: () => void load() }} />
        ) : sessions.length === 0 && !loadError ? (
          <EmptyState message="Nenhuma conversa ainda. Converse com um bot no Chat para criar a primeira." action={{ label: "Atualizar", onClick: () => void load() }} />
        ) : filtered.length === 0 ? (
          <EmptyState message="Nenhuma conversa corresponde aos filtros." action={{ label: "Limpar filtros", onClick: () => { setQuery(""); setBotFilter(""); setArchFilter("todas"); } }} />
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
                    aria-label="Selecionar todas as sessões visíveis"
                  />
                </th>
                <th>Conversa</th>
                <th className="col-user">Usuário</th>
                <th className="col-time">Hora</th>
                <th className="num col-tokens">Tokens</th>
                <th className="num col-cost">Custo</th>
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
                    aria-label={`Abrir detalhes da sessão: ${s.title || s.session_id}`}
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
                        aria-label={`Selecionar sessão ${s.title || s.session_id}`}
                      />
                    </td>
                    <td className="cell-title">
                      <span className={`cell-bot${s.bot_name ? "" : " is-none"}`}>{s.bot_name ?? "Sem bot"}</span>
                      <strong>{s.title || "(sem título)"}</strong>
                      {s.archived && <span className="archived-tag">arquivada</span>}
                      {s.last_message_preview && (
                        <span className="cell-preview">{s.last_message_preview}</span>
                      )}
                    </td>
                    <td className="cell-user">{s.email || "—"}</td>
                    <td className="cell-activity" title={fmtAbsolute(s.last_activity)}>
                      {s.running && <span className="running-dot" aria-label="em execução" />}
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
        title="Limpar contexto"
        destructive
        confirmLabel="Limpar contexto"
        message={
          (confirmClear?.length ?? 0) === 1
            ? "A conversa atual será arquivada e um novo thread será criado com a memória da sessão resumida. A conversa anterior continua pesquisável. Continuar?"
            : `${confirmClear?.length ?? 0} sessões terão o contexto limpo: cada conversa atual será arquivada e um novo thread será criado. Continuar?`
        }
        onConfirm={() => {
          if (confirmClear) void runClearContext(confirmClear);
        }}
        onClose={() => setConfirmClear(null)}
      />
    </div>
  );
}

/* ---- diálogo de detalhes (wide — metadados, nunca transcript) ---------- */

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
  return (
    <Dialog
      open
      wide
      title={session.bot_name ? `${session.bot_name} — sessão` : "Sessão"}
      onClose={onClose}
    >
      <div className="session-dialog-body">
        <section className="session-dialog-section">
          <h3>Conversa</h3>
          <p className="session-dialog-help">Dados da conversa. O texto completo fica no Chat.</p>
          <div className="session-dialog-grid">
            <div>
              <span className="stat-label">Bot</span>
              <span className="stat-value">{session.bot_name ?? "—"}</span>
            </div>
            <div>
              <span className="stat-label">Usuário</span>
              <span className="stat-value">{session.email || "—"}</span>
            </div>
            <div>
              <span className="stat-label">Título</span>
              <span className="stat-value">{session.title || "(sem título)"}</span>
            </div>
            <div>
              <span className="stat-label">Criada em</span>
              <span className="stat-value">{fmtAbsolute(session.created_at)}</span>
            </div>
            <div>
              <span className="stat-label">Última atividade</span>
              <span className="stat-value">
                {fmtRelative(session.last_activity)} ({fmtAbsolute(session.last_activity)})
              </span>
            </div>
          </div>
        </section>

        <section className="session-dialog-section">
          <h3>Uso</h3>
          <p className="session-dialog-help">Consumo acumulado desta conversa.</p>
          <div className="session-dialog-grid">
            <div>
              <span className="stat-label">Tokens</span>
              <span className="stat-value">{fmtTokens(session.tokens)}</span>
            </div>
            <div>
              <span className="stat-label">Custo</span>
              <span className="stat-value">{fmtUsd(session.cost_usd)}</span>
            </div>
            <div>
              <span className="stat-label">Chamadas</span>
              <span className="stat-value">{session.calls}</span>
            </div>
          </div>
        </section>

        <section className="session-dialog-section">
          <h3>Situação</h3>
          <div className="session-dialog-badges">
            {session.archived ? <Badge tone="warning">arquivada</Badge> : <Badge tone="success">ativa</Badge>}
            {session.running && <Badge tone="accent">em execução</Badge>}
            {!session.archived && !session.running && <Badge>ociosa</Badge>}
          </div>
        </section>

        <div className="session-dialog-actions">
          {session.archived ? (
            <Button onClick={onToggleArchive} disabled={busy}>
              Restaurar
            </Button>
          ) : (
            <Button onClick={onToggleArchive} disabled={busy}>
              Arquivar
            </Button>
          )}
          <Button variant="destructive" onClick={onClearContext} disabled={busy}>
            Limpar contexto
          </Button>
          <Button variant="primary" onClick={onOpenInChat}>
            Abrir no chat
          </Button>
        </div>

        <footer className="session-dialog-footer">
          <Button variant="secondary" onClick={onClose}>
            Fechar
          </Button>
        </footer>
      </div>
    </Dialog>
  );
}

/* ---- helpers locais ----------------------------------------------------- */

/** Datas relativas em pt-BR: "há 5 min", "ontem", absoluto > 7 dias. */
function fmtRelative(iso: string): string {
  const then = new Date(iso).getTime();
  if (!Number.isFinite(then)) return "—";
  const diffMin = Math.round((Date.now() - then) / 60_000);
  if (diffMin < 1) return "agora";
  if (diffMin < 60) return `há ${diffMin} min`;
  const hours = Math.round(diffMin / 60);
  if (hours < 24) return `há ${hours} h`;
  const days = Math.round(hours / 24);
  if (days === 1) return "ontem";
  if (days <= 7) return `há ${days} dias`;
  return fmtAbsolute(iso);
}

const ABSOLUTE_FMT = new Intl.DateTimeFormat("pt-BR", {
  day: "2-digit",
  month: "2-digit",
  year: "numeric",
  hour: "2-digit",
  minute: "2-digit",
});

function fmtAbsolute(iso: string): string {
  const d = new Date(iso);
  return Number.isFinite(d.getTime()) ? ABSOLUTE_FMT.format(d) : "—";
}

function dayKey(iso: string): string {
  const d = new Date(iso);
  return Number.isFinite(d.getTime()) ? `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}` : "sem-data";
}

const DAY_FMT = new Intl.DateTimeFormat("pt-BR", { weekday: "long", day: "numeric", month: "long" });
const DAY_YEAR_FMT = new Intl.DateTimeFormat("pt-BR", { day: "numeric", month: "long", year: "numeric" });
const TIME_FMT = new Intl.DateTimeFormat("pt-BR", { hour: "2-digit", minute: "2-digit" });

/** "Hoje", "Ontem" ou data por extenso. */
function dayLabel(iso: string): string {
  const d = new Date(iso);
  if (!Number.isFinite(d.getTime())) return "Sem data";
  const now = new Date();
  const start = (x: Date) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const diff = Math.round((start(now) - start(d)) / 86_400_000);
  if (diff === 0) return "Hoje";
  if (diff === 1) return "Ontem";
  return (d.getFullYear() === now.getFullYear() ? DAY_FMT : DAY_YEAR_FMT).format(d);
}

function fmtTime(iso: string): string {
  const d = new Date(iso);
  return Number.isFinite(d.getTime()) ? TIME_FMT.format(d) : "—";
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
