// Sessões de autenticação — padrão do admin: busca na toolbar, linha
// clicável abre o diálogo de detalhe, revogação fica como ícone na linha
// com ConfirmDialog.

import { useEffect, useMemo, useState } from "react";
import { api } from "../../api";
import type { AuthSessionRow, UserRow } from "../../types";
import { ConfirmDialog, Dialog, EmptyState, Skeleton } from "../ui";
import { dateBr } from "./UsersSection";

export default function SessionsSection({ users }: { users: UserRow[] }) {
  const [sessions, setSessions] = useState<AuthSessionRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [search, setSearch] = useState("");
  const [detail, setDetail] = useState<AuthSessionRow | null>(null);
  const [revokeTarget, setRevokeTarget] = useState<AuthSessionRow | null>(null);

  const refresh = useMemo(
    () => async () => {
      setError("");
      try {
        setSessions(await api<AuthSessionRow[]>("GET", "/admin/sessions"));
      } catch (e) {
        setError(String(e));
      } finally {
        setLoading(false);
      }
    },
    [],
  );
  useEffect(() => {
    void refresh();
  }, [refresh]);

  const emails = useMemo(() => new Map(users.map((u) => [u.id, u.email])), [users]);
  const term = search.trim().toLowerCase();
  const filtered = useMemo(
    () =>
      sessions.filter(
        (s) =>
          !term ||
          s.id.toLowerCase().includes(term) ||
          (emails.get(s.user_id) ?? "").toLowerCase().includes(term) ||
          s.user_id.toLowerCase().includes(term),
      ),
    [sessions, term, emails],
  );

  return (
    <section className="wide">
      <h2>Sessões</h2>

      <div className="admin-toolbar">
        <input
          className="admin-search"
          placeholder="buscar por usuário ou id da sessão…"
          value={search}
          aria-label="Buscar sessões"
          onChange={(e) => setSearch(e.target.value)}
        />
      </div>

      {error && <div className="banner">{error}</div>}

      {loading ? (
        <div className="admin-loading">
          <Skeleton style={{ height: 34 }} />
          <Skeleton style={{ height: 34 }} />
          <Skeleton style={{ height: 34 }} />
        </div>
      ) : filtered.length === 0 ? (
        <EmptyState message={sessions.length === 0 ? "nenhuma sessão registrada" : "nenhuma sessão para a busca"} />
      ) : (
        <table>
          <thead>
            <tr>
              <th>Usuário</th>
              <th>Sessão</th>
              <th>Status</th>
              <th>Criada</th>
              <th>Expira</th>
              <th aria-label="Ações" />
            </tr>
          </thead>
          <tbody>
            {filtered.map((s) => (
              <tr
                key={s.id}
                className="admin-row"
                tabIndex={0}
                aria-label={`Detalhes da sessão ${s.id.slice(0, 8)}`}
                onClick={() => setDetail(s)}
                onKeyDown={(e) => e.key === "Enter" && setDetail(s)}
              >
                <td>{emails.get(s.user_id) ?? `${s.user_id.slice(0, 8)}…`}</td>
                <td className="muted">{s.id.slice(0, 8)}…</td>
                <td>{s.revoked_at ? "revogada" : "ativa"}</td>
                <td className="muted">{dateBr(s.created_at)}</td>
                <td className="muted">{dateBr(s.expires_at)}</td>
                <td className="admin-actions-cell">
                  {!s.revoked_at && (
                    <button
                      className="icon-btn danger"
                      title="Revogar sessão"
                      aria-label={`Revogar sessão ${s.id.slice(0, 8)}`}
                      onClick={(e) => {
                        e.stopPropagation();
                        setRevokeTarget(s);
                      }}
                    >
                      ✕
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <Dialog
        open={detail !== null}
        title="Sessão"
        onClose={() => setDetail(null)}
      >
        {detail && (
          <div className="admin-form-grid">
            <label className="settings-field">
              <span>Usuário</span>
              <input readOnly value={emails.get(detail.user_id) ?? detail.user_id} />
            </label>
            <label className="settings-field">
              <span>Status</span>
              <input readOnly value={detail.revoked_at ? "revogada" : "ativa"} />
            </label>
            <label className="settings-field">
              <span>Criada em</span>
              <input readOnly value={new Date(detail.created_at).toLocaleString("pt-BR")} />
            </label>
            <label className="settings-field">
              <span>Expira em</span>
              <input readOnly value={new Date(detail.expires_at).toLocaleString("pt-BR")} />
            </label>
            <label className="settings-field">
              <span>User agent</span>
              <input readOnly value={detail.user_agent || "—"} />
            </label>
            <label className="settings-field">
              <span>Id da sessão</span>
              <input readOnly value={detail.id} />
            </label>
          </div>
        )}
      </Dialog>

      <ConfirmDialog
        open={revokeTarget !== null}
        destructive
        title="Revogar sessão"
        message={
          revokeTarget
            ? `Revogar a sessão de ${emails.get(revokeTarget.user_id) ?? revokeTarget.user_id}? O cliente precisa autenticar de novo.`
            : ""
        }
        confirmLabel="Revogar"
        onConfirm={() => {
          if (revokeTarget) void api("DELETE", `/admin/sessions/${revokeTarget.id}`).then(() => refresh());
        }}
        onClose={() => setRevokeTarget(null)}
      />
    </section>
  );
}
