// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// About: platform version and your worker's engine version.

import { isStandalone } from "../../../edition";
import { useEffect, useState } from "react";

import { api } from "../../../api";
import { useT } from "../../../i18n";
import { SectionFrame } from "../common";

interface Me { email: string; role: string; plan: string | null }

export function AboutSection() {
  const { t } = useT();
  const [me, setMe] = useState<Me | null>(null);
  const [check, setCheck] = useState<{ current: string; latest: string; update_available: boolean } | null>(null);

  useEffect(() => {
    api<Me>("GET", "/auth/me").then(setMe).catch(() => {});
    api<{ current: string; latest: string; update_available: boolean }>("GET", "/api/update/check")
      .then(setCheck).catch(() => {});
  }, []);

  return (
    <SectionFrame
      title={t("settings.about.title")}
      help={t("settings.about.help")}
    >
      <dl className="set-kv">
        <dt>{t("settings.about.product")}</dt><dd>{isStandalone() ? "Nexus" : "Nexus Platform"}</dd>
        {check && (<><dt>{t("settings.about.engine")}</dt><dd>{check.current}</dd></>)}
        {check?.update_available && (<><dt>{t("settings.about.latest")}</dt><dd>{check.latest}</dd></>)}
        {!isStandalone() && me?.email && (<><dt>{t("settings.about.account")}</dt><dd>{me.email}</dd></>)}
        {!isStandalone() && me && (<><dt>{t("settings.about.role")}</dt><dd>{me.role}</dd></>)}
        {!isStandalone() && me?.plan && (<><dt>{t("settings.about.plan")}</dt><dd>{me.plan}</dd></>)}
      </dl>
    </SectionFrame>
  );
}
