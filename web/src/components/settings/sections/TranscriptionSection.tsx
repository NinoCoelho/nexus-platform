// Voz: transcrição (ditado) e respostas faladas (config.transcription / config.tts).
// Modo "local" roda faster-whisper no worker; "remote" usa API compatível com OpenAI.

import { useEffect, useState } from "react";

import { useT } from "../../../i18n";
import { Button } from "../../Button";
import { SectionFrame, Segmented, Toggle, useEngineConfig } from "../common";

const SIZES = ["tiny", "base", "small", "medium", "large-v3"];

export function TranscriptionSection() {
  const { t } = useT();
  const { cfg, error, saved, patch } = useEngineConfig();
  const [lang, setLang] = useState("");
  const [remote, setRemote] = useState({ base_url: "", api_key_env: "", model: "" });

  useEffect(() => {
    if (!cfg) return;
    setLang(cfg.transcription.language);
    setRemote(cfg.transcription.remote);
  }, [cfg]);

  if (!cfg) return <SectionFrame title={t("settings.voice.title")} error={error}>{!error && <p className="muted">{t("settings.loading")}</p>}</SectionFrame>;
  const tr = cfg.transcription;
  const tp = (x: Record<string, unknown>) => void patch({ transcription: x });

  return (
    <SectionFrame
      title={t("settings.voice.title")}
      help={t("settings.voice.help")}
      error={error}
      saved={saved}
    >
      <Segmented<"local" | "remote">
        label={t("settings.voice.transcription")}
        value={tr.mode}
        options={[{ id: "local", label: t("settings.voice.local") }, { id: "remote", label: t("settings.voice.remote") }]}
        onChange={(v) => tp({ mode: v })}
      />
      {tr.mode === "local" ? (
        <>
          <label className="set-row">
            <span className="set-row-text"><span className="set-row-label">{t("settings.voice.whisper")}</span></span>
            <select value={tr.model} onChange={(e) => tp({ model: e.target.value })}>
              {(SIZES.includes(tr.model) ? SIZES : [...SIZES, tr.model]).map((m) => <option key={m} value={m}>{m}</option>)}
            </select>
          </label>
          <label className="set-row">
            <span className="set-row-text"><span className="set-row-label">{t("settings.voice.device")}</span></span>
            <select value={tr.device} onChange={(e) => tp({ device: e.target.value })}>
              {["auto", "cpu", "cuda"].map((d) => <option key={d} value={d}>{d}</option>)}
            </select>
          </label>
        </>
      ) : (
        <div className="settings-form" style={{ gridTemplateColumns: "1fr 1fr" }}>
          <label className="settings-field"><span>{t("settings.voice.baseUrl")}</span>
            <input value={remote.base_url} onChange={(e) => setRemote({ ...remote, base_url: e.target.value })} placeholder="https://api.openai.com/v1" />
          </label>
          <label className="settings-field"><span>{t("settings.voice.model")}</span>
            <input value={remote.model} onChange={(e) => setRemote({ ...remote, model: e.target.value })} />
          </label>
          <label className="settings-field"><span>{t("settings.voice.keyEnv")}</span>
            <input value={remote.api_key_env} onChange={(e) => setRemote({ ...remote, api_key_env: e.target.value })} />
          </label>
          <Button variant="primary" size="compact" onClick={() => tp({ remote })}>{t("settings.voice.saveRemote")}</Button>
        </div>
      )}
      <label className="set-row">
        <span className="set-row-text">
          <span className="set-row-label">{t("settings.voice.language")}</span>
          <span className="set-row-help">{t("settings.voice.languageHelp")}</span>
        </span>
        <input
          type="text"
          value={lang}
          maxLength={5}
          onChange={(e) => setLang(e.target.value)}
          onBlur={() => lang !== tr.language && tp({ language: lang.trim() })}
        />
      </label>
      <Toggle
        label={t("settings.voice.tts")}
        help={t("settings.voice.ttsHelp")}
        checked={cfg.tts.enabled}
        onChange={(v) => void patch({ tts: { enabled: v } })}
      />
      <Toggle
        label={t("settings.voice.ack")}
        checked={cfg.tts.ack_enabled}
        onChange={(v) => void patch({ tts: { ack_enabled: v } })}
        disabled={!cfg.tts.enabled}
      />
    </SectionFrame>
  );
}
