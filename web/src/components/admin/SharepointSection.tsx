// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// SharePoint como RAG: configuração do conector Graph (app-only), status da
// sincronização incremental e ação "sincronizar agora". Permission trimming é
// aplicado na consulta — esta tela só administra a fonte.

import { useCallback, useEffect, useState } from "react";
import { api } from "../../api";
import { errorMessage, fmtDateTime, fmtNumber, hasKey, useT, type I18nKey } from "../../i18n";
import { Button } from "../Button";
import { Skeleton, toast } from "../ui";

type Sp = {
  enabled: boolean;
  ready: boolean;
  tenant: string;
  client_id: string;
  secret_configured: boolean;
  sites: string[];
  libraries: string[];
  sync_minutes: number;
  acl_refresh_minutes: number;
  acl_max_age_hours: number;
  max_file_mb: number;
};
type Drive = { drive_id: string; site: string; library: string; docs: number; last_sync_at: string | null };
type Sync = { status: string; running: boolean; started_at: string | null; finished_at: string | null; error: string; stats: Record<string, number> };
type Status = { sync: Sync; drives: Drive[]; docs: number };

export default function SharepointSection() {
  const { t } = useT();
  const statLabel = (k: string) => (hasKey(`org.sharepoint.stat.${k}`) ? t(`org.sharepoint.stat.${k}` as I18nKey) : k);
  const [cfg, setCfg] = useState<Sp | null>(null);
  const [status, setStatus] = useState<Status | null>(null);
  const [sites, setSites] = useState("");
  const [libs, setLibs] = useState("");
  const [secret, setSecret] = useState("");
  const [error, setError] = useState("");

  const refresh = useCallback(async () => {
    try {
      const d = await api<{ sharepoint: Sp }>("GET", "/admin/identity");
      setCfg(d.sharepoint);
      setSites(d.sharepoint.sites.join("\n"));
      setLibs(d.sharepoint.libraries.join(", "));
      setStatus(await api<Status>("GET", "/admin/sharepoint/status"));
      setError("");
    } catch (e) {
      setError(errorMessage(e));
    }
  }, []);
  useEffect(() => {
    void refresh();
  }, [refresh]);

  // enquanto roda, acompanha o status
  useEffect(() => {
    if (!status?.sync.running) return;
    const timer = setInterval(() => {
      api<Status>("GET", "/admin/sharepoint/status").then(setStatus).catch(() => undefined);
    }, 3000);
    return () => clearInterval(timer);
  }, [status?.sync.running]);

  async function save() {
    if (!cfg) return;
    try {
      await api("PUT", "/admin/identity/sharepoint", {
        enabled: cfg.enabled,
        tenant: cfg.tenant,
        client_id: cfg.client_id,
        sites: sites.split("\n").map((s) => s.trim()).filter(Boolean),
        libraries: libs.split(",").map((s) => s.trim()).filter(Boolean),
        sync_minutes: cfg.sync_minutes,
        acl_refresh_minutes: cfg.acl_refresh_minutes,
        acl_max_age_hours: cfg.acl_max_age_hours,
        max_file_mb: cfg.max_file_mb,
        ...(secret ? { client_secret: secret } : {}),
      });
      setSecret("");
      toast(t("org.sharepoint.saved"));
      void refresh();
    } catch (e) {
      toast(errorMessage(e), "error");
    }
  }

  async function syncNow() {
    try {
      await api("POST", "/admin/sharepoint/sync");
      toast(t("org.sharepoint.syncStarted"));
      setTimeout(() => void refresh(), 1200);
    } catch (e) {
      toast(errorMessage(e), "error");
    }
  }

  if (!cfg) {
    return (
      <section className="wide">
        <h2>{t("org.sharepoint.title")}</h2>
        {error ? <div className="banner">{error}</div> : <Skeleton style={{ height: 34 }} />}
      </section>
    );
  }
  const num = (k: keyof Sp) => (e: React.ChangeEvent<HTMLInputElement>) => setCfg({ ...cfg, [k]: Number(e.target.value) || 0 });

  return (
    <>
      <section className="wide">
        <h2>{t("org.sharepoint.titleRag")}</h2>
        <p className="settings-help" style={{ marginTop: 0 }}>
          {t("org.sharepoint.help")}
        </p>
        {error && <div className="banner">{error}</div>}
        <div className="admin-form-grid">
          <label className="settings-field">
            <span>{t("org.sharepoint.enabled")}</span>
            <input type="checkbox" checked={cfg.enabled} onChange={(e) => setCfg({ ...cfg, enabled: e.target.checked })} />
          </label>
          <label className="settings-field">
            <span>{t("org.sharepoint.tenant")}</span>
            <input value={cfg.tenant} onChange={(e) => setCfg({ ...cfg, tenant: e.target.value })} />
          </label>
          <label className="settings-field">
            <span>{t("org.sharepoint.clientId")}</span>
            <input value={cfg.client_id} onChange={(e) => setCfg({ ...cfg, client_id: e.target.value })} />
          </label>
          <label className="settings-field">
            <span>{t("org.sharepoint.clientSecret")} {cfg.secret_configured && <em className="muted">{t("org.sharepoint.configured")}</em>}</span>
            <input
              type="password"
              autoComplete="new-password"
              value={secret}
              placeholder={cfg.secret_configured ? t("org.sharepoint.secretReplacePh") : t("org.sharepoint.secretPastePh")}
              onChange={(e) => setSecret(e.target.value)}
            />
          </label>
          <label className="settings-field">
            <span>{t("org.sharepoint.sites")}</span>
            <textarea rows={3} value={sites} placeholder="empresa.sharepoint.com:/sites/rh" onChange={(e) => setSites(e.target.value)} />
          </label>
          <label className="settings-field">
            <span>{t("org.sharepoint.libraries")}</span>
            <input value={libs} placeholder={t("org.sharepoint.librariesPh")} onChange={(e) => setLibs(e.target.value)} />
          </label>
          <label className="settings-field">
            <span>{t("org.sharepoint.syncEvery")}</span>
            <input type="number" min={0} value={cfg.sync_minutes} onChange={num("sync_minutes")} />
          </label>
          <label className="settings-field">
            <span>{t("org.sharepoint.aclRefresh")}</span>
            <input type="number" min={1} value={cfg.acl_refresh_minutes} onChange={num("acl_refresh_minutes")} />
          </label>
          <label className="settings-field">
            <span>{t("org.sharepoint.aclMaxAge")}</span>
            <input type="number" min={0} value={cfg.acl_max_age_hours} onChange={num("acl_max_age_hours")} />
          </label>
          <label className="settings-field">
            <span>{t("org.sharepoint.maxFile")}</span>
            <input type="number" min={1} value={cfg.max_file_mb} onChange={num("max_file_mb")} />
          </label>
        </div>
        <div className="admin-toolbar">
          <Button variant="primary" onClick={() => void save()}>{t("common.save")}</Button>
          <Button variant="secondary" disabled={!cfg.ready || !!status?.sync.running} onClick={() => void syncNow()}>
            {status?.sync.running ? t("org.sharepoint.syncing") : t("org.sharepoint.syncNow")}
          </Button>
        </div>
      </section>

      <section className="wide">
        <h2>{t("org.sharepoint.syncTitle")}</h2>
        {status && (
          <>
            <p>
              {t("org.sharepoint.situation")} <strong>{status.sync.running ? t("org.sharepoint.running") : status.sync.status === "never" ? t("org.sharepoint.never") : status.sync.status}</strong>
              {status.sync.finished_at && <span className="muted"> · {t("org.sharepoint.finished", { when: fmtDateTime(status.sync.finished_at) })}</span>}
              <span className="muted"> · {t("org.sharepoint.docsInIndex", { count: fmtNumber(status.docs) })}</span>
            </p>
            {status.sync.error && <div className="banner">{status.sync.error}</div>}
            {Object.keys(status.sync.stats).length > 0 && (
              <p className="muted">
                {Object.entries(status.sync.stats).map(([k, v]) => `${statLabel(k)}: ${v}`).join(" · ")}
              </p>
            )}
            <table>
              <thead><tr><th>{t("org.sharepoint.colSite")}</th><th>{t("org.sharepoint.colLibrary")}</th><th>{t("org.sharepoint.colDocs")}</th><th>{t("org.sharepoint.colLastSync")}</th></tr></thead>
              <tbody>
                {status.drives.length === 0 && <tr><td colSpan={4} className="muted">{t("org.sharepoint.noDrives")}</td></tr>}
                {status.drives.map((d) => (
                  <tr key={d.drive_id}>
                    <td>{d.site}</td>
                    <td>{d.library}</td>
                    <td>{d.docs}</td>
                    <td className="muted">{d.last_sync_at ? fmtDateTime(d.last_sync_at) : "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </>
        )}
      </section>
    </>
  );
}
