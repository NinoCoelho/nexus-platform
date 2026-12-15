// Credenciais de serviço da organização (write-only) — padrão do admin:
// toolbar com busca + "Nova credencial" (diálogo), linha clicável abre o
// diálogo de detalhe onde mora a ASSOCIAÇÃO (grants) — nunca edição inline.

import { useEffect, useMemo, useState } from "react";
import { api } from "../../api";
import { errorMessage, useT } from "../../i18n";
import type { UserRow } from "../../types";
import { Button } from "../Button";
import { ConfirmDialog, Dialog, EmptyState, Skeleton, toast } from "../ui";
import { fmtListDate } from "./UsersSection";

type Grant = { subject_type: "user" | "plan" | "skill"; subject_id: string };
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
  const [grantType, setGrantType] = useState<Grant["subject_type"]>("user");
  const [grantTarget, setGrantTarget] = useState("");
  const [deleteTarget, setDeleteTarget] = useState<OrgCred | null>(null);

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

  /** Mantém o diálogo de detalhe em sync com o estado recarregado. */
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

  return (
    <section className="wide">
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
                      {t("org.creds.grantCount", { n: cr.grants.length })}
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

      {/* Criação em diálogo — nunca inline na toolbar. */}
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

      {/* Detalhe + grants (a associação mora AQUI, não na linha). */}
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
              <p className="settings-help">
                {t("org.creds.grantsHelp")}
              </p>
              <div className="cred-list">
                {detail.grants.map((g, i) => (
                  <div key={`${g.subject_type}-${g.subject_id}-${i}`} className="cred-item">
                    <span className="cred-name">
                      {g.subject_type === "skill" ? "⚙" : g.subject_type === "plan" ? "◫" : "👤"}{" "}
                      {subjectLabel(g)}
                    </span>
                    <button
                      className="icon-btn danger"
                      title={t("org.creds.removeGrantTitle")}
                      aria-label={t("org.creds.removeGrantAria", { name: subjectLabel(g) })}
                      onClick={() =>
                        void setGrants(
                          detail.id,
                          detail.grants.filter((_, j) => j !== i),
                        )
                      }
                    >
                      ✕
                    </button>
                  </div>
                ))}
                {detail.grants.length === 0 && <p className="muted">{t("org.creds.noGrant")}</p>}
              </div>

              <div className="row" style={{ marginTop: "var(--space-3)" }}>
                <select
                  value={grantType}
                  aria-label={t("org.creds.grantTypeAria")}
                  onChange={(e) => {
                    setGrantType(e.target.value as Grant["subject_type"]);
                    setGrantTarget("");
                  }}
                >
                  <option value="user">{t("org.creds.typeUser")}</option>
                  <option value="plan">{t("org.creds.typeGroup")}</option>
                  <option value="skill">{t("org.creds.typeSkill")}</option>
                </select>
                {grantType === "user" ? (
                  <select
                    value={grantTarget}
                    aria-label={t("org.creds.grantUserAria")}
                    onChange={(e) => setGrantTarget(e.target.value)}
                  >
                    <option value="" disabled>
                      {t("org.creds.selectUser")}
                    </option>
                    {users.map((u) => (
                      <option key={u.id} value={u.id}>
                        {u.email}
                      </option>
                    ))}
                  </select>
                ) : (
                  <input
                    value={grantTarget}
                    placeholder={grantType === "skill" ? t("org.creds.skillNamePh") : t("org.creds.groupIdPh")}
                    onChange={(e) => setGrantTarget(e.target.value)}
                  />
                )}
                <Button
                  variant="primary"
                  disabled={!grantTarget.trim()}
                  onClick={() => {
                    if (!detail) return;
                    void setGrants(detail.id, [
                      ...detail.grants,
                      { subject_type: grantType, subject_id: grantTarget.trim() },
                    ]);
                    setGrantTarget("");
                  }}
                >
                  {t("org.creds.addGrant")}
                </Button>
              </div>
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
