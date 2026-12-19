// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Preferências de notificação deste navegador + permissão do sistema.

import { useState } from "react";

import { useT, type I18nKey } from "../../../i18n";
import { Button } from "../../Button";
import { SectionFrame, Toggle } from "../common";
import { getNotifPrefs, setNotifPrefs, type NotifPrefs } from "../prefs";

const PERM_KEY: Record<string, I18nKey> = {
  granted: "settings.notif.perm.granted",
  denied: "settings.notif.perm.denied",
  default: "settings.notif.perm.default",
};

export function NotificationsSection() {
  const { t } = useT();
  const [prefs, setPrefs] = useState<NotifPrefs>(getNotifPrefs);
  const supported = typeof Notification !== "undefined";
  const [perm, setPerm] = useState<string>(supported ? Notification.permission : "unsupported");

  function update(p: NotifPrefs) {
    setPrefs(p);
    setNotifPrefs(p);
  }

  return (
    <SectionFrame
      title={t("settings.notif.title")}
      help={t("settings.notif.help")}
    >
      <Toggle
        label={t("settings.notif.desktop")}
        help={t("settings.notif.desktopHelp")}
        checked={prefs.desktop}
        onChange={(v) => update({ ...prefs, desktop: v })}
      />
      <Toggle label={t("settings.notif.sound")} checked={prefs.sound} onChange={(v) => update({ ...prefs, sound: v })} />
      <p className="muted settings-help" style={{ marginTop: "var(--space-3)" }}>
        {t("settings.notif.permission")}: <strong>{supported ? (PERM_KEY[perm] ? t(PERM_KEY[perm]) : perm) : t("settings.notif.unsupported")}</strong>
      </p>
      {supported && perm === "default" && (
        <div className="set-actions">
          <Button size="compact" onClick={() => void Notification.requestPermission().then(setPerm)}>
            {t("settings.notif.allow")}
          </Button>
        </div>
      )}
    </SectionFrame>
  );
}
