// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Admin > Microsoft 365: setup wizard for the per-user (delegated) connector, same
// pattern as the Entra login wizard: 5 steps, each with instructions and a real
// checkpoint (POST /admin/m365/check). The client secret is write-only.

import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../../api";
import { errorMessage, useT, type I18nKey } from "../../i18n";
import { Button } from "../Button";
import { Skeleton, toast } from "../ui";

type M365 = {
  enabled: boolean;
  ready: boolean;
  tenant: string;
  client_id: string;
  secret_configured: boolean;
  redirect_uri: string;
  redirect_uri_effective: string;
  redirect_uri_suggested: string;
  allow_write: boolean;
  max_attachment_mb: number;
  packs: string[];
  available_packs: string[];
  scopes: string[];
};
type Check = { id: string; status: "ok" | "warn" | "fail" | "skip"; hint: string; detail: string };
type CheckResult = { checks: Check[]; can_enable: boolean; redirect_uri: string };
type Badge = "pending" | "ok" | "warn" | "fail";

const ADMIN_CONSENT = new Set(["ChannelMessage.Read.All", "OnlineMeetingTranscript.Read.All"]);

const worst = (cs: (Check | undefined)[]): Badge => {
  const list = cs.filter(Boolean) as Check[];
  if (list.some((c) => c.status === "fail")) return "fail";
  if (list.some((c) => c.status === "warn")) return "warn";
  if (list.length && list.every((c) => c.status === "ok")) return "ok";
  return "pending";
};

export default function M365AdminSection() {
  const { t } = useT();
  const packLabel = (p: string) =>
    p === "teams" ? t("org.m365.pack.teams")
    : p === "lists" ? t("org.m365.pack.lists")
    : p === "tasks" ? t("org.m365.pack.tasks")
    : p === "people" ? t("org.m365.pack.people")
    : p === "meetings" ? t("org.m365.pack.meetings")
    : p === "mailbox" ? t("org.m365.pack.mailbox")
    : p;
  const [cfg, setCfg] = useState<M365 | null>(null);
  const [secret, setSecret] = useState("");
  const [error, setError] = useState("");
  const [step, setStep] = useState(0);
  const [result, setResult] = useState<CheckResult | null>(null);
  const [busy, setBusy] = useState(false);
  const autoRan = useRef(false);

  const refresh = useCallback(async () => {
    try {
      const c = await api<M365>("GET", "/admin/m365");
      setCfg(c);
      setError("");
      return c;
    } catch (e) {
      setError(errorMessage(e));
      return null;
    }
  }, []);
  useEffect(() => {
    void refresh();
  }, [refresh]);

  const runChecks = useCallback(async () => {
    setBusy(true);
    try {
      setResult(await api<CheckResult>("POST", "/admin/m365/check"));
    } catch (e) {
      toast(errorMessage(e), "error");
    } finally {
      setBusy(false);
    }
  }, []);

  // Already configured? Run the checkpoints and open on the first pending step.
  useEffect(() => {
    if (autoRan.current || !cfg?.client_id) return;
    autoRan.current = true;
    void (async () => {
      await runChecks();
      setStep(cfg.enabled ? 4 : 1);
    })();
  }, [cfg, runChecks]);

  async function save(override?: Partial<M365>, next?: number, check = false): Promise<boolean> {
    if (!cfg) return false;
    const c = { ...cfg, ...override };
    try {
      await api("PUT", "/admin/m365", {
        enabled: c.enabled,
        tenant: c.tenant.trim(),
        client_id: c.client_id.trim(),
        redirect_uri: c.redirect_uri.trim(),
        allow_write: c.allow_write,
        packs: c.packs,
        max_attachment_mb: c.max_attachment_mb,
        ...(secret ? { client_secret: secret } : {}),
      });
      setSecret("");
      toast(t("org.m365.saved"));
      await refresh();
      if (check) await runChecks();
      if (next !== undefined) setStep(next);
      return true;
    } catch (e) {
      toast(errorMessage(e), "error");
      return false;
    }
  }

  // Consent test: the admin connects their OWN account; the check then compares the
  // permissions Microsoft actually granted with what the configuration asks for.
  async function connectAdmin() {
    try {
      const r = await api<{ url: string }>("POST", "/m365/connect");
      window.location.href = r.url;
    } catch (e) {
      toast(errorMessage(e), "error");
    }
  }

  if (!cfg) {
    return (
      <section className="wide">
        <h2>{t("org.m365.title")}</h2>
        {error ? <div className="banner">{error}</div> : <Skeleton style={{ height: 34 }} />}
      </section>
    );
  }

  const redirect = cfg.redirect_uri || cfg.redirect_uri_suggested || cfg.redirect_uri_effective;
  const by = (id: string) => result?.checks.find((c) => c.id === id);
  const badges: Badge[] = [
    cfg.client_id ? "ok" : "pending",
    worst([by("config"), by("secret")]),
    cfg.client_id && cfg.secret_configured ? "ok" : "pending",
    worst([by("consent")]),
    cfg.enabled && cfg.ready ? "ok" : "pending",
  ];
  const titles = ["register", "credentials", "features", "permissions", "activate"] as const;
  const needsAdminConsent = cfg.scopes.filter((s) => ADMIN_CONSENT.has(s));

  const checkList = (ids: string[]) =>
    ids.map((id) => {
      const c = by(id);
      if (!c) return null;
      const hint = c.hint ? t(`org.m365.wizard.hint.${c.hint}` as I18nKey) : "";
      return (
        <li key={id} className={`wizard-check ${c.status}`}>
          <strong>{t(`org.m365.wizard.check.${id}` as I18nKey)}</strong>
          <span>{t(`org.identity.wizard.status.${c.status}`)}</span>
          {(hint || c.detail) && (
            <p>
              {hint}
              {c.detail ? ` (${c.detail})` : ""}
            </p>
          )}
        </li>
      );
    });
  const verifyBtn = (
    <Button loading={busy} onClick={() => void runChecks()}>
      {t("org.identity.wizard.verify")}
    </Button>
  );

  return (
    <section className="wide entra-wizard">
      <h2>{t("org.m365.title")}</h2>
      <p className="settings-help" style={{ marginTop: 0 }}>
        {t("org.m365.help")}
      </p>
      {error && <div className="banner">{error}</div>}
      <ol className="wizard-steps">
        {titles.map((k, i) => (
          <li key={k} className={`wizard-step ${i === step ? "open" : ""} ${badges[i]}`}>
            <button className="wizard-head" aria-expanded={i === step} onClick={() => setStep(i)}>
              <span className="wizard-num">{i + 1}</span>
              <span className="wizard-title">{t(`org.m365.wizard.${k}.title`)}</span>
              <span className={`wizard-badge ${badges[i]}`}>{t(`org.identity.wizard.badge.${badges[i]}`)}</span>
            </button>
            {i === step && (
              <div className="wizard-body">
                {i === 0 && (
                  <>
                    <ol className="ext-steps">
                      <li>{t("org.m365.wizard.register.s1")}</li>
                      <li>{t("org.m365.wizard.register.s2")}</li>
                      <li>{t("org.m365.wizard.register.s3")}</li>
                    </ol>
                    <div className="wizard-copy">
                      <code>{redirect}</code>
                      <Button
                        size="compact"
                        aria-label={t("org.identity.wizard.copyRedirect")}
                        onClick={() => {
                          navigator.clipboard?.writeText(redirect).then(
                            () => toast(t("org.identity.wizard.copied")),
                            () => undefined,
                          );
                        }}
                      >
                        {t("org.identity.wizard.copy")}
                      </Button>
                    </div>
                    {redirect.startsWith("http://") && !/^http:\/\/(localhost|127\.0\.0\.1)/.test(redirect) && (
                      <div className="banner">{t("org.m365.wizard.register.httpWarn")}</div>
                    )}
                    <label className="settings-field">
                      <span>{t("org.m365.redirect")}</span>
                      <input
                        value={cfg.redirect_uri}
                        placeholder={cfg.redirect_uri_suggested}
                        onChange={(e) => setCfg({ ...cfg, redirect_uri: e.target.value })}
                      />
                    </label>
                    <div className="admin-toolbar">
                      <Button variant="primary" onClick={() => void save({ redirect_uri: cfg.redirect_uri }, 1)}>
                        {t("org.m365.wizard.register.done")}
                      </Button>
                    </div>
                  </>
                )}
                {i === 1 && (
                  <>
                    <ol className="ext-steps">
                      <li>{t("org.m365.wizard.credentials.s1")}</li>
                      <li>{t("org.m365.wizard.credentials.s2")}</li>
                    </ol>
                    <div className="admin-form-grid">
                      <label className="settings-field">
                        <span>{t("org.m365.tenant")}</span>
                        <input value={cfg.tenant} onChange={(e) => setCfg({ ...cfg, tenant: e.target.value })} />
                      </label>
                      <label className="settings-field">
                        <span>{t("org.m365.clientId")}</span>
                        <input value={cfg.client_id} onChange={(e) => setCfg({ ...cfg, client_id: e.target.value })} />
                      </label>
                      <label className="settings-field">
                        <span>
                          {t("org.m365.clientSecret")} {cfg.secret_configured && <em className="muted">{t("org.m365.configured")}</em>}
                        </span>
                        <input
                          type="password"
                          autoComplete="new-password"
                          value={secret}
                          placeholder={cfg.secret_configured ? t("org.m365.secretReplacePh") : t("org.m365.secretPastePh")}
                          onChange={(e) => setSecret(e.target.value)}
                        />
                      </label>
                    </div>
                    <p className="settings-help">{t("org.m365.wizard.credentials.secretNote")}</p>
                    <ul className="wizard-checks">{checkList(["config", "secret"])}</ul>
                    <div className="admin-toolbar">
                      <Button variant="primary" onClick={() => void save(undefined, undefined, true)}>
                        {t("org.identity.wizard.saveVerify")}
                      </Button>
                      <Button variant="ghost" onClick={() => setStep(2)}>
                        {t("org.identity.wizard.next")}
                      </Button>
                    </div>
                  </>
                )}
                {i === 2 && (
                  <>
                    <p className="settings-help">{t("org.m365.wizard.features.help")}</p>
                    <div className="pack-list">
                      <label>
                        <input
                          type="checkbox"
                          checked={cfg.allow_write}
                          onChange={(e) => setCfg({ ...cfg, allow_write: e.target.checked })}
                        />
                        <span>{t("org.m365.allowWrite")}</span>
                      </label>
                      {cfg.allow_write && <small className="muted">{t("org.m365.writeNote")}</small>}
                      {cfg.available_packs.map((p) => (
                        <label key={p}>
                          <input
                            type="checkbox"
                            checked={cfg.packs.includes(p)}
                            onChange={(e) =>
                              setCfg({ ...cfg, packs: e.target.checked ? [...cfg.packs, p] : cfg.packs.filter((x) => x !== p) })
                            }
                          />
                          <span>{packLabel(p)}</span>
                        </label>
                      ))}
                    </div>
                    <small className="muted">{t("org.m365.packsNote")}</small>
                    <label className="settings-field" style={{ maxWidth: 220 }}>
                      <span>{t("org.m365.maxMb")}</span>
                      <input
                        type="number"
                        min={1}
                        max={100}
                        value={cfg.max_attachment_mb}
                        onChange={(e) => setCfg({ ...cfg, max_attachment_mb: Math.max(1, Math.min(100, Number(e.target.value) || 1)) })}
                      />
                    </label>
                    <div className="admin-toolbar">
                      <Button variant="primary" onClick={() => void save(undefined, 3)}>
                        {t("org.identity.wizard.saveContinue")}
                      </Button>
                    </div>
                  </>
                )}
                {i === 3 && (
                  <>
                    <ol className="ext-steps">
                      <li>{t("org.m365.wizard.permissions.s1")}</li>
                      <li>{t("org.m365.wizard.permissions.s2")}</li>
                      <li>{t("org.m365.wizard.permissions.s3")}</li>
                    </ol>
                    <p className="settings-help">{t("org.m365.scopes")}</p>
                    <div className="wizard-copy">
                      <code>
                        {cfg.scopes.filter((s) => s !== "offline_access").join(" ")}
                      </code>
                      <Button
                        size="compact"
                        onClick={() => {
                          navigator.clipboard?.writeText(cfg.scopes.filter((s) => s !== "offline_access").join("\n")).then(
                            () => toast(t("org.identity.wizard.copied")),
                            () => undefined,
                          );
                        }}
                      >
                        {t("org.identity.wizard.copy")}
                      </Button>
                    </div>
                    {needsAdminConsent.length > 0 && (
                      <div className="banner">
                        {t("org.m365.wizard.permissions.adminConsent", { scopes: needsAdminConsent.join(", ") })}
                      </div>
                    )}
                    <ul className="wizard-checks">{checkList(["consent"])}</ul>
                    <div className="admin-toolbar">
                      <Button variant="primary" onClick={() => void connectAdmin()}>
                        {t("org.m365.wizard.permissions.connect")}
                      </Button>
                      {verifyBtn}
                      <Button variant="ghost" onClick={() => setStep(4)}>
                        {t("org.identity.wizard.next")}
                      </Button>
                    </div>
                  </>
                )}
                {i === 4 && (
                  <>
                    <p className="settings-help">{t("org.m365.wizard.activate.help")}</p>
                    <ul className="wizard-checks">{checkList(["config", "secret", "redirect", "consent"])}</ul>
                    <p className="settings-help">
                      {t(cfg.allow_write ? "org.m365.wizard.activate.writeOn" : "org.m365.wizard.activate.writeOff")}{" "}
                      {cfg.packs.length > 0
                        ? t("org.m365.wizard.activate.packsOn", { packs: cfg.packs.map(packLabel).join(", ") })
                        : t("org.m365.wizard.activate.packsOff")}
                    </p>
                    <div className="admin-toolbar">
                      {verifyBtn}
                      <Button
                        variant="primary"
                        disabled={!result?.can_enable || cfg.enabled}
                        onClick={() => void save({ enabled: true }, undefined, true)}
                      >
                        {cfg.enabled ? t("org.m365.wizard.activate.on") : t("org.m365.wizard.activate.enable")}
                      </Button>
                      <Button onClick={() => setStep(2)}>{t("org.m365.wizard.activate.editFeatures")}</Button>
                      {cfg.enabled && (
                        <Button variant="ghost" onClick={() => void save({ enabled: false }, undefined, true)}>
                          {t("org.m365.wizard.activate.disable")}
                        </Button>
                      )}
                    </div>
                    {cfg.enabled && <p className="settings-help">{t("org.m365.wizard.activate.usersHint")}</p>}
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
