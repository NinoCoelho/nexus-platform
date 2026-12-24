// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// SharePoint setup wizard: app registration, permissions, real checks
// (POST /admin/sharepoint/check) and the site/library picker. The app secret is
// write-only. What is left unchecked leaves the search index when saved.

import { useCallback, useEffect, useState } from "react";
import { api } from "../../api";
import { errorMessage, useT, type I18nKey } from "../../i18n";
import { Button } from "../Button";
import { toast } from "../ui";
import { worst, type Badge, type Check } from "./wizardKit";

export type SpConfig = {
  enabled: boolean;
  ready: boolean;
  tenant: string;
  client_id: string;
  client_secret_credential: string;
  secret_configured: boolean;
  sites: string[];
  libraries: string[];
  site_libraries: Record<string, string[]>;
  sync_minutes: number;
  acl_refresh_minutes: number;
  acl_max_age_hours: number;
  max_file_mb: number;
};
export type OidcApp = { tenant: string; client_id: string; client_secret_credential: string; secret_configured: boolean };
export type SpDrive = { drive_id: string; site: string; library: string; docs: number; last_sync_at: string | null };

type CheckResult = { checks: Check[]; can_list: boolean; can_enable: boolean };
type Site = { site: string; name: string; url: string };
type Library = { id: string; name: string };

const OWN_CREDENTIAL = "sharepoint-client-secret";

export default function SharepointSetupWizard(props: {
  cfg: SpConfig;
  oidc: OidcApp;
  drives: SpDrive[];
  onSaved: () => Promise<void>;
}) {
  const { cfg, oidc, drives, onSaved } = props;
  const { t } = useT();
  const sharedNow = cfg.client_secret_credential === oidc.client_secret_credential;
  const [step, setStep] = useState(cfg.ready ? 3 : 0);
  const [shared, setShared] = useState(sharedNow);
  const [tenant, setTenant] = useState(cfg.tenant);
  const [clientId, setClientId] = useState(cfg.client_id);
  const [secret, setSecret] = useState("");
  const [result, setResult] = useState<CheckResult | null>(null);
  const [busy, setBusy] = useState(false);

  const [query, setQuery] = useState("");
  const [listed, setListed] = useState<Site[] | null>(null);
  const [truncated, setTruncated] = useState(false);
  const [listError, setListError] = useState("");
  const [listing, setListing] = useState(false);
  const [manual, setManual] = useState("");
  const [sites, setSites] = useState<string[]>(cfg.sites);
  // a site present here has an explicit library choice; absent = all libraries
  const [chosen, setChosen] = useState<Record<string, string[]>>(cfg.site_libraries);
  const [libraries, setLibraries] = useState<Record<string, Library[]>>({});
  const [enabled, setEnabled] = useState(cfg.enabled || !cfg.sites.length);

  const oidcReady = !!(oidc.tenant && oidc.client_id && oidc.secret_configured);

  const runChecks = useCallback(async () => {
    setBusy(true);
    try {
      setResult(await api<CheckResult>("POST", "/admin/sharepoint/check"));
    } catch (e) {
      toast(errorMessage(e), "error");
    } finally {
      setBusy(false);
    }
  }, []);

  async function saveApp() {
    try {
      await api("PUT", "/admin/identity/sharepoint", shared
        ? { tenant: oidc.tenant, client_id: oidc.client_id, client_secret_credential: oidc.client_secret_credential }
        : { tenant: tenant.trim(), client_id: clientId.trim(), client_secret_credential: OWN_CREDENTIAL, ...(secret ? { client_secret: secret } : {}) });
      setSecret("");
      setResult(null);
      await onSaved();
      setStep(1);
    } catch (e) {
      toast(errorMessage(e), "error");
    }
  }

  async function loadSites() {
    setListing(true);
    setListError("");
    try {
      const d = await api<{ sites: Site[]; truncated: boolean }>("GET", `/admin/sharepoint/sites?q=${encodeURIComponent(query.trim())}`);
      setListed(d.sites);
      setTruncated(d.truncated);
    } catch (e) {
      setListError(errorMessage(e));
    } finally {
      setListing(false);
    }
  }

  const loadLibraries = useCallback(async (site: string) => {
    try {
      const d = await api<{ libraries: Library[] }>("GET", `/admin/sharepoint/libraries?site=${encodeURIComponent(site)}`);
      setLibraries((m) => ({ ...m, [site]: d.libraries }));
    } catch (e) {
      toast(errorMessage(e), "error");
    }
  }, []);

  // sites that already have an explicit choice need their names on screen
  useEffect(() => {
    if (step !== 3) return;
    for (const site of Object.keys(cfg.site_libraries)) void loadLibraries(site);
  }, [step, cfg.site_libraries, loadLibraries]);

  const without = (site: string) => {
    const next = { ...chosen };
    delete next[site];
    return next;
  };

  function toggleSite(site: string, on: boolean) {
    setSites(on ? [...sites, site] : sites.filter((s) => s !== site));
    if (!on) setChosen(without(site));
  }

  function toggleAll(site: string, all: boolean) {
    setChosen(all ? without(site) : { ...chosen, [site]: [] });
    if (!all) void loadLibraries(site);
  }

  function toggleLibrary(site: string, id: string, on: boolean) {
    const ids = chosen[site] ?? [];
    setChosen({ ...chosen, [site]: on ? [...ids, id] : ids.filter((x) => x !== id) });
  }

  function addManual() {
    const site = manual.trim().replace(/^https?:\/\//, "").replace(/\/+$/, "").replace(/^([^/:]+)\//, "$1:/");
    if (!site) return;
    if (!sites.includes(site)) setSites([...sites, site]);
    setManual("");
  }

  async function saveSelection() {
    if (sites.some((s) => chosen[s] && !chosen[s].length)) {
      toast(t("org.sharepoint.wiz.pick.emptyChoice"), "error");
      return;
    }
    const lost = drives.filter((d) => !sites.includes(d.site) || (chosen[d.site] && !chosen[d.site].includes(d.drive_id)));
    const docs = lost.reduce((n, d) => n + d.docs, 0);
    if (docs > 0 && !window.confirm(t("org.sharepoint.wiz.pick.confirmRemove", { count: docs }))) return;
    try {
      await api("PUT", "/admin/identity/sharepoint", {
        sites,
        site_libraries: Object.fromEntries(sites.filter((s) => chosen[s]).map((s) => [s, chosen[s]])),
        libraries: [],
        enabled,
      });
      toast(t("org.sharepoint.saved"));
      await onSaved();
    } catch (e) {
      toast(errorMessage(e), "error");
    }
  }

  const by = (id: string) => result?.checks.find((c) => c.id === id);
  const badges: Badge[] = [
    cfg.tenant && cfg.client_id && cfg.secret_configured ? "ok" : "pending",
    worst([by("consent")]),
    worst([by("config"), by("secret"), by("consent"), by("sites")]),
    cfg.sites.length && cfg.enabled ? "ok" : "pending",
  ];
  const titles = ["app", "permissions", "test", "pick"] as const;

  const known = new Map((listed ?? []).map((s) => [s.site, s]));
  const rows: Site[] = [
    ...sites.map((s) => known.get(s) ?? { site: s, name: s, url: "" }),
    ...(listed ?? []).filter((s) => !sites.includes(s.site)),
  ];

  return (
    <section className="wide">
      <h2>{t("org.sharepoint.titleRag")}</h2>
      <p className="settings-help" style={{ marginTop: 0 }}>{t("org.sharepoint.help")}</p>
      <ol className="wizard-steps">
        {titles.map((k, i) => (
          <li key={k} className={`wizard-step ${i === step ? "open" : ""} ${badges[i]}`}>
            <button className="wizard-head" aria-expanded={i === step} onClick={() => setStep(i)}>
              <span className="wizard-num">{i + 1}</span>
              <span className="wizard-title">{t(`org.sharepoint.wiz.${k}.title`)}</span>
              <span className={`wizard-badge ${badges[i]}`}>{t(`org.identity.wizard.badge.${badges[i]}`)}</span>
            </button>
            {i === step && (
              <div className="wizard-body">
                {i === 0 && (
                  <>
                    <label>
                      <input type="radio" checked={shared} disabled={!oidcReady} onChange={() => setShared(true)} /> {t("org.sharepoint.wiz.app.shared")}
                    </label>
                    <label>
                      <input type="radio" checked={!shared} onChange={() => setShared(false)} /> {t("org.sharepoint.wiz.app.own")}
                    </label>
                    {shared ? (
                      <p className="settings-help">{t("org.sharepoint.wiz.app.sharedNote")}</p>
                    ) : (
                      <>
                        <ol className="ext-steps">
                          <li>{t("org.sharepoint.wiz.app.s1")}</li>
                          <li>{t("org.sharepoint.wiz.app.s2")}</li>
                        </ol>
                        <div className="admin-form-grid">
                          <label className="settings-field">
                            <span>{t("org.sharepoint.tenant")}</span>
                            <input value={tenant} onChange={(e) => setTenant(e.target.value)} />
                          </label>
                          <label className="settings-field">
                            <span>{t("org.sharepoint.clientId")}</span>
                            <input value={clientId} onChange={(e) => setClientId(e.target.value)} />
                          </label>
                          <label className="settings-field">
                            <span>{t("org.sharepoint.clientSecret")} {!sharedNow && cfg.secret_configured && <em className="muted">{t("org.sharepoint.configured")}</em>}</span>
                            <input
                              type="password"
                              autoComplete="new-password"
                              value={secret}
                              placeholder={!sharedNow && cfg.secret_configured ? t("org.sharepoint.secretReplacePh") : t("org.sharepoint.secretPastePh")}
                              onChange={(e) => setSecret(e.target.value)}
                            />
                          </label>
                        </div>
                      </>
                    )}
                    <div className="admin-toolbar">
                      <Button variant="primary" onClick={() => void saveApp()}>{t("org.identity.wizard.saveContinue")}</Button>
                    </div>
                  </>
                )}
                {i === 1 && (
                  <>
                    <ol className="ext-steps">
                      <li>{t("org.sharepoint.wiz.permissions.s1")}</li>
                      <li>{t("org.sharepoint.wiz.permissions.s2")}</li>
                      <li>{t("org.sharepoint.wiz.permissions.s3")}</li>
                    </ol>
                    <p className="settings-help">{t("org.sharepoint.wiz.permissions.selected")}</p>
                    <div className="admin-toolbar">
                      <Button variant="primary" onClick={() => { setStep(2); void runChecks(); }}>{t("org.identity.wizard.next")}</Button>
                    </div>
                  </>
                )}
                {i === 2 && (
                  <>
                    <ul className="wizard-checks">
                      {(result?.checks ?? []).map((c) => (
                        <li key={c.id} className={`wizard-check ${c.status}`}>
                          <strong>{t(`org.sharepoint.wiz.check.${c.id}` as I18nKey)}</strong>
                          <span>{t(`org.identity.wizard.status.${c.status}`)}</span>
                          {c.hint && <p>{t(`org.sharepoint.wiz.hint.${c.hint}` as I18nKey)}{c.detail ? ` (${c.detail})` : ""}</p>}
                        </li>
                      ))}
                    </ul>
                    <div className="admin-toolbar">
                      <Button loading={busy} onClick={() => void runChecks()}>{t("org.identity.wizard.verify")}</Button>
                      <Button variant="ghost" onClick={() => setStep(3)}>{t("org.identity.wizard.next")}</Button>
                    </div>
                  </>
                )}
                {i === 3 && (
                  <>
                    <p className="settings-help">{t("org.sharepoint.wiz.pick.help")}</p>
                    {cfg.libraries.length > 0 && (
                      <div className="banner">{t("org.sharepoint.wiz.pick.legacyFilter", { names: cfg.libraries.join(", ") })}</div>
                    )}
                    <div className="admin-toolbar">
                      <input
                        aria-label={t("org.sharepoint.wiz.pick.search")}
                        placeholder={t("org.sharepoint.wiz.pick.search")}
                        value={query}
                        onChange={(e) => setQuery(e.target.value)}
                        onKeyDown={(e) => e.key === "Enter" && void loadSites()}
                      />
                      <Button loading={listing} onClick={() => void loadSites()}>{t("org.sharepoint.wiz.pick.list")}</Button>
                    </div>
                    {listError && <div className="banner">{listError}</div>}
                    {truncated && <p className="settings-help">{t("org.sharepoint.wiz.pick.truncated")}</p>}
                    {listed && !listed.length && <p className="settings-help">{t("org.sharepoint.wiz.pick.none")}</p>}
                    <ul className="wizard-sites">
                      {rows.map((s) => {
                        const on = sites.includes(s.site);
                        return (
                          <li key={s.site}>
                            <label>
                              <input type="checkbox" checked={on} onChange={(e) => toggleSite(s.site, e.target.checked)} />
                              {" "}<strong>{s.name}</strong> <span className="muted">{s.site}</span>
                            </label>
                            {on && (
                              <div className="wizard-libs">
                                <label>
                                  <input type="checkbox" checked={!chosen[s.site]} onChange={(e) => toggleAll(s.site, e.target.checked)} /> {t("org.sharepoint.wiz.pick.allLibraries")}
                                </label>
                                {chosen[s.site] && (libraries[s.site] ?? []).map((lib) => (
                                  <label key={lib.id}>
                                    <input type="checkbox" checked={chosen[s.site].includes(lib.id)} onChange={(e) => toggleLibrary(s.site, lib.id, e.target.checked)} /> {lib.name}
                                  </label>
                                ))}
                              </div>
                            )}
                          </li>
                        );
                      })}
                    </ul>
                    <div className="admin-toolbar">
                      <input
                        aria-label={t("org.sharepoint.wiz.pick.manual")}
                        placeholder="company.sharepoint.com:/sites/hr"
                        value={manual}
                        onChange={(e) => setManual(e.target.value)}
                        onKeyDown={(e) => e.key === "Enter" && addManual()}
                      />
                      <Button variant="ghost" onClick={addManual}>{t("org.sharepoint.wiz.pick.manual")}</Button>
                    </div>
                    <label>
                      <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} /> {t("org.sharepoint.wiz.pick.enable")}
                    </label>
                    <div className="admin-toolbar">
                      <Button variant="primary" onClick={() => void saveSelection()}>{t("common.save")}</Button>
                    </div>
                  </>
                )}
              </div>
            )}
          </li>
        ))}
      </ol>
    </section>
  );
}
