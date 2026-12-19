// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Voice (user preferences): dictation language and spoken replies.
// The infrastructure (Whisper/remote STT/ack model) belongs to Administration → Voice.

import { useEffect, useState } from "react";

import { useT } from "../../../i18n";
import { SectionFrame, Toggle, featureAllowed, useEngineConfig } from "../common";

export function TranscriptionSection() {
  const { t } = useT();
  const { cfg, error, saved, patch } = useEngineConfig();
  const [lang, setLang] = useState("");

  useEffect(() => {
    if (cfg) setLang(cfg.transcription.language);
  }, [cfg]);

  if (!cfg) return <SectionFrame title={t("settings.voice.title")} error={error}>{!error && <p className="muted">{t("settings.loading")}</p>}</SectionFrame>;
  if (!featureAllowed(cfg, "can_voice")) {
    return (
      <SectionFrame title={t("settings.voice.title")} error={error}>
        <p className="muted">{t("settings.voice.blocked")}</p>
      </SectionFrame>
    );
  }
  const tr = cfg.transcription;
  const locked = cfg.host?.locked ?? {};
  const langLocked = locked.transcription?.includes("language") ?? false;
  const ttsLocked = locked.tts?.includes("enabled") ?? false;
  const ackLocked = locked.tts?.includes("ack_enabled") ?? false;
  const managed = langLocked && ttsLocked && ackLocked; // voz 100% do admin (gateway)

  // Mode, Whisper, device and remote STT belong to the organization (Administration → Voice).
  return (
    <SectionFrame
      title={t("settings.voice.title")}
      help={t("settings.voice.help")}
      error={error}
      saved={saved}
    >
      {managed && <p className="muted settings-help">{t("settings.voice.managedByAdmin")}</p>}
      <label className="set-row">
        <span className="set-row-text">
          <span className="set-row-label">{t("settings.voice.language")}</span>
          <span className="set-row-help">{t("settings.voice.languageHelp")}</span>
        </span>
        <input
          type="text"
          value={lang}
          maxLength={5}
          disabled={langLocked}
          onChange={(e) => setLang(e.target.value)}
          onBlur={() => lang !== tr.language && void patch({ transcription: { language: lang.trim() } })}
        />
      </label>
      <Toggle
        label={t("settings.voice.tts")}
        help={ttsLocked ? t("settings.voice.managedByAdmin") : t("settings.voice.ttsHelp")}
        checked={cfg.tts.enabled}
        disabled={ttsLocked}
        onChange={(v) => void patch({ tts: { enabled: v } })}
      />
      <Toggle
        label={t("settings.voice.ack")}
        checked={cfg.tts.ack_enabled}
        help={ackLocked ? t("settings.voice.managedByAdmin") : undefined}
        onChange={(v) => void patch({ tts: { ack_enabled: v } })}
        disabled={!cfg.tts.enabled || ackLocked}
      />
    </SectionFrame>
  );
}
