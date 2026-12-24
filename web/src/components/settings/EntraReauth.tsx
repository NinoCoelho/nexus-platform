// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// "Confirm with Entra ID" in the pairing dialogs, above the password (same order as the login screen).

import { useT } from "../../i18n";
import { Button } from "../Button";

export function EntraReauth({ label, waiting, onClick }: { label: string | null; waiting: boolean; onClick: () => void }) {
  const { t } = useT();
  if (label === null) return null;
  return (
    <>
      <Button variant="primary" type="button" onClick={onClick}>
        {label || t("settings.ext.reauthEntra", { provider: "Entra ID" })}
      </Button>
      {waiting && <p className="muted settings-help" role="status">{t("settings.ext.reauthWaiting")}</p>}
      <p className="muted settings-help">{t("settings.ext.reauthOr")}</p>
    </>
  );
}
