// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Organization service credentials (write-only) — admin pattern:
// toolbar with search + "New credential" (dialog), clickable row opens the
// detail dialog where the ASSOCIATION (grants) lives — never inline editing.

import { useEffect, useMemo, useState } from "react";
import { api } from "../../api";
import { errorMessage, useT } from "../../i18n";
import type { UserRow } from "../../types";
import { Button } from "../Button";
import { ConfirmDialog, Dialog, EmptyState, Skeleton, toast } from "../ui";
import { fmtListDate } from "./UsersSection";
import { GrantsEditor, grantSummary, type Grant } from "./GrantsEditor";
import { useConfirm } from "../../hooks/useConfirm";

type OrgCred = {
  id: string;
  name: string;
  kind: string;
  created_at: string;
  updated_at: string;
  grants: Grant[];
};

const EMPTY_FORM = { name: "", value: "", kind: "api-key" };

export default function OrgCredentialsSection({ users }: { users: UserRow[] }) {
  const { t } = useT();
  const [creds, setCreds] = useState<OrgCred[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [search, setSearch] = useState("");
  const [createOpen, setCreateOpen] = useState(false);
  const [form, setForm] = useState(EMPTY_FORM);
  const [detail, setDetail] = useState<OrgCred | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<OrgCred | null>(null);
  const [confirm, confirmEl] = useConfirm();

  const refresh = useMemo(
    () => async () => {
      setError("");
      try {
        setCreds(await api<OrgCred[]>("GET", "/admin/credentials/service"));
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
    () => creds.filter((c) => !term || c.name.toLowerCase().includes(term) || c.kind.toLowerCase().includes(term)),
    [creds, term],
  );

  /** Keeps the detail dialog in sync with the reloaded state. */
  useEffect(() => {
    if (!detail) return;
    const fresh = creds.find((c) => c.id === detail.id);
    if (fresh && fresh !== detail) setDetail(fresh);
  }, [creds, detail]);

  function subjectLabel(g: Grant): string {
    if (g.subject_type === "user") return emails.get(g.subject_id) ?? g.subject_id;
    return g.subject_id;
  }

  async function createCredential() {
    setError("");
    try {
      await api("PUT", "/admin/credentials/service", form);
      setForm(EMPTY_FORM);
      setCreateOpen(false);
      toast(t("org.creds.saved"));
      void refresh();
    } catch (e) {
      setError(errorMessage(e));
    }
  }

  async function setGrants(credId: string, grants: Grant[]) {
    setError("");
    try {
      const out = await api<{ grants: Grant[] }>(
        "PUT",
        `/admin/credentials/service/${credId}/grants`,
        { grants },
      );
      setCreds((prev) => prev.map((c) => (c.id === credId ? { ...c, grants: out.grants } : c)));
    } catch (e) {
      setError(errorMessage(e));
    }
  }

  // grants are saved at once: taking one away is asked first
  async function changeGrants(cred: NonNullable<typeof detail>, next: Grant[]) {
    const removed = cred.grants.find((g) => !next.includes(g));
    if (removed && !(await confirm({ title: t("org.creds.removeGrantTitle"), message: t("org.creds.removeGrantConfirm", { name: subjectLabel(removed), credential: cred.name }), confirmLabel: t("org.creds.removeGrantTitle") }))) return;
    await setGrants(cred.id, next);
  }

  return (
    <section className="wide">
      {confirmEl}
      <h2>{t("org.creds.title")}</h2>

      <div className="admin-toolbar">
        <input
          className="admin-search"
          placeholder={t("org.creds.searchPh")}
          value={search}
          aria-label={t("org.creds.searchAria")}
          onChange={(e) => setSearch(e.target.value)}
        />
        <Button variant="primary" size="compact" onClick={() => setCreateOpen(true)}>
          {t("org.creds.new")}
        </Button>
      </div>

      <p className="settings-help" style={{ marginTop: 0 }}>
        {t("org.creds.help")}
      </p>

      {error && <div className="banner">{error}</div>}

      {loading ? (
        <div className="admin-loading">
          <Skeleton style={{ height: 34 }} />
        </div>
      ) : filtered.length === 0 ? (
        <EmptyState
          message={creds.length === 0 ? t("org.creds.emptyNone") : t("org.creds.emptySearch")}
          action={creds.length === 0 ? { label: t("org.creds.new"), onClick: () => setCreateOpen(true) } : undefined}
        />
      ) : (
        <table>
          <thead>
            <tr>
              <th>{t("org.common.name")}</th>
              <th>{t("org.common.type")}</th>
              <th>{t("org.creds.colGrants")}</th>
              <th>{t("org.creds.colUpdated")}</th>
              <th aria-label={t("org.common.actions")} />
            </tr>
          </thead>
          <tbody>
            {filtered.map((cr) => (
              <tr
                key={cr.id}
                className="admin-row"
                tabIndex={0}
                aria-label={t("org.creds.detailAria", { name: cr.name })}
                onClick={() => setDetail(cr)}
                onKeyDown={(e) => e.key === "Enter" && setDetail(cr)}
              >
                <td>
                  <strong>{cr.name}</strong>
                </td>
                <td className="muted">{cr.kind}</td>
                <td>
                  {cr.grants.length > 0 ? (
                    <span className="grant-chip" title={cr.grants.map(subjectLabel).join(", ")}>
                      {grantSummary(cr.grants, t)}
                    </span>
                  ) : (
                    <span className="muted">{t("org.creds.noGrant")}</span>
                  )}
                </td>
                <td className="muted">{fmtListDate(cr.updated_at)}</td>
                <td className="admin-actions-cell">
                  <button
                    className="icon-btn danger"
                    title={t("org.creds.deleteTitle")}
                    aria-label={t("org.creds.deleteAria", { name: cr.name })}
                    onClick={(e) => {
                      e.stopPropagation();
                      setDeleteTarget(cr);
                    }}
                  >
                    ✕
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {/* Creation in a dialog — never inline in the toolbar. */}
      <Dialog
        open={createOpen}
        title={t("org.creds.new")}
        onClose={() => setCreateOpen(false)}
        actions={
          <>
            <Button variant="ghost" onClick={() => setCreateOpen(false)}>
              {t("common.close")}
            </Button>
            <Button
              variant="primary"
              disabled={!form.name.trim() || !form.value}
              onClick={() => void createCredential()}
            >
              {t("common.save")}
            </Button>
          </>
        }
      >
        <p className="settings-help">
          {t("org.creds.createHelp")}
        </p>
        <div className="admin-form-grid">
          <label className="settings-field">
            <span>{t("org.common.name")}</span>
            <input
              value={form.name}
              placeholder={t("org.creds.namePh")}
              onChange={(e) => setForm({ ...form, name: e.target.value })}
            />
          </label>
          <label className="settings-field">
            <span>{t("org.common.type")}</span>
            <select value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value })}>
              <option value="api-key">api-key</option>
              <option value="token">token</option>
              <option value="secret">secret</option>
              <option value="login">login</option>
            </select>
          </label>
          <label className="settings-field">
            <span>{t("org.creds.value")}</span>
            <input
              type="password"
              value={form.value}
              placeholder={t("org.creds.valuePh")}
              onChange={(e) => setForm({ ...form, value: e.target.value })}
            />
          </label>
        </div>
      </Dialog>

      {/* Detail + grants (the association lives HERE, not in the row). */}
      <Dialog
        open={detail !== null}
        title={detail ? t("org.creds.dialogTitle", { name: detail.name }) : t("org.creds.dialogTitleBare")}
        onClose={() => setDetail(null)}
      >
        {detail && (
          <>
            <div className="admin-form-grid">
              <label className="settings-field">
                <span>{t("org.common.name")}</span>
                <input readOnly value={detail.name} />
              </label>
              <label className="settings-field">
                <span>{t("org.common.type")}</span>
                <input readOnly value={detail.kind} />
              </label>
              <label className="settings-field">
                <span>{t("org.creds.created")}</span>
                <input readOnly value={fmtListDate(detail.created_at)} />
              </label>
            </div>

            <section className="settings-section admin-dsec" style={{ marginTop: "var(--space-4)" }}>
              <h3>{t("org.creds.grantsTitle")}</h3>
              <p className="settings-help">{t("org.creds.grantsHelp")}</p>
              <GrantsEditor
                grants={detail.grants}
                users={users}
                onChange={(next) => void changeGrants(detail, next)}
              />
            </section>
          </>
        )}
      </Dialog>

      <ConfirmDialog
        open={deleteTarget !== null}
        destructive
        title={t("org.creds.deleteTitle")}
        message={
          deleteTarget
            ? t("org.creds.deleteMsg", { name: deleteTarget.name })
            : ""
        }
        confirmLabel={t("common.delete")}
        onConfirm={() => {
          if (deleteTarget) void api("DELETE", `/admin/credentials/service/${deleteTarget.id}`).then(() => refresh());
        }}
        onClose={() => setDeleteTarget(null)}
      />
    </section>
  );
}
