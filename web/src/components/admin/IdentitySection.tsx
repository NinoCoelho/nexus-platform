// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Corporate identity (Entra ID): OIDC login, group map, directory
// sync and roles. The app secret is WRITE-ONLY: saving replaces it, the
// value never comes back to the screen.

import { useCallback, useEffect, useState } from "react";
import { api } from "../../api";
import { errorMessage, useT } from "../../i18n";
import type { UserRow } from "../../types";
import { Button } from "../Button";
import EntraSetupWizard from "./EntraSetupWizard";
import { Badge, Skeleton, toast } from "../ui";
import OffboardDialog from "./OffboardDialog";
import { canOffboard, canToggleStatus } from "../handover/adminModel";
import { useConfirm } from "../../hooks/useConfirm";

type Oidc = {
  enabled: boolean;
  ready: boolean;
  tenant: string;
  client_id: string;
  client_secret_credential: string;
  secret_configured: boolean;
  redirect_uri: string;
  redirect_uri_effective: string;
  redirect_uri_suggested: string;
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

  async function saveOidc(override: Partial<Oidc> = {}): Promise<boolean> {
    if (!form) return false;
    const f = { ...form, ...override };
    try {
      await api("PUT", "/admin/identity/oidc", {
        enabled: f.enabled,
        tenant: f.tenant,
        client_id: f.client_id,
        redirect_uri: f.redirect_uri,
        allowed_domains: domains.split(/[,;\s]+/).filter(Boolean),
        auto_provision: f.auto_provision,
        link_existing: f.link_existing,
        label: f.label,
        sync_minutes: f.sync_minutes,
        ...(secret ? { client_secret: secret } : {}),
      });
      setSecret("");
      toast(t("org.identity.saved"));
      await refresh();
      return true;
    } catch (e) {
      toast(errorMessage(e), "error");
      return false;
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

  const [confirm, confirmEl] = useConfirm();

  async function removeMapping(id: string, name: string) {
    if (!(await confirm({ title: t("org.identity.removeMap"), message: t("org.identity.removeMapConfirm", { name }), confirmLabel: t("org.identity.removeMap") }))) return;
    try {
      await api("DELETE", `/admin/identity/group-map/${encodeURIComponent(id)}`);
      void refresh();
    } catch (e) {
      toast(errorMessage(e), "error");
    }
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

  const [offboarding, setOffboarding] = useState<UserRow | null>(null);

  async function setStatus(u: UserRow, status: "active" | "disabled") {
    if (status === "disabled" && !(await confirm({ title: t("org.identity.disable"), message: t("org.identity.disableConfirm", { name: u.email }), confirmLabel: t("org.identity.disable") }))) return;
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
      {error && <div className="banner">{error}</div>}
      {confirmEl}
      <EntraSetupWizard
        form={form}
        setForm={(f) => setForm(f)}
        domains={domains}
        setDomains={setDomains}
        secret={secret}
        setSecret={setSecret}
        onSave={(o) => saveOidc(o)}
      />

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
                  <button className="icon-btn danger" aria-label={t("org.identity.removeMapAria", { name: m.label || m.entra_group_id })} onClick={() => void removeMapping(m.entra_group_id, m.label || m.entra_group_id)}>✕</button>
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
                <td>{u.status === "active" ? t("org.common.active") : u.status === "offboarded" ? <Badge tone="warning">{t("org.users.statusOffboarded")}</Badge> : <strong>{u.status}</strong>}</td>
                <td>
                  {canToggleStatus(u) && (
                    <Button size="compact" variant="ghost" onClick={() => void setStatus(u, u.status === "active" ? "disabled" : "active")}>
                      {u.status === "active" ? t("org.identity.disable") : t("org.identity.reenable")}
                    </Button>
                  )}
                  {canOffboard(u) && (
                    <Button size="compact" variant="ghost" onClick={() => setOffboarding(u)}>
                      {t("org.identity.offboard")}
                    </Button>
                  )}
                  {u.status === "offboarded" && <span className="muted">{t("org.identity.offboardedNote")}</span>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
      <OffboardDialog user={offboarding} onClose={() => setOffboarding(null)} onDone={onRefreshUsers} />
    </>
  );
}
