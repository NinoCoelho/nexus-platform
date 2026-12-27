// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Admin > Google: setup of the per-user (delegated) connector. Same visual pattern as the
// Microsoft 365 wizard: steps with instructions and a real checkpoint (POST
// /admin/google/check). The client secret is write-only.

import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../../api";
import { errorMessage, useT, type I18nKey } from "../../i18n";
import { Button } from "../Button";
import { startGoogleConnect } from "../settings/sections/GoogleSection";
import { Skeleton, toast } from "../ui";

type GoogleCfg = {
  enabled: boolean;
  ready: boolean;
  client_id: string;
  secret_configured: boolean;
  redirect_uri: string;
  redirect_uri_effective: string;
  redirect_uri_suggested: string;
  allow_write: boolean;
  max_attachment_mb: number;
  max_accounts_per_user: number;
  packs: string[];
  available_packs: string[];
  scopes: string[];
};
type Check = { id: string; status: "ok" | "fail" | "skip"; hint: string; detail: string };
type CheckResult = { checks: Check[]; can_enable: boolean };
type Badge = "pending" | "ok" | "fail";

const STEPS = ["project", "credentials", "features", "permissions", "activate"] as const;
const clamp = (v: string, hi: number) => Math.max(1, Math.min(hi, Number(v) || 1));

export default function GoogleAdminSection() {
  const { t } = useT();
  const [cfg, setCfg] = useState<GoogleCfg | null>(null);
  const [secret, setSecret] = useState("");
  const [error, setError] = useState("");
  const [step, setStep] = useState(0);
  const [result, setResult] = useState<CheckResult | null>(null);
  const [busy, setBusy] = useState(false);
  const autoRan = useRef(false);

  const refresh = useCallback(async () => {
    try {
      setCfg(await api<GoogleCfg>("GET", "/admin/google"));
      setError("");
    } catch (e) {
      setError(errorMessage(e));
    }
  }, []);
  useEffect(() => {
    void refresh();
  }, [refresh]);

  const runChecks = useCallback(async () => {
    setBusy(true);
    try {
      setResult(await api<CheckResult>("POST", "/admin/google/check"));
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
    void runChecks().then(() => setStep(cfg.enabled ? 4 : 1));
  }, [cfg, runChecks]);

  async function save(override?: Partial<GoogleCfg>, next?: number) {
    if (!cfg) return;
    const c = { ...cfg, ...override };
    try {
      await api("PUT", "/admin/google", {
        enabled: c.enabled,
        client_id: c.client_id.trim(),
        redirect_uri: c.redirect_uri.trim(),
        allow_write: c.allow_write,
        packs: c.packs,
        max_attachment_mb: c.max_attachment_mb,
        max_accounts_per_user: c.max_accounts_per_user,
        ...(secret ? { client_secret: secret } : {}),
      });
      setSecret("");
      toast(t("org.google.saved"));
      await refresh();
      await runChecks();
      if (next !== undefined) setStep(next);
    } catch (e) {
      toast(errorMessage(e), "error");
    }
  }

  if (!cfg) {
    return (
      <section className="wide">
        <h2>{t("org.google.title")}</h2>
        {error ? <div className="banner">{error}</div> : <Skeleton style={{ height: 34 }} />}
      </section>
    );
  }

  // What Nexus will actually send: a hint that differs from it would end in redirect_uri_mismatch.
  const redirect = cfg.redirect_uri || cfg.redirect_uri_suggested || cfg.redirect_uri_effective;
  const by = (id: string) => result?.checks.find((c) => c.id === id);
  const badge = (...ids: string[]): Badge => {
    const list = ids.map(by);
    if (list.some((c) => c?.status === "fail")) return "fail";
    return list.every((c) => c?.status === "ok") ? "ok" : "pending";
  };
  const badges: Badge[] = [
    cfg.client_id ? "ok" : "pending",
    badge("config", "secret"),
    cfg.client_id && cfg.secret_configured ? "ok" : "pending",
    badge("consent"),
    cfg.enabled && cfg.ready ? "ok" : "pending",
  ];
  const copy = (text: string) =>
    navigator.clipboard?.writeText(text).then(() => toast(t("org.identity.wizard.copied")), () => undefined);
  const steps = (step: string, n: number) => (
    <ol className="ext-steps">
      {Array.from({ length: n }, (_, i) => <li key={i}>{t(`org.google.wizard.${step}.s${i + 1}` as I18nKey)}</li>)}
    </ol>
  );
  const checkList = (...ids: string[]) => (
    <ul className="wizard-checks">
      {ids.map((id) => {
        const c = by(id);
        if (!c) return null;
        const hint = c.hint ? t(`org.google.wizard.hint.${c.hint}` as I18nKey) : "";
        return (
          <li key={id} className={`wizard-check ${c.status}`}>
            <strong>{t(`org.google.wizard.check.${id}` as I18nKey)}</strong>
            <span>{t(`org.identity.wizard.status.${c.status}`)}</span>
            {(hint || c.detail) && <p>{hint}{c.detail ? ` (${c.detail})` : ""}</p>}
          </li>
        );
      })}
    </ul>
  );
  const verifyBtn = (
    <Button loading={busy} onClick={() => void runChecks()}>{t("org.identity.wizard.verify")}</Button>
  );
  const number = (key: "max_attachment_mb" | "max_accounts_per_user", label: I18nKey, hi: number) => (
    <label className="settings-field" style={{ maxWidth: 220 }}>
      <span>{t(label)}</span>
      <input type="number" min={1} max={hi} value={cfg[key]}
        onChange={(e) => setCfg({ ...cfg, [key]: clamp(e.target.value, hi) })} />
    </label>
  );

  const bodies = [
    <>
      {steps("project", 5)}
      <div className="wizard-copy">
        <code>{redirect}</code>
        <Button size="compact" aria-label={t("org.identity.wizard.copyRedirect")} onClick={() => void copy(redirect)}>
          {t("org.identity.wizard.copy")}
        </Button>
      </div>
      <p className="settings-help">{t("org.google.wizard.project.audience")}</p>
      <label className="settings-field">
        <span>{t("org.google.redirect")}</span>
        <input value={cfg.redirect_uri} placeholder={cfg.redirect_uri_suggested}
          onChange={(e) => setCfg({ ...cfg, redirect_uri: e.target.value })} />
      </label>
      <div className="admin-toolbar">
        {/* store the address shown above, so what was registered at Google is what gets sent */}
        <Button variant="primary" onClick={() => void save({ redirect_uri: redirect }, 1)}>
          {t("org.google.wizard.project.done")}
        </Button>
      </div>
    </>,
    <>
      <div className="admin-form-grid">
        <label className="settings-field">
          <span>{t("org.google.clientId")}</span>
          <input value={cfg.client_id} onChange={(e) => setCfg({ ...cfg, client_id: e.target.value })} />
        </label>
        <label className="settings-field">
          <span>
            {t("org.google.clientSecret")} {cfg.secret_configured && <em className="muted">{t("org.google.configured")}</em>}
          </span>
          <input type="password" autoComplete="new-password" value={secret}
            placeholder={cfg.secret_configured ? t("org.google.secretReplacePh") : t("org.google.secretPastePh")}
            onChange={(e) => setSecret(e.target.value)} />
        </label>
      </div>
      <p className="settings-help">{t("org.google.wizard.credentials.secretNote")}</p>
      {checkList("config", "secret")}
      <div className="admin-toolbar">
        <Button variant="primary" onClick={() => void save()}>{t("org.identity.wizard.saveVerify")}</Button>
        <Button variant="ghost" onClick={() => setStep(2)}>{t("org.identity.wizard.next")}</Button>
      </div>
    </>,
    <>
      <p className="settings-help">{t("org.google.wizard.features.help")}</p>
      <div className="pack-list">
        <label>
          <input type="checkbox" checked={cfg.allow_write}
            onChange={(e) => setCfg({ ...cfg, allow_write: e.target.checked })} />
          <span>{t("org.google.allowWrite")}</span>
        </label>
        {cfg.available_packs.map((p) => (
          <label key={p}>
            <input type="checkbox" checked={cfg.packs.includes(p)}
              onChange={(e) => setCfg({ ...cfg, packs: e.target.checked ? [...cfg.packs, p] : cfg.packs.filter((x) => x !== p) })} />
            <span>{t(`org.google.pack.${p}` as I18nKey)}</span>
          </label>
        ))}
      </div>
      <small className="muted">{t("org.google.packsNote")}</small>
      {number("max_accounts_per_user", "org.google.maxAccounts", 20)}
      {number("max_attachment_mb", "org.google.maxMb", 100)}
      <div className="admin-toolbar">
        <Button variant="primary" onClick={() => void save(undefined, 3)}>{t("org.identity.wizard.saveContinue")}</Button>
      </div>
    </>,
    <>
      {steps("permissions", 2)}
      <div className="wizard-copy">
        <code>{cfg.scopes.join(" ")}</code>
        <Button size="compact" onClick={() => void copy(cfg.scopes.join("\n"))}>{t("org.identity.wizard.copy")}</Button>
      </div>
      {checkList("consent")}
      <div className="admin-toolbar">
        <Button variant="primary" disabled={!cfg.enabled}
          onClick={() => void startGoogleConnect().catch((e) => toast(errorMessage(e), "error"))}>
          {t("org.google.wizard.permissions.connect")}
        </Button>
        {verifyBtn}
        <Button variant="ghost" onClick={() => setStep(4)}>{t("org.identity.wizard.next")}</Button>
      </div>
      {!cfg.enabled && <p className="settings-help">{t("org.google.wizard.permissions.enableFirst")}</p>}
    </>,
    <>
      <p className="settings-help">{t("org.google.wizard.activate.help")}</p>
      {checkList("config", "secret", "redirect", "consent")}
      <div className="admin-toolbar">
        {verifyBtn}
        {cfg.enabled ? (
          <Button variant="ghost" onClick={() => void save({ enabled: false })}>{t("org.google.wizard.activate.disable")}</Button>
        ) : (
          <Button variant="primary" disabled={!result?.can_enable} onClick={() => void save({ enabled: true })}>
            {t("org.google.wizard.activate.enable")}
          </Button>
        )}
      </div>
      {cfg.enabled && <p className="settings-help">{t("org.google.wizard.activate.usersHint")}</p>}
    </>,
  ];

  return (
    <section className="wide entra-wizard">
      <h2>{t("org.google.title")}</h2>
      <p className="settings-help" style={{ marginTop: 0 }}>{t("org.google.help")}</p>
      {error && <div className="banner">{error}</div>}
      <ol className="wizard-steps">
        {STEPS.map((k, i) => (
          <li key={k} className={`wizard-step ${i === step ? "open" : ""} ${badges[i]}`}>
            <button className="wizard-head" aria-expanded={i === step} onClick={() => setStep(i)}>
              <span className="wizard-num">{i + 1}</span>
              <span className="wizard-title">{t(`org.google.wizard.${k}.title`)}</span>
              <span className={`wizard-badge ${badges[i]}`}>{t(`org.identity.wizard.badge.${badges[i]}`)}</span>
            </button>
            {i === step && <div className="wizard-body">{bodies[i]}</div>}
          </li>
        ))}
      </ol>
    </section>
  );
}
