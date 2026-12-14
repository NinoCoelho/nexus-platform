// Busca na web do agente (config.search). Provedores com chave são lidos
// de variáveis de ambiente do worker — aqui só se liga/desliga e se vê o estado.

import { SectionFrame, Toggle, useEngineConfig } from "../common";

export function SearchSection() {
  const { cfg, error, saved, patch } = useEngineConfig();
  const s = cfg?.search;
  return (
    <SectionFrame
      title="Busca"
      help="Busca na web usada pelo agente. Provedores que exigem chave só ficam prontos quando a variável de ambiente correspondente está definida."
      error={error}
      saved={saved}
    >
      {!s ? (
        !error && <p className="muted">carregando…</p>
      ) : (
        <>
          <Toggle
            label="Busca na web ativa"
            checked={s.enabled}
            onChange={(v) => void patch({ search: { enabled: v } })}
          />
          <div className="cred-list">
            {s.providers.map((p, i) => (
              <div key={`${p.type}-${i}`} className="cred-item">
                <span className="cred-name">{p.type}</span>
                <span className="cred-kind">{p.key_env || "sem chave"}</span>
                <span className="cred-kind">{p.timeout}s</span>
                <span className={`set-pill ${p.ready ? "ok" : ""}`}>{p.ready ? "PRONTO" : "SEM CHAVE"}</span>
              </div>
            ))}
            {s.providers.length === 0 && <p className="muted">nenhum provedor configurado</p>}
          </div>
          <p className="muted settings-help" style={{ marginTop: "var(--space-3)" }}>
            Estratégia: <code>{s.strategy}</code>
          </p>
        </>
      )}
    </SectionFrame>
  );
}
