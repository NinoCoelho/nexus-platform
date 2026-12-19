// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useEffect, useState } from "react";
import type { Paused } from "./useChatStream";
import { useT } from "../../i18n";

/** Turno pausado por cooldown do provedor: contagem regressiva + "Retomar". */
export function PausedBanner({ paused, onResume }: { paused: Paused; onResume: () => void }) {
  const { t } = useT();
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const iv = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(iv);
  }, []);
  const remaining = Math.max(0, Math.ceil((paused.retryAt - now) / 1000));
  return (
    <div className="banner">
      {remaining > 0 ? t("chat.paused.wait", { n: remaining }) : t("chat.paused.ready")}
      <button className="banner-btn" onClick={onResume} disabled={remaining > 0}>{t("chat.paused.resume")}</button>
    </div>
  );
}
