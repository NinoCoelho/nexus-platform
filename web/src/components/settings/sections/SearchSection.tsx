// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Busca na web do agente (config.search). Provedores com chave são lidos
// de variáveis de ambiente do worker — aqui só se liga/desliga e se vê o estado.

import { useT } from "../../../i18n";
import { SectionFrame, Toggle, useEngineConfig } from "../common";

export function SearchSection() {
  const { t } = useT();
  const { cfg, error, saved, patch } = useEngineConfig();
  const s = cfg?.search;
  return (
    <SectionFrame
      title={t("settings.search.title")}
      help={t("settings.search.help")}
      error={error}
      saved={saved}
    >
      {!s ? (
        !error && <p className="muted">{t("settings.loading")}</p>
      ) : (
        <>
          <Toggle
            label={t("settings.search.enabled")}
            checked={s.enabled}
            disabled={cfg?.host?.locked?.search?.includes("enabled") ?? false}
            onChange={(v) => void patch({ search: { enabled: v } })}
          />
          <div className="cred-list">
            {s.providers.map((p, i) => (
              <div key={`${p.type}-${i}`} className="cred-item">
                <span className="cred-name">{p.type}</span>
                <span className="cred-kind">{p.key_env || t("settings.search.noKey")}</span>
                <span className="cred-kind">{p.timeout}s</span>
                <span className={`set-pill ${p.ready ? "ok" : ""}`}>{p.ready ? t("settings.search.ready") : t("settings.search.missingKey")}</span>
              </div>
            ))}
            {s.providers.length === 0 && <p className="muted">{t("settings.search.noProviders")}</p>}
          </div>
          <p className="muted settings-help" style={{ marginTop: "var(--space-3)" }}>
            {t("settings.search.strategy")}: <code>{s.strategy}</code>
          </p>
        </>
      )}
    </SectionFrame>
  );
}
