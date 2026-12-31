// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useEffect, useState } from "react";
import { ShieldAlert } from "lucide-react";
import { useT } from "../../i18n";

/** Notice while "yes to all" is on in this conversation, with a way out. */
export function GrantChip({ until, onRevoke }: { until: number; onRevoke: () => void }) {
  const { t } = useT();
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    setNow(Date.now());
    if (!until) return;
    const timer = setInterval(() => setNow(Date.now()), 15_000);
    return () => clearInterval(timer);
  }, [until]);

  if (until <= now) return null;
  return (
    <div className="hitl-chip" role="status">
      <ShieldAlert size={14} />
      <span>{t("chat.hitl.grant", { n: Math.ceil((until - now) / 60_000) })}</span>
      <button className="linkish" onClick={onRevoke}>{t("chat.hitl.revoke")}</button>
    </div>
  );
}
