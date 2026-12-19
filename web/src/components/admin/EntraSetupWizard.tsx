// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Onboarding wizard for Microsoft login (Entra ID): 5 steps, each with
// instructions and a real checkpoint (POST /admin/identity/oidc/check). The app
// secret stays WRITE-ONLY: saving replaces it, the value never comes back.

import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../../api";
import { errorMessage, useT, type I18nKey } from "../../i18n";
import { Button } from "../Button";
import { toast } from "../ui";

export type OidcForm = {
  enabled: boolean;
  ready: boolean;
  tenant: string;
  client_id: string;
  secret_configured: boolean;
  redirect_uri: string;
  redirect_uri_effective: string;
  redirect_uri_suggested: string;
  allowed_domains: string[];
  auto_provision: boolean;
  link_existing: boolean;
  label: string;
  sync_minutes: number;
};
type Check = { id: string; status: "ok" | "warn" | "fail" | "skip"; hint: string; detail: string };
type CheckResult = { checks: Check[]; can_enable: boolean; redirect_uri: string };
type Badge = "pending" | "ok" | "warn" | "fail";

const worst = (cs: (Check | undefined)[]): Badge => {
  const list = cs.filter(Boolean) as Check[];
  if (list.some((c) => c.status === "fail")) return "fail";
  if (list.some((c) => c.status === "warn")) return "warn";
  if (list.length && list.every((c) => c.status === "ok")) return "ok";
  return "pending";
};

function Copyable({ value, label }: { value: string; label: string }) {
  const { t } = useT();
  return (
    <div className="wizard-copy">
      <code>{value}</code>
      <Button
        size="compact"
        aria-label={label}
        onClick={() => {
          navigator.clipboard?.writeText(value).then(
            () => toast(t("org.identity.wizard.copied")),
            () => undefined,
          );
        }}
      >
        {t("org.identity.wizard.copy")}
      </Button>
    </div>
  );
}

export default function EntraSetupWizard<F extends OidcForm>(props: {
  form: F;
  setForm: (f: F) => void;
  domains: string;
  setDomains: (d: string) => void;
  secret: string;
  setSecret: (s: string) => void;
  onSave: (override?: Partial<OidcForm>) => Promise<boolean>;
}) {
  const { form, setForm, domains, setDomains, secret, setSecret, onSave } = props;
  const { t } = useT();
  const [step, setStep] = useState(0);
  const [result, setResult] = useState<CheckResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [customUrl, setCustomUrl] = useState(false);
  const autoRan = useRef(false);

  const redirect = form.redirect_uri || form.redirect_uri_suggested;
  const by = (id: string) => result?.checks.find((c) => c.id === id);

  const runChecks = useCallback(async () => {
    setBusy(true);
    try {
      setResult(await api<CheckResult>("POST", "/admin/identity/oidc/check"));
    } catch (e) {
      toast(errorMessage(e), "error");
    } finally {
      setBusy(false);
    }
  }, []);

  // Already configured before? Run the checkpoints and open on the first pending step.
  useEffect(() => {
    if (autoRan.current || !form.client_id) return;
    autoRan.current = true;
    void (async () => {
      await runChecks();
      setStep(form.enabled ? 4 : 1);
    })();
  }, [form.client_id, form.enabled, runChecks]);

  const badges: Badge[] = [
    form.redirect_uri ? "ok" : "pending",
    worst([by("config"), by("tenant"), by("secret")]),
    worst([by("graph")]),
    domains.trim() ? "ok" : "pending",
    form.enabled && form.ready ? "ok" : "pending",
  ];
  const titles = ["register", "credentials", "permissions", "access", "activate"] as const;

  async function save(override?: Partial<OidcForm>, next?: number, check = false) {
    if (await onSave(override)) {
      if (check) await runChecks();
      if (next !== undefined) setStep(next);
    }
  }

  const checkList = (ids: string[]) =>
    ids.map((id) => {
      const c = by(id);
      if (!c) return null;
      const hint = c.hint ? t(`org.identity.wizard.hint.${c.hint}` as I18nKey) : "";
      return (
        <li key={id} className={`wizard-check ${c.status}`}>
          <strong>{t(`org.identity.wizard.check.${id}` as I18nKey)}</strong>
          <span>{t(`org.identity.wizard.status.${c.status}`)}</span>
          {hint && <p>{hint}{c.detail && c.hint !== "missing_consent" ? ` (${c.detail})` : c.detail ? ` ${c.detail}` : ""}</p>}
        </li>
      );
    });

  const verifyBtn = (
    <Button loading={busy} onClick={() => void runChecks()}>{t("org.identity.wizard.verify")}</Button>
  );

  return (
    <section className="wide entra-wizard">
      <h2>{t("org.identity.loginTitle")}</h2>
      <p className="settings-help" style={{ marginTop: 0 }}>{t("org.identity.loginHelp")}</p>
      <ol className="wizard-steps">
        {titles.map((k, i) => (
          <li key={k} className={`wizard-step ${i === step ? "open" : ""} ${badges[i]}`}>
            <button className="wizard-head" aria-expanded={i === step} onClick={() => setStep(i)}>
              <span className="wizard-num">{i + 1}</span>
              <span className="wizard-title">{t(`org.identity.wizard.${k}.title`)}</span>
              <span className={`wizard-badge ${badges[i]}`}>{t(`org.identity.wizard.badge.${badges[i]}`)}</span>
            </button>
            {i === step && (
              <div className="wizard-body">
                {i === 0 && (
                  <>
                    <ol className="ext-steps">
                      <li>{t("org.identity.wizard.register.s1")}</li>
                      <li>{t("org.identity.wizard.register.s2")}</li>
                      <li>{t("org.identity.wizard.register.s3")}</li>
                    </ol>
                    <Copyable value={redirect} label={t("org.identity.wizard.copyRedirect")} />
                    {redirect.startsWith("http://") && !/^http:\/\/(localhost|127\.0\.0\.1)/.test(redirect) && (
                      <div className="banner">{t("org.identity.wizard.register.httpWarn")}</div>
                    )}
                    {form.redirect_uri_effective !== redirect && !form.redirect_uri && (
                      <p className="settings-help">{t("org.identity.wizard.register.proxyNote")}</p>
                    )}
                    <button className="link-btn" onClick={() => setCustomUrl(!customUrl)}>
                      {t("org.identity.wizard.register.custom")}
                    </button>
                    {customUrl && (
                      <input
                        aria-label={t("org.identity.redirectUri")}
                        value={form.redirect_uri}
                        placeholder={form.redirect_uri_suggested}
                        onChange={(e) => setForm({ ...form, redirect_uri: e.target.value })}
                      />
                    )}
                    <div className="admin-toolbar">
                      <Button variant="primary" onClick={() => void save({ redirect_uri: redirect }, 1)}>
                        {t("org.identity.wizard.register.done")}
                      </Button>
                    </div>
                  </>
                )}
                {i === 1 && (
                  <>
                    <ol className="ext-steps">
                      <li>{t("org.identity.wizard.credentials.s1")}</li>
                      <li>{t("org.identity.wizard.credentials.s2")}</li>
                    </ol>
                    <div className="admin-form-grid">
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
                    </div>
                    <p className="settings-help">{t("org.identity.wizard.credentials.secretNote")}</p>
                    <ul className="wizard-checks">{checkList(["config", "tenant", "secret"])}</ul>
                    <div className="admin-toolbar">
                      <Button variant="primary" onClick={() => void save(undefined, undefined, true)}>
                        {t("org.identity.wizard.saveVerify")}
                      </Button>
                      <Button variant="ghost" onClick={() => setStep(2)}>{t("org.identity.wizard.next")}</Button>
                    </div>
                  </>
                )}
                {i === 2 && (
                  <>
                    <ol className="ext-steps">
                      <li>{t("org.identity.wizard.permissions.s1")}</li>
                      <li>{t("org.identity.wizard.permissions.s2")}</li>
                      <li>{t("org.identity.wizard.permissions.s3")}</li>
                    </ol>
                    <p className="settings-help">{t("org.identity.wizard.permissions.optional")}</p>
                    <ul className="wizard-checks">{checkList(["graph"])}</ul>
                    <div className="admin-toolbar">
                      {verifyBtn}
                      <Button variant="ghost" onClick={() => setStep(3)}>{t("org.identity.wizard.next")}</Button>
                    </div>
                  </>
                )}
                {i === 3 && (
                  <>
                    <div className="admin-form-grid">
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
                        <input type="number" min={0} value={form.sync_minutes} onChange={(e) => setForm({ ...form, sync_minutes: Number(e.target.value) || 0 })} />
                      </label>
                    </div>
                    <p className="settings-help">{t("org.identity.wizard.access.help")}</p>
                    {!domains.trim() && <div className="banner">{t("org.identity.wizard.access.emptyWarn")}</div>}
                    <div className="admin-toolbar">
                      <Button variant="primary" onClick={() => void save(undefined, 4)}>{t("org.identity.wizard.saveContinue")}</Button>
                    </div>
                  </>
                )}
                {i === 4 && (
                  <>
                    <p className="settings-help">{t("org.identity.wizard.activate.help")}</p>
                    <ul className="wizard-checks">{checkList(["config", "tenant", "secret", "graph", "redirect"])}</ul>
                    <div className="admin-toolbar">
                      {verifyBtn}
                      <Button
                        variant="primary"
                        disabled={!result?.can_enable || form.enabled}
                        onClick={() => void save({ enabled: true }, undefined, true)}
                      >
                        {form.enabled ? t("org.identity.wizard.activate.on") : t("org.identity.wizard.activate.enable")}
                      </Button>
                      {form.enabled && (
                        <Button variant="ghost" onClick={() => void save({ enabled: false }, undefined, true)}>
                          {t("org.identity.wizard.activate.disable")}
                        </Button>
                      )}
                    </div>
                    {form.enabled && form.ready && (
                      <p className="settings-help">
                        {t("org.identity.wizard.activate.testHint")}{" "}
                        <a href="/auth/oidc/login" target="_blank" rel="noreferrer">{t("org.identity.wizard.activate.testLogin")}</a>
                      </p>
                    )}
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
