// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// "Terminal on the server" section: /workspace usage/quota and the "Clear workspace" button.
//
// Self-contained (same pattern as the other sections): fetches on mount. If the user
// plan does not allow the terminal on the server (`enabled: false`), it only informs.

import { useCallback, useEffect, useState } from "react";

import { api } from "../../../api";
import { errorMessage, useT } from "../../../i18n";
import { Button } from "../../Button";
import { ConfirmDialog, toast } from "../../ui";

type Usage = { enabled: boolean; used_mb: number; quota_mb: number };

export function TerminalWorkspaceSection() {
  const { t } = useT();
  const [usage, setUsage] = useState<Usage | null>(null);
  const [error, setError] = useState("");
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      setUsage(await api<Usage>("GET", "/api/terminal/workspace"));
    } catch (e) {
      setError(errorMessage(e));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function clear() {
    setBusy(true);
    try {
      await api("POST", "/api/terminal/workspace/clear");
      toast(t("settings.terminal.cleared"), "success");
      await load();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
      setConfirming(false);
    }
  }

  return (
    <>
      {error && <div className="banner">{error}</div>}
      <section className="settings-section">
        <h3>{t("settings.terminal.title")}</h3>
        {usage && !usage.enabled && (
          <p className="muted settings-help">{t("settings.terminal.disabled")}</p>
        )}
        {usage?.enabled && (
          <>
            <p className="muted settings-help">
              {t("settings.terminal.help")}{" "}
              {t("settings.terminal.usage")}: <strong>{usage.used_mb} MB</strong>{" "}
              {usage.quota_mb > 0 ? t("settings.terminal.ofQuota", { quota: usage.quota_mb }) : t("settings.terminal.noQuota")}.{" "}
              {t("settings.terminal.quotaHelp")}
            </p>
            <Button variant="destructive" onClick={() => setConfirming(true)} disabled={busy}>
              {t("settings.terminal.clear")}
            </Button>
          </>
        )}
      </section>
      <ConfirmDialog
        open={confirming}
        title={t("settings.terminal.clearTitle")}
        message={t("settings.terminal.clearMsg")}
        confirmLabel={t("settings.terminal.clearConfirm")}
        destructive
        onConfirm={() => void clear()}
        onClose={() => setConfirming(false)}
      />
    </>
  );
}
