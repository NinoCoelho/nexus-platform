// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// "Google" settings section: each user connects one or more Google accounts (OAuth is
// done by the gateway; tokens never reach the browser or the agent worker).

import { useCallback, useEffect, useState } from "react";

import { api } from "../../../api";
import { errorMessage, hasKey, useT, type I18nKey } from "../../../i18n";
import { Button } from "../../Button";
import { Badge, Skeleton, toast } from "../../ui";
import { useConfirm } from "../../../hooks/useConfirm";

type GoogleAccount = {
  id: string;
  email: string;
  workspace: boolean;
  is_default: boolean;
  state: "ok" | "reconnect";
  missing: string[];
};
type GoogleStatus = {
  enabled: boolean;
  allowed: boolean;
  write_allowed_by_admin: boolean;
  max_accounts: number;
  accounts: GoogleAccount[];
};

/** Message for the `?google_error=<code>` the OAuth callback redirects back with. */
export function googleErrorKey(code: string): I18nKey {
  const key = `settings.google.err.${code}`;
  return (hasKey(key) ? key : "settings.google.err.unknown") as I18nKey;
}

/** Starts the consent; `account` = e-mail to reconnect, empty = choose one at Google. */
export async function startGoogleConnect(account = ""): Promise<void> {
  const r = await api<{ url: string }>("POST", "/google/connect", { account });
  window.location.assign(r.url); // consent happens at Google; the gateway redirects back to "/"
}

export function GoogleSection() {
  const { t } = useT();
  const [st, setSt] = useState<GoogleStatus | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const refresh = useCallback(async () => {
    try {
      setSt(await api<GoogleStatus>("GET", "/google/status"));
      setError("");
    } catch (e) {
      setError(errorMessage(e));
    }
  }, []);
  useEffect(() => {
    void refresh();
  }, [refresh]);

  async function run(action: () => Promise<unknown>, done?: I18nKey) {
    setBusy(true);
    try {
      await action();
      if (done) toast(t(done));
      await refresh();
    } catch (e) {
      toast(errorMessage(e), "error");
    } finally {
      setBusy(false);
    }
  }

  const [confirm, confirmEl] = useConfirm();
  const disconnect = async (id: string, email: string) => {
    if (!(await confirm({ title: t("settings.google.disconnect"), message: t("settings.google.disconnectConfirm", { name: email }), confirmLabel: t("settings.google.disconnect") }))) return;
    await run(() => api("DELETE", `/google/accounts/${encodeURIComponent(id)}`), "settings.google.disconnected");
  };

  const usable = st?.allowed && st.enabled;
  return (
    <section className="settings-section">
      {confirmEl}
      <h3>{t("settings.google.title")}</h3>
      <p className="muted settings-help">{t("settings.google.help")}</p>
      <p className="muted settings-help">{t("settings.google.privacy")}</p>
      {error && <div className="banner">{error}</div>}
      {!st && !error && <Skeleton style={{ height: 34 }} />}
      {st && !st.allowed && <p className="muted">{t("settings.google.notAllowed")}</p>}
      {st && st.allowed && !st.enabled && <p className="muted">{t("settings.google.notEnabled")}</p>}
      {/* accounts stay listed (and removable) even when the group or the connector was switched off */}
      {st?.accounts.map((a) => (
        <div key={a.id} style={{ marginBottom: 16 }}>
          <p style={{ marginBottom: 4 }}>
            <strong>{a.email}</strong>{" "}
            {a.is_default && st.accounts.length > 1 && <Badge>{t("settings.google.default")}</Badge>}
          </p>
          <p className="muted settings-help">
            {a.state !== "ok"
              ? t("settings.google.expired")
              : a.missing.length > 0
                ? t("settings.google.missing", { scopes: a.missing.join(", ") })
                : st.write_allowed_by_admin
                  ? t("settings.google.canWrite")
                  : t("settings.google.readOnly")}
          </p>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            {usable && (a.state !== "ok" || a.missing.length > 0) && (
              <Button variant="primary" disabled={busy} onClick={() => void run(() => startGoogleConnect(a.email))}>
                {t("settings.google.reconnect")}
              </Button>
            )}
            {!a.is_default && (
              <Button variant="secondary" disabled={busy} onClick={() => void run(() => api("PUT", "/google/default", { id: a.id }))}>
                {t("settings.google.makeDefault")}
              </Button>
            )}
            <Button
              variant="destructive"
              disabled={busy}
              onClick={() => void disconnect(a.id, a.email)}
            >
              {t("settings.google.disconnect")}
            </Button>
          </div>
        </div>
      ))}
      {st && usable && (
        <>
          {st.accounts.length > 1 && <p className="muted settings-help">{t("settings.google.defaultHelp")}</p>}
          {st.accounts.length < st.max_accounts ? (
            <Button
              variant={st.accounts.length ? "secondary" : "primary"}
              loading={busy}
              onClick={() => void run(() => startGoogleConnect())}
            >
              {st.accounts.length ? t("settings.google.addAnother") : t("settings.google.connect")}
            </Button>
          ) : (
            <p className="muted">{t("settings.google.limit", { n: st.max_accounts })}</p>
          )}
        </>
      )}
    </section>
  );
}
