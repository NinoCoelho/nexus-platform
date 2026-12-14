// Comportamento do agente (config.agent). O modelo padrão é gerido pelo admin.

import { useEffect, useState } from "react";

import { SectionFrame, Toggle, useEngineConfig } from "../common";

interface NumField { key: string; label: string; help: string; min: number; max: number; step?: number }

const FIELDS: NumField[] = [
  { key: "max_iterations", label: "Iterações máximas", help: "Limite de passos (chamadas de ferramenta) por turno.", min: 1, max: 200 },
  { key: "auto_compact_threshold_pct", label: "Compactar contexto em (%)", help: "Resume a conversa quando a janela de contexto atinge essa porcentagem.", min: 20, max: 100 },
  { key: "auto_continue_max", label: "Continuações automáticas", help: "Retomadas silenciosas quando a resposta é cortada pelo limite de saída. 0 desativa.", min: 0, max: 10 },
  { key: "empty_retry_max", label: "Novas tentativas se vazio", help: "Tentativas quando o modelo termina sem produzir saída.", min: 0, max: 5 },
  { key: "temperature", label: "Temperatura", help: "0 mantém chamadas de ferramenta determinísticas.", min: 0, max: 2, step: 0.1 },
];

export function AgentSection() {
  const { cfg, error, saved, patch } = useEngineConfig();
  const [draft, setDraft] = useState<Record<string, string>>({});

  useEffect(() => {
    if (!cfg) return;
    setDraft(Object.fromEntries(FIELDS.map((f) => [f.key, String(cfg.agent[f.key] ?? "")])));
  }, [cfg]);

  if (!cfg) return <SectionFrame title="Agente" error={error}>{!error && <p className="muted">carregando…</p>}</SectionFrame>;

  function commit(f: NumField) {
    const n = Number(draft[f.key]);
    if (draft[f.key] === "" || Number.isNaN(n)) {
      setDraft({ ...draft, [f.key]: String(cfg!.agent[f.key] ?? "") });
      return;
    }
    const v = Math.min(f.max, Math.max(f.min, n));
    setDraft({ ...draft, [f.key]: String(v) });
    if (v !== cfg!.agent[f.key]) void patch({ agent: { [f.key]: v } });
  }

  return (
    <SectionFrame title="Agente" help="Ajustes do comportamento do seu agente. Valem para as próximas mensagens." error={error} saved={saved}>
      {FIELDS.map((f) => (
        <label key={f.key} className="set-row">
          <span className="set-row-text">
            <span className="set-row-label">{f.label}</span>
            <span className="set-row-help">{f.help}</span>
          </span>
          <input
            type="number"
            min={f.min}
            max={f.max}
            step={f.step ?? 1}
            value={draft[f.key] ?? ""}
            onChange={(e) => setDraft({ ...draft, [f.key]: e.target.value })}
            onBlur={() => commit(f)}
          />
        </label>
      ))}
      <Toggle
        label="Cache de prompt"
        help="Reaproveita o prefixo do prompt entre turnos, quando o provedor suporta."
        checked={cfg.agent.prompt_cache !== false}
        onChange={(v) => void patch({ agent: { prompt_cache: v } })}
      />
      <Toggle
        label="Recordar histórico"
        help="Permite ao agente consultar conversas anteriores."
        checked={cfg.agent.history_recall !== false}
        onChange={(v) => void patch({ agent: { history_recall: v } })}
      />
    </SectionFrame>
  );
}
