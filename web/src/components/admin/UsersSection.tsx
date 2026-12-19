// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Users + Invites — one pattern: toolbar (search + "New invite"),
// clickable table (row opens the UserDialog — revoking sessions and resetting quota
// live there, not in the row). Skills and quota are NEVER configured per user:
// everything lives on the group (UserDialog/GroupDialog).

import { useEffect, useMemo, useState } from "react";
import { api } from "../../api";
import { errorMessage, fmtDate, useT } from "../../i18n";
import type { GroupRow, InviteRow, UserRow } from "../../types";
import { Button } from "../Button";
import { Badge, Dialog, EmptyState, Skeleton, toast } from "../ui";
import UserDialog from "./UserDialog";

/** Data curta no idioma corrente — colunas de data das listas do admin. */
export function fmtListDate(iso: string | null): string {
  if (!iso) return "—";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "—" : fmtDate(d, { dateStyle: "short" });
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
  const { t } = useT();
  const [groups, setGroups] = useState<GroupRow[]>([]);
  const [invites, setInvites] = useState<InviteRow[]>([]);
  const [invitesLoading, setInvitesLoading] = useState(true);
  const [invitesError, setInvitesError] = useState("");
  const [search, setSearch] = useState("");
  const [dialogUser, setDialogUser] = useState<UserRow | null>(null);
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
        setInvitesError(errorMessage(e));
      } finally {
        setInvitesLoading(false);
      }
    },
    [],
  );
  useEffect(() => {
    void refreshInvites();
  }, [refreshInvites]);

  // Groups for the UserDialog select (the dialog itself fetches the rest).
  useEffect(() => {
    let cancelled = false;
    api<GroupRow[]>("GET", "/admin/groups").then(
      (gs) => {
        if (!cancelled) setGroups(gs);
      },
      () => {
        /* select stays empty; error shows up when using the other sections */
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

  async function createInvite() {
    setActionError("");
    try {
      const inv = await api<{ link: string }>("POST", "/admin/invites", { email: inviteEmail.trim() });
      setInviteLink(inv.link);
      setInviteEmail("");
      void refreshInvites();
    } catch (e) {
      setActionError(errorMessage(e));
    }
  }

  return (
    <section className="wide">
      <h2>{t("org.users.title")}</h2>

      <div className="admin-toolbar">
        <input
          className="admin-search"
          placeholder={t("org.users.searchPh")}
          value={search}
          aria-label={t("org.users.searchAria")}
          onChange={(e) => setSearch(e.target.value)}
        />
        <Button variant="primary" size="compact" onClick={() => { setInviteLink(""); setInviteOpen(true); }}>
          {t("org.users.newInvite")}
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
          message={users.length === 0 ? t("org.users.emptyNone") : t("org.users.emptySearch")}
          action={users.length === 0 ? { label: t("org.users.newInvite"), onClick: () => setInviteOpen(true) } : undefined}
        />
      ) : (
        <table className="table">
          <thead>
            <tr>
              <th>{t("org.users.colEmail")}</th>
              <th>{t("org.users.colGroup")}</th>
              <th>{t("org.users.colRole")}</th>
              <th>{t("org.users.colCreated")}</th>
            </tr>
          </thead>
          <tbody>
            {filtered.map((u) => (
              <tr
                key={u.id}
                className="admin-row"
                tabIndex={0}
                aria-label={t("org.users.openAria", { email: u.email })}
                onClick={() => setDialogUser(u)}
                onKeyDown={(e) => e.key === "Enter" && setDialogUser(u)}
              >
                <td>
                  {u.email}
                  {u.status === "disabled" && <>{" "}<Badge tone="warning">{t("org.users.statusDisabled")}</Badge></>}
                  {u.status === "offboarded" && <>{" "}<Badge tone="danger">{t("org.users.statusOffboarded")}</Badge></>}
                </td>
                <td>{u.group_name ?? <span className="muted">{t("org.users.noGroup")}</span>}</td>
                <td>{u.role === "admin" ? <Badge tone="accent">{u.role}</Badge> : <span className="muted">{u.role}</span>}</td>
                <td className="muted">{fmtListDate(u.created_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <h2 className="admin-h2-sub">{t("org.users.invites")}</h2>
      {invitesError && <div className="banner">{invitesError}</div>}
      {invitesLoading ? (
        <div className="admin-loading">
          <Skeleton style={{ height: 34 }} />
        </div>
      ) : invites.length === 0 ? (
        <EmptyState message={t("org.users.invitesEmpty")} action={{ label: t("org.users.newInvite"), onClick: () => setInviteOpen(true) }} />
      ) : (
        <table className="table">
          <thead>
            <tr>
              <th>{t("org.users.colEmail")}</th>
              <th>{t("org.common.status")}</th>
              <th>{t("org.users.colCreated")}</th>
              <th>{t("org.users.colExpires")}</th>
            </tr>
          </thead>
          <tbody>
            {invites.map((inv) => (
              <tr
                key={inv.token}
                className="admin-row"
                tabIndex={0}
                aria-label={t("org.users.inviteAria", { email: inv.email })}
                onClick={() => setInviteDetail(inv)}
                onKeyDown={(e) => e.key === "Enter" && setInviteDetail(inv)}
              >
                <td>{inv.email}</td>
                <td>{inv.used_at ? <Badge tone="success">{t("org.users.used")}</Badge> : <Badge tone="warning">{t("org.users.pending")}</Badge>}</td>
                <td className="muted">{fmtListDate(inv.created_at)}</td>
                <td className="muted">{fmtListDate(inv.expires_at)}</td>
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

      {/* Invite: creation in a dialog (never inline), link shown once. */}
      <Dialog
        open={inviteOpen}
        title={t("org.users.newInvite")}
        onClose={() => setInviteOpen(false)}
        actions={
          <>
            <Button variant="ghost" onClick={() => setInviteOpen(false)}>
              {t("common.close")}
            </Button>
            <Button
              variant="primary"
              disabled={!inviteEmail.trim()}
              onClick={() => void createInvite()}
            >
              {t("org.users.createInvite")}
            </Button>
          </>
        }
      >
        <p className="settings-help">
          {t("org.users.inviteHelp")}
        </p>
        <label className="settings-field">
          <span>{t("org.users.inviteeEmail")}</span>
          <input
            value={inviteEmail}
            placeholder="name@company.com"
            onChange={(e) => setInviteEmail(e.target.value)}
          />
        </label>
        {inviteLink && (
          <div style={{ marginTop: "var(--space-3)" }}>
            <p className="settings-help">{t("org.users.acceptLink")}</p>
            <code style={{ wordBreak: "break-all" }}>{inviteLink}</code>{" "}
            <button
              className="link"
              onClick={() => {
                void navigator.clipboard?.writeText(inviteLink);
                toast(t("org.users.linkCopied"));
              }}
            >
              {t("org.users.copyLink")}
            </button>
          </div>
        )}
      </Dialog>

      {/* Invite detail (clickable row): token + status + expiry. */}
      <Dialog
        open={inviteDetail !== null}
        title={t("org.users.inviteDialog", { email: inviteDetail?.email ?? "" })}
        onClose={() => setInviteDetail(null)}
      >
        {inviteDetail && (
          <>
            <div className="admin-form-grid">
              <label className="settings-field">
                <span>{t("org.common.status")}</span>
                <input readOnly value={inviteDetail.used_at ? t("org.users.used") : t("org.users.pending")} />
              </label>
              <label className="settings-field">
                <span>{t("org.users.colCreated")}</span>
                <input readOnly value={fmtListDate(inviteDetail.created_at)} />
              </label>
              <label className="settings-field">
                <span>{t("org.users.expiresAt")}</span>
                <input readOnly value={fmtListDate(inviteDetail.expires_at)} />
              </label>
            </div>
            <p className="settings-help" style={{ marginTop: "var(--space-3)" }}>
              {t("org.users.token")} <code>{inviteDetail.token}</code>
            </p>
          </>
        )}
      </Dialog>
    </section>
  );
}
