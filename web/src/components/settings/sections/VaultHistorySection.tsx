// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Histórico do vault (git local opt-in): ativar/desativar e status.

import { useEffect, useState } from "react";

import { api } from "../../../api";
import { errorMessage, useT } from "../../../i18n";
import { Button } from "../../Button";
import { SectionFrame } from "../common";

interface HistoryStatus {
  enabled: boolean;
  repo_exists: boolean;
  git_available: boolean;
  commit_count: number;
  last_commit: { sha: string; timestamp: string | number; message: string } | null;
}

export function VaultHistorySection() {
  const { t } = useT();
  const [st, setSt] = useState<HistoryStatus | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api<HistoryStatus>("GET", "/api/vault/history/status").then(setSt).catch((e) => setError(errorMessage(e)));
  }, []);

  async function toggle() {
    if (!st) return;
    setBusy(true);
    setError("");
    try {
      await api("POST", `/api/vault/history/${st.enabled ? "disable" : "enable"}`);
      setSt(await api<HistoryStatus>("GET", "/api/vault/history/status"));
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <SectionFrame
      title={t("settings.vaultHistory.title")}
      help={t("settings.vaultHistory.help")}
      error={error}
    >
      {st && (
        <>
          {!st.git_available && <div className="banner">{t("settings.vaultHistory.noGit")}</div>}
          <dl className="set-kv">
            <dt>{t("settings.vaultHistory.state")}</dt><dd>{st.enabled ? t("settings.vaultHistory.on") : t("settings.vaultHistory.off")}</dd>
            <dt>{t("settings.vaultHistory.versions")}</dt><dd>{st.commit_count}</dd>
            {st.last_commit && (<><dt>{t("settings.vaultHistory.last")}</dt><dd>{st.last_commit.message}</dd></>)}
          </dl>
          <div className="set-actions">
            <Button variant={st.enabled ? "secondary" : "primary"} size="compact" onClick={() => void toggle()} disabled={busy || !st.git_available}>
              {st.enabled ? t("settings.vaultHistory.disable") : t("settings.vaultHistory.enable")}
            </Button>
          </div>
        </>
      )}
      {!st && !error && <p className="muted">{t("settings.loading")}</p>}
    </SectionFrame>
  );
}
