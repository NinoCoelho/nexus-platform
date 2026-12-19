// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Authentication sessions — admin pattern: search in the toolbar, clickable
// row opens the detail dialog, revocation stays as an icon on the row
// with ConfirmDialog.

import { useEffect, useMemo, useState } from "react";
import { api } from "../../api";
import { errorMessage, fmtDateTime, useT } from "../../i18n";
import type { AuthSessionRow, UserRow } from "../../types";
import { ConfirmDialog, Dialog, EmptyState, Skeleton } from "../ui";
import { fmtListDate } from "./UsersSection";

export default function SessionsSection({ users }: { users: UserRow[] }) {
  const { t } = useT();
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
        setError(errorMessage(e));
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
      <h2>{t("org.sessions.title")}</h2>

      <div className="admin-toolbar">
        <input
          className="admin-search"
          placeholder={t("org.sessions.searchPh")}
          value={search}
          aria-label={t("org.sessions.searchAria")}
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
        <EmptyState message={sessions.length === 0 ? t("org.sessions.emptyNone") : t("org.sessions.emptySearch")} />
      ) : (
        <table>
          <thead>
            <tr>
              <th>{t("org.sessions.colUser")}</th>
              <th>{t("org.sessions.colSession")}</th>
              <th>{t("org.common.status")}</th>
              <th>{t("org.sessions.colCreated")}</th>
              <th>{t("org.sessions.colExpires")}</th>
              <th aria-label={t("org.common.actions")} />
            </tr>
          </thead>
          <tbody>
            {filtered.map((s) => (
              <tr
                key={s.id}
                className="admin-row"
                tabIndex={0}
                aria-label={t("org.sessions.detailAria", { id: s.id.slice(0, 8) })}
                onClick={() => setDetail(s)}
                onKeyDown={(e) => e.key === "Enter" && setDetail(s)}
              >
                <td>{emails.get(s.user_id) ?? `${s.user_id.slice(0, 8)}…`}</td>
                <td className="muted">{s.id.slice(0, 8)}…</td>
                <td>{s.revoked_at ? t("org.sessions.revoked") : t("org.sessions.active")}</td>
                <td className="muted">{fmtListDate(s.created_at)}</td>
                <td className="muted">{fmtListDate(s.expires_at)}</td>
                <td className="admin-actions-cell">
                  {!s.revoked_at && (
                    <button
                      className="icon-btn danger"
                      title={t("org.sessions.revokeTitle")}
                      aria-label={t("org.sessions.revokeAria", { id: s.id.slice(0, 8) })}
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
        title={t("org.sessions.colSession")}
        onClose={() => setDetail(null)}
      >
        {detail && (
          <div className="admin-form-grid">
            <label className="settings-field">
              <span>{t("org.sessions.colUser")}</span>
              <input readOnly value={emails.get(detail.user_id) ?? detail.user_id} />
            </label>
            <label className="settings-field">
              <span>{t("org.common.status")}</span>
              <input readOnly value={detail.revoked_at ? t("org.sessions.revoked") : t("org.sessions.active")} />
            </label>
            <label className="settings-field">
              <span>{t("org.sessions.createdAt")}</span>
              <input readOnly value={fmtDateTime(detail.created_at)} />
            </label>
            <label className="settings-field">
              <span>{t("org.sessions.expiresAt")}</span>
              <input readOnly value={fmtDateTime(detail.expires_at)} />
            </label>
            <label className="settings-field">
              <span>{t("org.sessions.userAgent")}</span>
              <input readOnly value={detail.user_agent || "—"} />
            </label>
            <label className="settings-field">
              <span>{t("org.sessions.sessionId")}</span>
              <input readOnly value={detail.id} />
            </label>
          </div>
        )}
      </Dialog>

      <ConfirmDialog
        open={revokeTarget !== null}
        destructive
        title={t("org.sessions.revokeTitle")}
        message={
          revokeTarget
            ? t("org.sessions.revokeMsg", { user: emails.get(revokeTarget.user_id) ?? revokeTarget.user_id })
            : ""
        }
        confirmLabel={t("org.common.revoke")}
        onConfirm={() => {
          if (revokeTarget) void api("DELETE", `/admin/sessions/${revokeTarget.id}`).then(() => refresh());
        }}
        onClose={() => setRevokeTarget(null)}
      />
    </section>
  );
}
