// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/** Recovery kit: generated once, downloaded, never kept by the server or the browser. */
import { useState } from "react";
import { api } from "../../api";
import { fmtDateTime, useT } from "../../i18n";
import { Button } from "../Button";
import { Dialog } from "../ui";
import { SettingsCard } from "../admin/settingsKit";
import { saveBlob } from "./backupApi";
import { PasswordDialog } from "./common";

export function RecoveryKitCard({ createdAt, onChanged }: { createdAt: string; onChanged: () => void }) {
  const { t } = useT();
  const [asking, setAsking] = useState(false);
  const [kit, setKit] = useState<{ filename: string; kit: string } | null>(null);
  const [downloaded, setDownloaded] = useState(false);
  const exists = Boolean(createdAt);

  return (
    <SettingsCard title={t("backup.kit.title")} help={t("backup.kit.help")}>
      <div className="wide bk-stack">
        <span className="bk-note">{exists ? t("backup.kit.createdAt", { date: fmtDateTime(createdAt) }) : t("backup.kit.none")}</span>
        <div>
          <Button size="compact" variant={exists ? "secondary" : "primary"} onClick={() => setAsking(true)}>
            {exists ? t("backup.kit.rotate") : t("backup.kit.generate")}
          </Button>
        </div>
      </div>
      {asking && (
        <PasswordDialog
          title={exists ? t("backup.kit.rotate") : t("backup.kit.generate")}
          message={exists ? t("backup.kit.rotateMsg") : t("backup.kit.warning")}
          confirmLabel={exists ? t("backup.kit.rotate") : t("backup.kit.generate")}
          destructive={exists}
          onClose={() => setAsking(false)}
          onSubmit={async (password) => {
            setKit(await api("POST", "/admin/backup/kit", { password, rotate: exists }));
            setDownloaded(false);
            onChanged();
          }}
        />
      )}
      <Dialog
        open={kit !== null}
        dismissible={false}
        title={t("backup.kit.ready")}
        onClose={() => setKit(null)}
        actions={
          <>
            <Button variant="ghost" disabled={!downloaded} onClick={() => setKit(null)}>{t("common.close")}</Button>
            <Button
              variant="primary"
              onClick={() => {
                if (!kit) return;
                saveBlob(new Blob([kit.kit], { type: "text/plain" }), kit.filename);
                setDownloaded(true);
              }}
            >
              {t("backup.kit.download")}
            </Button>
          </>
        }
      >
        <div className="bk-box bk-warn" role="alert">{t("backup.kit.warning")}</div>
      </Dialog>
    </SettingsCard>
  );
}
