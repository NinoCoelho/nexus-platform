// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Admin > Microsoft 365: configuration of the per-user (delegated) connector.
// The client secret is write-only: it is never read back, only "configured".

import { useCallback, useEffect, useState } from "react";
import { api } from "../../api";
import { errorMessage, hasKey, useT, type I18nKey } from "../../i18n";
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
  allow_write: boolean;
  max_attachment_mb: number;
  packs: string[];
  available_packs: string[];
  scopes: string[];
};
type Step = { id: string; ok: boolean; detail: string };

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
  const [steps, setSteps] = useState<Step[] | null>(null);

  const refresh = useCallback(async () => {
    try {
      setCfg(await api<M365>("GET", "/admin/m365"));
      setError("");
    } catch (e) {
      setError(errorMessage(e));
    }
  }, []);
  useEffect(() => {
    void refresh();
  }, [refresh]);

  async function save() {
    if (!cfg) return;
    try {
      await api("PUT", "/admin/m365", {
        enabled: cfg.enabled,
        tenant: cfg.tenant.trim(),
        client_id: cfg.client_id.trim(),
        redirect_uri: cfg.redirect_uri.trim(),
        allow_write: cfg.allow_write,
        packs: cfg.packs,
        max_attachment_mb: cfg.max_attachment_mb,
        ...(secret ? { client_secret: secret } : {}),
      });
      setSecret("");
      setSteps(null);
      toast(t("org.m365.saved"));
      void refresh();
    } catch (e) {
      toast(errorMessage(e), "error");
    }
  }

  async function check() {
    try {
      const r = await api<{ ok: boolean; steps: Step[] }>("POST", "/admin/m365/check");
      setSteps(r.steps);
      if (r.ok) toast(t("org.m365.checkOk"));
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
  const stepLabel = (id: string) => (hasKey(`org.m365.step.${id}`) ? t(`org.m365.step.${id}` as I18nKey) : id);

  return (
    <section className="wide">
      <h2>{t("org.m365.title")}</h2>
      <p className="settings-help" style={{ marginTop: 0 }}>
        {t("org.m365.help")}
      </p>
      {error && <div className="banner">{error}</div>}
      <div className="admin-form-grid">
        <label className="settings-field">
          <span>{t("org.m365.enabled")}</span>
          <input type="checkbox" checked={cfg.enabled} onChange={(e) => setCfg({ ...cfg, enabled: e.target.checked })} />
        </label>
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
        <label className="settings-field">
          <span>{t("org.m365.redirect")}</span>
          <input value={cfg.redirect_uri} placeholder={cfg.redirect_uri_effective} onChange={(e) => setCfg({ ...cfg, redirect_uri: e.target.value })} />
          <small className="muted">{t("org.m365.redirectEffective", { uri: cfg.redirect_uri || cfg.redirect_uri_effective })}</small>
        </label>
        <label className="settings-field">
          <span>{t("org.m365.maxMb")}</span>
          <input
            type="number"
            min={1}
            max={100}
            value={cfg.max_attachment_mb}
            onChange={(e) => setCfg({ ...cfg, max_attachment_mb: Math.max(1, Math.min(100, Number(e.target.value) || 1)) })}
          />
        </label>
        <label className="settings-field">
          <span>{t("org.m365.allowWrite")}</span>
          <input type="checkbox" checked={cfg.allow_write} onChange={(e) => setCfg({ ...cfg, allow_write: e.target.checked })} />
          {cfg.allow_write && <small className="muted">{t("org.m365.writeNote")}</small>}
        </label>
        {cfg.available_packs.length > 0 && (
          <div className="settings-field">
            <span>{t("org.m365.packs")}</span>
            {cfg.available_packs.map((p) => (
              <label key={p}>
                <input
                  type="checkbox"
                  checked={cfg.packs.includes(p)}
                  onChange={(e) =>
                    setCfg({ ...cfg, packs: e.target.checked ? [...cfg.packs, p] : cfg.packs.filter((x) => x !== p) })
                  }
                />{" "}
                {packLabel(p)}
              </label>
            ))}
            <small className="muted">{t("org.m365.packsNote")}</small>
          </div>
        )}
      </div>
      <p className="settings-help">{t("org.m365.scopes")}</p>
      <p>
        {cfg.scopes.map((s) => (
          <code key={s} style={{ marginRight: 8 }}>
            {s}
          </code>
        ))}
      </p>
      <div className="admin-toolbar">
        <Button variant="primary" onClick={() => void save()}>
          {t("org.m365.save")}
        </Button>
        <Button onClick={() => void check()}>{t("org.m365.check")}</Button>
      </div>
      {steps && (
        <ul className="settings-help">
          {steps.map((s) => (
            <li key={s.id}>
              {s.ok ? "✓" : "✗"} {stepLabel(s.id)}
              {!s.ok && s.detail ? ` — ${s.detail}` : ""}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
