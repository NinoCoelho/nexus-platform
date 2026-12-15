// Identidade corporativa (Entra ID): login OIDC, mapa de grupos, sincronização
// de diretório e papéis. O segredo do app é WRITE-ONLY: salvar substitui, o
// valor nunca volta para a tela.

import { useCallback, useEffect, useState } from "react";
import { api } from "../../api";
import { errorMessage, useT } from "../../i18n";
import type { UserRow } from "../../types";
import { Button } from "../Button";
import { Skeleton, toast } from "../ui";

type Oidc = {
  enabled: boolean;
  ready: boolean;
  tenant: string;
  client_id: string;
  client_secret_credential: string;
  secret_configured: boolean;
  redirect_uri: string;
  redirect_uri_effective: string;
  allowed_domains: string[];
  auto_provision: boolean;
  link_existing: boolean;
  link_master: boolean;
  label: string;
  sync_minutes: number;
};
type MapRow = { entra_group_id: string; label: string; plan_id: string | null; grant_role: string };
type SyncInfo = { status: string; running: boolean; finished_at: string | null; error: string; stats: Record<string, number> };
type Overview = { oidc: Oidc; group_map: MapRow[]; status: { directory: SyncInfo } };
type Group = { id: string; name: string };

export default function IdentitySection({ users, onRefreshUsers }: { users: UserRow[]; onRefreshUsers: () => void }) {
  const { t } = useT();
  const [data, setData] = useState<Overview | null>(null);
  const [groups, setGroups] = useState<Group[]>([]);
  const [error, setError] = useState("");
  const [form, setForm] = useState<Oidc | null>(null);
  const [domains, setDomains] = useState("");
  const [secret, setSecret] = useState("");
  const [row, setRow] = useState<MapRow>({ entra_group_id: "", label: "", plan_id: null, grant_role: "" });
  const [busy, setBusy] = useState(false);

  const refresh = useCallback(async () => {
    try {
      const [d, g] = await Promise.all([
        api<Overview>("GET", "/admin/identity"),
        api<Group[]>("GET", "/admin/groups"),
      ]);
      setData(d);
      setGroups(g);
      setForm(d.oidc);
      setDomains(d.oidc.allowed_domains.join(", "));
      setError("");
    } catch (e) {
      setError(errorMessage(e));
    }
  }, []);
  useEffect(() => {
    void refresh();
  }, [refresh]);

  async function saveOidc() {
    if (!form) return;
    try {
      await api("PUT", "/admin/identity/oidc", {
        enabled: form.enabled,
        tenant: form.tenant,
        client_id: form.client_id,
        redirect_uri: form.redirect_uri,
        allowed_domains: domains.split(/[,;\s]+/).filter(Boolean),
        auto_provision: form.auto_provision,
        link_existing: form.link_existing,
        label: form.label,
        sync_minutes: form.sync_minutes,
        ...(secret ? { client_secret: secret } : {}),
      });
      setSecret("");
      toast(t("org.identity.saved"));
      void refresh();
    } catch (e) {
      toast(errorMessage(e), "error");
    }
  }

  async function addMapping() {
    try {
      await api("PUT", "/admin/identity/group-map", { ...row, plan_id: row.plan_id || null });
      setRow({ entra_group_id: "", label: "", plan_id: null, grant_role: "" });
      void refresh();
    } catch (e) {
      toast(errorMessage(e), "error");
    }
  }

  async function removeMapping(id: string) {
    await api("DELETE", `/admin/identity/group-map/${encodeURIComponent(id)}`);
    void refresh();
  }

  async function syncDirectory() {
    setBusy(true);
    try {
      const r = await api<Record<string, number>>("POST", "/admin/identity/directory-sync");
      toast(t("org.identity.dirSynced", { disabled: r.disabled ?? 0, updated: r.updated ?? 0 }));
      void refresh();
      onRefreshUsers();
    } catch (e) {
      toast(errorMessage(e), "error");
    } finally {
      setBusy(false);
    }
  }

  async function setRole(u: UserRow, role: string) {
    try {
      await api("PUT", `/admin/users/${u.id}/role`, { role });
      onRefreshUsers();
    } catch (e) {
      toast(errorMessage(e), "error");
    }
  }

  async function setStatus(u: UserRow, status: "active" | "disabled") {
    try {
      await api("POST", `/admin/users/${u.id}/status`, { status });
      onRefreshUsers();
    } catch (e) {
      toast(errorMessage(e), "error");
    }
  }

  if (!data || !form) {
    return (
      <section className="wide">
        <h2>{t("org.identity.title")}</h2>
        {error ? <div className="banner">{error}</div> : <Skeleton style={{ height: 34 }} />}
      </section>
    );
  }
  const dir = data.status.directory;

  return (
    <>
      <section className="wide">
        <h2>{t("org.identity.loginTitle")}</h2>
        <p className="settings-help" style={{ marginTop: 0 }}>
          {t("org.identity.loginHelp")}
        </p>
        {error && <div className="banner">{error}</div>}
        <div className="admin-form-grid">
          <label className="settings-field">
            <span>{t("org.identity.enabled")}</span>
            <input type="checkbox" checked={form.enabled} onChange={(e) => setForm({ ...form, enabled: e.target.checked })} />
          </label>
          <label className="settings-field">
            <span>{t("org.identity.tenant")}</span>
            <input value={form.tenant} onChange={(e) => setForm({ ...form, tenant: e.target.value })} />
          </label>
          <label className="settings-field">
            <span>{t("org.identity.clientId")}</span>
            <input value={form.client_id} onChange={(e) => setForm({ ...form, client_id: e.target.value })} />
          </label>
          <label className="settings-field">
            <span>{t("org.identity.clientSecret")} {form.secret_configured && <em className="muted">{t("org.identity.configured")}</em>}</span>
            <input
              type="password"
              autoComplete="new-password"
              value={secret}
              placeholder={form.secret_configured ? t("org.identity.secretReplacePh") : t("org.identity.secretPastePh")}
              onChange={(e) => setSecret(e.target.value)}
            />
          </label>
          <label className="settings-field">
            <span>{t("org.identity.redirectUri")}</span>
            <input
              value={form.redirect_uri}
              placeholder={form.redirect_uri_effective}
              onChange={(e) => setForm({ ...form, redirect_uri: e.target.value })}
            />
          </label>
          <label className="settings-field">
            <span>{t("org.identity.domains")}</span>
            <input value={domains} placeholder={t("org.identity.domainsPh")} onChange={(e) => setDomains(e.target.value)} />
          </label>
          <label className="settings-field">
            <span>{t("org.identity.autoProvision")}</span>
            <input type="checkbox" checked={form.auto_provision} onChange={(e) => setForm({ ...form, auto_provision: e.target.checked })} />
          </label>
          <label className="settings-field">
            <span>{t("org.identity.linkExisting")}</span>
            <input type="checkbox" checked={form.link_existing} onChange={(e) => setForm({ ...form, link_existing: e.target.checked })} />
          </label>
          <label className="settings-field">
            <span>{t("org.identity.buttonText")}</span>
            <input value={form.label} onChange={(e) => setForm({ ...form, label: e.target.value })} />
          </label>
          <label className="settings-field">
            <span>{t("org.identity.syncEvery")}</span>
            <input
              type="number"
              min={0}
              value={form.sync_minutes}
              onChange={(e) => setForm({ ...form, sync_minutes: Number(e.target.value) || 0 })}
            />
          </label>
        </div>
        <div className="admin-toolbar">
          <Button variant="primary" onClick={() => void saveOidc()}>{t("common.save")}</Button>
          <span className="muted">
            {form.ready ? t("org.identity.ready") : t("org.identity.incomplete")}
          </span>
        </div>
      </section>

      <section className="wide">
        <h2>{t("org.identity.mapTitle")}</h2>
        <p className="settings-help" style={{ marginTop: 0 }}>
          {t("org.identity.mapHelp")}
        </p>
        <table>
          <thead>
            <tr><th>{t("org.identity.colEntraGroup")}</th><th>{t("org.identity.colLabel")}</th><th>{t("org.identity.colPlatformGroup")}</th><th>{t("org.identity.colRole")}</th><th aria-label={t("org.common.actions")} /></tr>
          </thead>
          <tbody>
            {data.group_map.map((m) => (
              <tr key={m.entra_group_id}>
                <td><code>{m.entra_group_id}</code></td>
                <td>{m.label}</td>
                <td>{groups.find((g) => g.id === m.plan_id)?.name ?? <span className="muted">—</span>}</td>
                <td>{m.grant_role === "kb-editor" ? t("org.identity.kbEditor") : <span className="muted">—</span>}</td>
                <td className="admin-actions-cell">
                  <button className="icon-btn danger" aria-label={t("org.identity.removeMapAria", { name: m.label || m.entra_group_id })} onClick={() => void removeMapping(m.entra_group_id)}>✕</button>
                </td>
              </tr>
            ))}
            <tr>
              <td><input aria-label={t("org.identity.objectIdAria")} value={row.entra_group_id} onChange={(e) => setRow({ ...row, entra_group_id: e.target.value })} /></td>
              <td><input aria-label={t("org.identity.labelAria")} value={row.label} onChange={(e) => setRow({ ...row, label: e.target.value })} /></td>
              <td>
                <select aria-label={t("org.identity.platformGroupAria")} value={row.plan_id ?? ""} onChange={(e) => setRow({ ...row, plan_id: e.target.value || null })}>
                  <option value="">{t("org.identity.none")}</option>
                  {groups.map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}
                </select>
              </td>
              <td>
                <select aria-label={t("org.identity.roleAria")} value={row.grant_role} onChange={(e) => setRow({ ...row, grant_role: e.target.value })}>
                  <option value="">{t("org.identity.roleUser")}</option>
                  <option value="kb-editor">{t("org.identity.kbEditor")}</option>
                </select>
              </td>
              <td><Button size="compact" variant="primary" disabled={!row.entra_group_id.trim()} onClick={() => void addMapping()}>{t("org.identity.add")}</Button></td>
            </tr>
          </tbody>
        </table>
      </section>

      <section className="wide">
        <h2>{t("org.identity.dirTitle")}</h2>
        <p className="settings-help" style={{ marginTop: 0 }}>
          {t("org.identity.dirHelp")}
        </p>
        <div className="admin-toolbar">
          <Button variant="secondary" loading={busy} disabled={!form.ready} onClick={() => void syncDirectory()}>
            {t("org.identity.syncNow")}
          </Button>
          <span className="muted">
            {dir.status === "never"
              ? t("org.identity.neverRun")
              : dir.error
                ? t("org.identity.lastRunError", { status: dir.status, error: dir.error })
                : t("org.identity.lastRun", { status: dir.status })}
            {dir.stats && dir.stats.checked !== undefined ? t("org.identity.checked", { n: dir.stats.checked }) : ""}
          </span>
        </div>
      </section>

      <section className="wide">
        <h2>{t("org.identity.rolesTitle")}</h2>
        <p className="settings-help" style={{ marginTop: 0 }}>
          {t("org.identity.rolesHelp")}
        </p>
        <table>
          <thead>
            <tr><th>{t("org.identity.colUser")}</th><th>{t("org.identity.colRole")}</th><th>{t("org.identity.colSituation")}</th><th aria-label={t("org.common.actions")} /></tr>
          </thead>
          <tbody>
            {users.map((u) => (
              <tr key={u.id}>
                <td>{u.email}</td>
                <td>
                  {u.role === "master" ? (
                    <span className="muted">{t("org.identity.admin")}</span>
                  ) : (
                    <select aria-label={t("org.identity.roleOfAria", { email: u.email })} value={u.role} onChange={(e) => void setRole(u, e.target.value)}>
                      <option value="user">{t("org.identity.roleUser")}</option>
                      <option value="kb-editor">{t("org.identity.kbEditorLower")}</option>
                    </select>
                  )}
                </td>
                <td>{u.status === "active" ? t("org.common.active") : <strong>{u.status}</strong>}</td>
                <td>
                  {u.role !== "master" && (
                    <Button size="compact" variant="ghost" onClick={() => void setStatus(u, u.status === "active" ? "disabled" : "active")}>
                      {u.status === "active" ? t("org.identity.disable") : t("org.identity.reenable")}
                    </Button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
    </>
  );
}
