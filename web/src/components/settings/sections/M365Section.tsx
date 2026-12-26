// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// "Microsoft 365" settings section: each user connects their own Microsoft account
// (OAuth is done by the gateway; tokens never reach the browser or the agent worker).

import { useCallback, useEffect, useState } from "react";

import { api } from "../../../api";
import { errorMessage, hasKey, useT, type I18nKey } from "../../../i18n";
import { connectionNotice, triggerNotices, type M365Health } from "../../../m365Health.ts";
import { Button } from "../../Button";
import { M365Notices } from "../../M365Notices";
import { Skeleton, toast } from "../../ui";

type M365Status = M365Health & {
  upn: string;
  can_write: boolean;
  write_allowed_by_admin: boolean;
};

/** Message for the `?m365_error=<code>` the OAuth callback redirects back with. */
export function m365ErrorKey(code: string): I18nKey {
  const key = `settings.m365.err.${code}`;
  return (hasKey(key) ? key : "settings.m365.err.unknown") as I18nKey;
}

export function M365Section() {
  const { t } = useT();
  const [st, setSt] = useState<M365Status | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const refresh = useCallback(async () => {
    try {
      setSt(await api<M365Status>("GET", "/m365/status"));
      setError("");
    } catch (e) {
      setError(errorMessage(e));
    }
  }, []);
  useEffect(() => {
    void refresh();
  }, [refresh]);

  async function connect() {
    setBusy(true);
    try {
      const r = await api<{ url: string }>("POST", "/m365/connect");
      window.location.assign(r.url); // consent happens at Microsoft; the gateway redirects back to "/"
    } catch (e) {
      toast(errorMessage(e), "error");
      setBusy(false);
    }
  }

  async function disconnect() {
    setBusy(true);
    try {
      await api("DELETE", "/m365/connect");
      toast(t("settings.m365.disconnected"));
      await refresh();
    } catch (e) {
      toast(errorMessage(e), "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="settings-section">
      <h3>{t("settings.m365.title")}</h3>
      <p className="muted settings-help">{t("settings.m365.help")}</p>
      {error && <div className="banner">{error}</div>}
      {!st && !error && <Skeleton style={{ height: 34 }} />}
      {st && !st.allowed && <p className="muted">{t("settings.m365.notAllowed")}</p>}
      {st && st.allowed && !st.enabled && <p className="muted">{t("settings.m365.notEnabled")}</p>}
      {st && st.allowed && st.enabled && (
        <>
          <p>
            <strong>
              {st.connected
                ? st.upn
                  ? t("settings.m365.connected", { upn: st.upn })
                  : t("settings.m365.connectedNoUpn")
                : t("settings.m365.notConnected")}
            </strong>
          </p>
          {st.expired_at && <M365Notices inSettings notices={[connectionNotice(st)!]} />}
          {st.connected && st.triggers_rejected && <M365Notices inSettings notices={[{ key: "rejected" }]} />}
          {st.connected && (st.triggers ?? []).map((tr, i) => <M365Notices key={i} inSettings label={tr.event} notices={triggerNotices(tr)} />)}
          {st.connected && (
            <p className="muted settings-help">
              {st.can_write ? t("settings.m365.canWrite") : t("settings.m365.readOnly")}
              {st.write_allowed_by_admin && !st.can_write && <> {t("settings.m365.needsReconnect")}</>}
            </p>
          )}
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            <Button
              variant={st.connected && !(st.write_allowed_by_admin && !st.can_write) ? "secondary" : "primary"}
              loading={busy}
              onClick={() => void connect()}
            >
              {st.connected ? t("settings.m365.reconnect") : t("settings.m365.connect")}
            </Button>
            {st.connected && (
              <Button variant="destructive" disabled={busy} onClick={() => void disconnect()}>
                {t("settings.m365.disconnect")}
              </Button>
            )}
          </div>
        </>
      )}
    </section>
  );
}
