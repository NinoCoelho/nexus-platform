// Voz: transcrição (ditado) e respostas faladas (config.transcription / config.tts).
// Modo "local" roda faster-whisper no worker; "remote" usa API compatível com OpenAI.

import { useEffect, useState } from "react";

import { Button } from "../../Button";
import { SectionFrame, Segmented, Toggle, useEngineConfig } from "../common";

const SIZES = ["tiny", "base", "small", "medium", "large-v3"];

export function TranscriptionSection() {
  const { cfg, error, saved, patch } = useEngineConfig();
  const [lang, setLang] = useState("");
  const [remote, setRemote] = useState({ base_url: "", api_key_env: "", model: "" });

  useEffect(() => {
    if (!cfg) return;
    setLang(cfg.transcription.language);
    setRemote(cfg.transcription.remote);
  }, [cfg]);

  if (!cfg) return <SectionFrame title="Voz" error={error}>{!error && <p className="muted">carregando…</p>}</SectionFrame>;
  const t = cfg.transcription;
  const tp = (x: Record<string, unknown>) => void patch({ transcription: x });

  return (
    <SectionFrame
      title="Voz"
      help="Transcrição de áudio enviado ao chat e respostas faladas."
      error={error}
      saved={saved}
    >
      <Segmented<"local" | "remote">
        label="Transcrição"
        value={t.mode}
        options={[{ id: "local", label: "Local" }, { id: "remote", label: "Remota" }]}
        onChange={(v) => tp({ mode: v })}
      />
      {t.mode === "local" ? (
        <>
          <label className="set-row">
            <span className="set-row-text"><span className="set-row-label">Modelo Whisper</span></span>
            <select value={t.model} onChange={(e) => tp({ model: e.target.value })}>
              {(SIZES.includes(t.model) ? SIZES : [...SIZES, t.model]).map((m) => <option key={m} value={m}>{m}</option>)}
            </select>
          </label>
          <label className="set-row">
            <span className="set-row-text"><span className="set-row-label">Dispositivo</span></span>
            <select value={t.device} onChange={(e) => tp({ device: e.target.value })}>
              {["auto", "cpu", "cuda"].map((d) => <option key={d} value={d}>{d}</option>)}
            </select>
          </label>
        </>
      ) : (
        <div className="settings-form" style={{ gridTemplateColumns: "1fr 1fr" }}>
          <label className="settings-field"><span>URL base</span>
            <input value={remote.base_url} onChange={(e) => setRemote({ ...remote, base_url: e.target.value })} placeholder="https://api.openai.com/v1" />
          </label>
          <label className="settings-field"><span>Modelo</span>
            <input value={remote.model} onChange={(e) => setRemote({ ...remote, model: e.target.value })} />
          </label>
          <label className="settings-field"><span>Variável da chave (env)</span>
            <input value={remote.api_key_env} onChange={(e) => setRemote({ ...remote, api_key_env: e.target.value })} />
          </label>
          <Button variant="primary" size="compact" onClick={() => tp({ remote })}>Salvar remoto</Button>
        </div>
      )}
      <label className="set-row">
        <span className="set-row-text">
          <span className="set-row-label">Idioma</span>
          <span className="set-row-help">Código de 2 letras (ex.: pt). Vazio detecta automaticamente.</span>
        </span>
        <input
          type="text"
          value={lang}
          maxLength={5}
          onChange={(e) => setLang(e.target.value)}
          onBlur={() => lang !== t.language && tp({ language: lang.trim() })}
        />
      </label>
      <Toggle
        label="Respostas faladas"
        help="Sintetiza voz para as respostas do agente."
        checked={cfg.tts.enabled}
        onChange={(v) => void patch({ tts: { enabled: v } })}
      />
      <Toggle
        label="Avisos falados de início e fim"
        checked={cfg.tts.ack_enabled}
        onChange={(v) => void patch({ tts: { ack_enabled: v } })}
        disabled={!cfg.tts.enabled}
      />
    </SectionFrame>
  );
}
