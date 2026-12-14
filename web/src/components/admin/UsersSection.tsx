// Usuários + Convites — um padrão: toolbar (busca + "Novo convite"),
// tabela clicável (linha abre o UserDialog), ações rápidas na linha como
// ícone + ConfirmDialog. Skills e quota NUNCA se configuram por usuário:
// tudo vive no grupo (UserDialog/GroupDialog).

import { useEffect, useMemo, useState } from "react";
import { api } from "../../api";
import type { GroupRow, InviteRow, UserRow } from "../../types";
import { Button } from "../Button";
import { ConfirmDialog, Dialog, EmptyState, Skeleton, toast } from "../ui";
import UserDialog from "./UserDialog";

type QuickAction = { kind: "revoke" | "quota"; user: UserRow };

/** dd/mm/aaaa curto — colunas de data das listas do admin. */
export function dateBr(iso: string | null): string {
  if (!iso) return "—";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "—" : d.toLocaleDateString("pt-BR");
}

export default function UsersSection({
  users,
  loading,
  error,
  onRefreshUsers,
}: {
  users: UserRow[];
  loading: boolean;
  error: string;
  onRefreshUsers: () => void;
}) {
  const [groups, setGroups] = useState<GroupRow[]>([]);
  const [invites, setInvites] = useState<InviteRow[]>([]);
  const [invitesLoading, setInvitesLoading] = useState(true);
  const [invitesError, setInvitesError] = useState("");
  const [search, setSearch] = useState("");
  const [dialogUser, setDialogUser] = useState<UserRow | null>(null);
  const [quick, setQuick] = useState<QuickAction | null>(null);
  const [actionError, setActionError] = useState("");
  const [inviteOpen, setInviteOpen] = useState(false);
  const [inviteEmail, setInviteEmail] = useState("");
  const [inviteLink, setInviteLink] = useState("");
  const [inviteDetail, setInviteDetail] = useState<InviteRow | null>(null);

  const refreshInvites = useMemo(
    () => async () => {
      setInvitesError("");
      try {
        setInvites(await api<InviteRow[]>("GET", "/admin/invites"));
      } catch (e) {
        setInvitesError(String(e));
      } finally {
        setInvitesLoading(false);
      }
    },
    [],
  );
  useEffect(() => {
    void refreshInvites();
  }, [refreshInvites]);

  // Grupos para o select do UserDialog (o diálogo em si busca o resto).
  useEffect(() => {
    let cancelled = false;
    api<GroupRow[]>("GET", "/admin/groups").then(
      (gs) => {
        if (!cancelled) setGroups(gs);
      },
      () => {
        /* select fica vazio; erro aparece no uso das outras seções */
      },
    );
    return () => {
      cancelled = true;
    };
  }, []);

  const term = search.trim().toLowerCase();
  const filtered = useMemo(
    () =>
      users.filter(
        (u) =>
          !term ||
          u.email.toLowerCase().includes(term) ||
          (u.group_name ?? "").toLowerCase().includes(term) ||
          u.role.toLowerCase().includes(term),
      ),
    [users, term],
  );

  async function runQuick() {
    if (!quick) return;
    setActionError("");
    try {
      if (quick.kind === "revoke") {
        const out = await api<{ revoked: number }>(
          "POST",
          `/admin/users/${quick.user.id}/revoke-sessions`,
        );
        toast(`${out.revoked} sessão(ões) revogada(s)`);
      } else {
        await api("POST", `/admin/users/${quick.user.id}/quota-reset`);
        toast("Quota do mês resetada");
      }
    } catch (e) {
      setActionError(String(e));
    }
  }

  async function createInvite() {
    setActionError("");
    try {
      const inv = await api<{ link: string }>("POST", "/admin/invites", { email: inviteEmail.trim() });
      setInviteLink(inv.link);
      setInviteEmail("");
      void refreshInvites();
    } catch (e) {
      setActionError(String(e));
    }
  }

  return (
    <section className="wide">
      <h2>Usuários</h2>

      <div className="admin-toolbar">
        <input
          className="admin-search"
          placeholder="buscar por email, grupo ou papel…"
          value={search}
          aria-label="Buscar usuários"
          onChange={(e) => setSearch(e.target.value)}
        />
        <Button variant="primary" onClick={() => { setInviteLink(""); setInviteOpen(true); }}>
          Novo convite
        </Button>
      </div>

      {error && <div className="banner">{error}</div>}
      {actionError && <div className="banner">{actionError}</div>}

      {loading ? (
        <div className="admin-loading">
          <Skeleton style={{ height: 34 }} />
          <Skeleton style={{ height: 34 }} />
          <Skeleton style={{ height: 34 }} />
        </div>
      ) : filtered.length === 0 ? (
        <EmptyState
          message={users.length === 0 ? "nenhum usuário — comece convidando pela opção acima" : "nenhum usuário para a busca"}
          action={users.length === 0 ? { label: "Novo convite", onClick: () => setInviteOpen(true) } : undefined}
        />
      ) : (
        <table>
          <thead>
            <tr>
              <th>Email</th>
              <th>Grupo</th>
              <th>Papel</th>
              <th>Criado em</th>
              <th aria-label="Ações" />
            </tr>
          </thead>
          <tbody>
            {filtered.map((u) => (
              <tr
                key={u.id}
                className="admin-row"
                tabIndex={0}
                aria-label={`Abrir detalhes de ${u.email}`}
                onClick={() => setDialogUser(u)}
                onKeyDown={(e) => e.key === "Enter" && setDialogUser(u)}
              >
                <td>{u.email}</td>
                <td>{u.group_name ?? <span className="muted">sem grupo</span>}</td>
                <td>{u.role}</td>
                <td className="muted">{dateBr(u.created_at)}</td>
                <td className="admin-actions-cell">
                  <button
                    className="icon-btn"
                    title="Revogar sessões ativas"
                    aria-label={`Revogar sessões de ${u.email}`}
                    onClick={(e) => {
                      e.stopPropagation();
                      setQuick({ kind: "revoke", user: u });
                    }}
                  >
                    ⏻
                  </button>
                  <button
                    className="icon-btn"
                    title="Resetar quota do mês"
                    aria-label={`Resetar quota de ${u.email}`}
                    onClick={(e) => {
                      e.stopPropagation();
                      setQuick({ kind: "quota", user: u });
                    }}
                  >
                    ↺
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <h2 style={{ marginTop: "var(--space-4)" }}>Convites</h2>
      {invitesError && <div className="banner">{invitesError}</div>}
      {invitesLoading ? (
        <div className="admin-loading">
          <Skeleton style={{ height: 34 }} />
        </div>
      ) : invites.length === 0 ? (
        <EmptyState message="nenhum convite" action={{ label: "Novo convite", onClick: () => setInviteOpen(true) }} />
      ) : (
        <table>
          <thead>
            <tr>
              <th>Email</th>
              <th>Status</th>
              <th>Criado em</th>
              <th>Expira</th>
            </tr>
          </thead>
          <tbody>
            {invites.map((inv) => (
              <tr
                key={inv.token}
                className="admin-row"
                tabIndex={0}
                aria-label={`Detalhes do convite de ${inv.email}`}
                onClick={() => setInviteDetail(inv)}
                onKeyDown={(e) => e.key === "Enter" && setInviteDetail(inv)}
              >
                <td>{inv.email}</td>
                <td>{inv.used_at ? "usado" : "pendente"}</td>
                <td className="muted">{dateBr(inv.created_at)}</td>
                <td className="muted">{dateBr(inv.expires_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {dialogUser && (
        <UserDialog
          user={dialogUser}
          groups={groups}
          onClose={() => setDialogUser(null)}
          onChanged={onRefreshUsers}
        />
      )}

      {/* Convite: criação em diálogo (nunca inline), link mostrado uma vez. */}
      <Dialog
        open={inviteOpen}
        title="Novo convite"
        onClose={() => setInviteOpen(false)}
        actions={
          <>
            <Button variant="ghost" onClick={() => setInviteOpen(false)}>
              Fechar
            </Button>
            <Button
              variant="primary"
              disabled={!inviteEmail.trim()}
              onClick={() => void createInvite()}
            >
              Criar convite
            </Button>
          </>
        }
      >
        <p className="settings-help">
          O convite define só o email; grupo e papel o usuário completa ao
          aceitar (grupo pode ser mudado depois no diálogo do usuário).
        </p>
        <label className="settings-field">
          <span>Email do convidado</span>
          <input
            value={inviteEmail}
            placeholder="nome@empresa.com"
            onChange={(e) => setInviteEmail(e.target.value)}
          />
        </label>
        {inviteLink && (
          <div style={{ marginTop: "var(--space-3)" }}>
            <p className="settings-help">Link de aceite (mostrado uma vez):</p>
            <code style={{ wordBreak: "break-all" }}>{inviteLink}</code>{" "}
            <button
              className="link"
              onClick={() => {
                void navigator.clipboard?.writeText(inviteLink);
                toast("Link copiado");
              }}
            >
              copiar
            </button>
          </div>
        )}
      </Dialog>

      {/* Detalhe do convite (linha clicável): token + status + expiração. */}
      <Dialog
        open={inviteDetail !== null}
        title={`Convite — ${inviteDetail?.email ?? ""}`}
        onClose={() => setInviteDetail(null)}
      >
        {inviteDetail && (
          <>
            <div className="admin-form-grid">
              <label className="settings-field">
                <span>Status</span>
                <input readOnly value={inviteDetail.used_at ? "usado" : "pendente"} />
              </label>
              <label className="settings-field">
                <span>Criado em</span>
                <input readOnly value={dateBr(inviteDetail.created_at)} />
              </label>
              <label className="settings-field">
                <span>Expira em</span>
                <input readOnly value={dateBr(inviteDetail.expires_at)} />
              </label>
            </div>
            <p className="settings-help" style={{ marginTop: "var(--space-3)" }}>
              Token: <code>{inviteDetail.token}</code>
            </p>
          </>
        )}
      </Dialog>

      <ConfirmDialog
        open={quick !== null}
        destructive
        title={quick?.kind === "revoke" ? "Revogar sessões" : "Resetar quota"}
        message={
          quick === null
            ? ""
            : quick.kind === "revoke"
              ? `Revogar todas as sessões ativas de ${quick.user.email}?`
              : `Aplicar o reset de quota do mês corrente de ${quick.user.email}?`
        }
        confirmLabel={quick?.kind === "revoke" ? "Revogar" : "Resetar"}
        onConfirm={() => void runQuick()}
        onClose={() => setQuick(null)}
      />
    </section>
  );
}
