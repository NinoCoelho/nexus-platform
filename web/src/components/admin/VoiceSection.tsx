// Voz da organização: STT/TTS valem para todos os usuários (o gateway entrega
// ao worker como override). Campo vazio = o usuário decide em Configurações.

import { useEffect, useState } from "react";
import { api } from "../../api";
import { errorMessage, useT } from "../../i18n";
import { Button } from "../Button";
import { Skeleton } from "../ui";

interface VoiceCfg {
  transcription?: {
    mode?: "local" | "remote";
    model?: string;
    device?: "cpu" | "cuda" | "auto";
    remote?: { base_url?: string; api_key_env?: string; model?: string };
  };
  tts?: { enabled?: boolean; ack_model?: string; voices_dir?: string };
}

const WHISPER_SIZES = ["tiny", "base", "small", "medium", "large-v3"];

/** "" → ausente (o usuário decide); o PUT só envia o que o admin preencheu. */
const opt = (v: string): string | undefined => (v.trim() === "" ? undefined : v.trim());

export default function VoiceSection() {
  const { t } = useT();
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);
  const [mode, setMode] = useState("");
  const [model, setModel] = useState("");
  const [device, setDevice] = useState("");
  const [url, setUrl] = useState("");
  const [keyEnv, setKeyEnv] = useState("");
  const [remoteModel, setRemoteModel] = useState("");
  const [ttsEnabled, setTtsEnabled] = useState("");
  const [ackModel, setAckModel] = useState("");
  const [voicesDir, setVoicesDir] = useState("");

  useEffect(() => {
    api<VoiceCfg>("GET", "/admin/settings/voice")
      .then((c) => {
        setMode(c.transcription?.mode ?? "");
        setModel(c.transcription?.model ?? "");
        setDevice(c.transcription?.device ?? "");
        setUrl(c.transcription?.remote?.base_url ?? "");
        setKeyEnv(c.transcription?.remote?.api_key_env ?? "");
        setRemoteModel(c.transcription?.remote?.model ?? "");
        setTtsEnabled(c.tts?.enabled === undefined ? "" : c.tts.enabled ? "on" : "off");
        setAckModel(c.tts?.ack_model ?? "");
        setVoicesDir(c.tts?.voices_dir ?? "");
      })
      .catch((e) => setError(errorMessage(e)))
      .finally(() => setLoading(false));
  }, []);

  async function save() {
    setSaving(true);
    setError("");
    setSaved(false);
    try {
      const body = {
        transcription: {
          mode: opt(mode),
          model: opt(model),
          device: opt(device),
          remote: {
            base_url: opt(url),
            api_key_env: opt(keyEnv),
            model: opt(remoteModel),
          },
        },
        tts: {
          enabled: ttsEnabled === "" ? undefined : ttsEnabled === "on",
          ack_model: opt(ackModel),
          voices_dir: opt(voicesDir),
        },
      };
      await api("PUT", "/admin/settings/voice", body);
      setSaved(true);
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setSaving(false);
    }
  }

  if (loading) return <Skeleton />;

  return (
    <section className="settings-section">
      <h3>{t("org.voice.title")}</h3>
      <p className="settings-help">{t("org.voice.help")}</p>
      {error && <p className="settings-error" role="alert">{error}</p>}

      <h4>{t("org.voice.stt")}</h4>
      <label className="settings-field">
        <span>{t("org.voice.mode")}</span>
        <select value={mode} onChange={(e) => setMode(e.target.value)}>
          <option value="">{t("org.voice.ttsUnset")}</option>
          <option value="local">{t("org.voice.modeLocal")}</option>
          <option value="remote">{t("org.voice.modeRemote")}</option>
        </select>
      </label>
      <label className="settings-field">
        <span>{t("org.voice.model")}</span>
        <select value={model} onChange={(e) => setModel(e.target.value)}>
          <option value="">{t("org.voice.ttsUnset")}</option>
          {WHISPER_SIZES.map((s) => (
            <option key={s} value={s}>{s}</option>
          ))}
        </select>
      </label>
      <label className="settings-field">
        <span>{t("org.voice.device")}</span>
        <select value={device} onChange={(e) => setDevice(e.target.value)}>
          <option value="">{t("org.voice.ttsUnset")}</option>
          <option value="auto">auto</option>
          <option value="cpu">cpu</option>
          <option value="cuda">cuda</option>
        </select>
      </label>
      <label className="settings-field">
        <span>{t("org.voice.remoteUrl")}</span>
        <input value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://…/v1" />
      </label>
      <label className="settings-field">
        <span>{t("org.voice.remoteKeyEnv")}</span>
        <input value={keyEnv} onChange={(e) => setKeyEnv(e.target.value)} />
      </label>
      <label className="settings-field">
        <span>{t("org.voice.remoteModel")}</span>
        <input value={remoteModel} onChange={(e) => setRemoteModel(e.target.value)} />
      </label>

      <h4>{t("org.voice.tts")}</h4>
      <label className="settings-field">
        <span>{t("org.voice.ttsEnabled")}</span>
        <select value={ttsEnabled} onChange={(e) => setTtsEnabled(e.target.value)}>
          <option value="">{t("org.voice.ttsUnset")}</option>
          <option value="on">{t("org.voice.ttsOn")}</option>
          <option value="off">{t("org.voice.ttsOff")}</option>
        </select>
      </label>
      <label className="settings-field">
        <span>{t("org.voice.ackModel")}</span>
        <input value={ackModel} onChange={(e) => setAckModel(e.target.value)} />
      </label>
      <label className="settings-field">
        <span>{t("org.voice.voicesDir")}</span>
        <input value={voicesDir} onChange={(e) => setVoicesDir(e.target.value)} />
      </label>

      <Button variant="primary" onClick={() => void save()} disabled={saving}>
        {t("org.voice.save")}
      </Button>
      {saved && <span className="t-caption"> {t("org.voice.saved")}</span>}
    </section>
  );
}
