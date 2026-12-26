// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { hasKey, fmtDateTime, useT, type I18nKey } from "../i18n";
import type { HealthNotice } from "../m365Health.ts";
import { OPEN_SETTINGS_EVENT } from "../settingsEvent";
import { Button } from "./Button";

/** Why a Microsoft 365 trigger is not running. `inSettings`: already there, no shortcut needed. */
export function M365Notices({ notices, label, inSettings }: { notices: HealthNotice[]; label?: string; inSettings?: boolean }) {
  const { t } = useT();
  if (!notices.length) return null;
  return (
    <div className="banner m365-notices" role="status">
      {notices.map((n) => {
        const key = `settings.m365.health.${n.key}`;
        return (
          <p key={n.key}>
            {label && <><strong>{label}</strong>: </>}
            {t((hasKey(key) ? key : "settings.m365.health.failed") as I18nKey)}
            {n.at && <small> ({fmtDateTime(n.at)})</small>}
          </p>
        );
      })}
      {!inSettings && notices.some((n) => n.settings) && (
        <Button size="compact" onClick={() => window.dispatchEvent(new Event(OPEN_SETTINGS_EVENT))}>{t("workflows.ed.lib.connect")}</Button>
      )}
    </div>
  );
}
