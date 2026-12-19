// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useEffect, useState } from "react";
import { api } from "../../api";
import { featureAllowed, type EngineConfig } from "../settings/common";

/** Flag `can_dashboards` do grupo (mesma regra do menu Dashboards em App.tsx). */
export function useDashboardsAllowed(): boolean {
  const [allowed, setAllowed] = useState(false);
  useEffect(() => {
    let off = false;
    api<EngineConfig>("GET", "/api/config")
      .then((c) => { if (!off) setAllowed(featureAllowed(c, "can_dashboards")); })
      .catch(() => { if (!off) setAllowed(false); });
    return () => { off = true; };
  }, []);
  return allowed;
}
