// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Organization voice: only the admin configures it (STT/TTS apply to everyone). Empty
// field = system default — the user does NOT decide. Who can use voice is
// defined per group (Groups › Features › Voice, permission `can_voice`).

import { useEffect, useState } from "react";
import { api } from "../../api";
import { errorMessage, useT } from "../../i18n";
import { Skeleton } from "../ui";
import { Field, SaveBar, SettingsCard, TriField, useDirtyForm } from "./settingsKit";

interface VoiceCfg {
  transcription?: {
    mode?: "local" | "remote";
    model?: string;
    language?: string;
    device?: "cpu" | "cuda" | "auto";
    remote?: { base_url?: string; api_key_env?: string; model?: string };
  };
  tts?: { enabled?: boolean; ack_enabled?: boolean; ack_model?: string; voices_dir?: string };
}

const WHISPER_SIZES = ["tiny", "base", "small", "medium", "large-v3"];

interface Form {
  mode: string; model: string; language: string; device: string;
  url: string; keyEnv: string; remoteModel: string;
  ttsEnabled: string; ackEnabled: string; ackModel: string; voicesDir: string;
}
const EMPTY: Form = {
  mode: "", model: "", language: "", device: "", url: "", keyEnv: "", remoteModel: "",
  ttsEnabled: "", ackEnabled: "", ackModel: "", voicesDir: "",
};

/** "" → absent (system default); the PUT only sends what the admin filled in. */
const opt = (v: string): string | undefined => (v.trim() === "" ? undefined : v.trim());
const tri = (v: boolean | undefined) => (v === undefined ? "" : v ? "on" : "off");
const fromTri = (v: string) => (v === "" ? undefined : v === "on");

export default function VoiceSection() {
  const { t } = useT();
  const { value: f, setValue: setF, dirty, load, discard, commit } = useDirtyForm<Form>(EMPTY);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    api<VoiceCfg>("GET", "/admin/settings/voice")
      .then((c) => load({
        mode: c.transcription?.mode ?? "",
        model: c.transcription?.model ?? "",
        language: c.transcription?.language ?? "",
        device: c.transcription?.device ?? "",
        url: c.transcription?.remote?.base_url ?? "",
        keyEnv: c.transcription?.remote?.api_key_env ?? "",
        remoteModel: c.transcription?.remote?.model ?? "",
        ttsEnabled: tri(c.tts?.enabled),
        ackEnabled: tri(c.tts?.ack_enabled),
        ackModel: c.tts?.ack_model ?? "",
        voicesDir: c.tts?.voices_dir ?? "",
      }))
      .catch((e) => setError(errorMessage(e)))
      .finally(() => setLoading(false));
  }, [load]);

  const set = (p: Partial<Form>) => { setSaved(false); setF({ ...f, ...p }); };
  const sys = t("org.kit.systemDefault");
  const remote = f.mode === "remote";

  async function save() {
    setSaving(true);
    setError("");
    try {
      await api("PUT", "/admin/settings/voice", {
        transcription: {
          mode: opt(f.mode), model: opt(f.model), language: opt(f.language), device: opt(f.device),
          remote: { base_url: opt(f.url), api_key_env: opt(f.keyEnv), model: opt(f.remoteModel) },
        },
        tts: {
          enabled: fromTri(f.ttsEnabled), ack_enabled: fromTri(f.ackEnabled),
          ack_model: opt(f.ackModel), voices_dir: opt(f.voicesDir),
        },
      });
      commit();
      setSaved(true);
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setSaving(false);
    }
  }

  if (loading) return <Skeleton />;

  return (
    <section>
      <h3>{t("org.voice.title")}</h3>
      <p className="settings-help">
        {t("org.voice.help")}{" "}
        <a href="#/admin/groups">{t("org.voice.groupsLink")}</a>
      </p>
      {error && <p className="settings-error" role="alert">{error}</p>}

      <SettingsCard title={t("org.voice.stt")} help={t("org.voice.sttHelp")} id="voice.stt">
        <Field id="voice.mode" label={t("org.voice.mode")} locked={f.mode !== ""} unsetLabel={sys} onClear={() => set({ mode: "" })}>
          <select value={f.mode} onChange={(e) => set({ mode: e.target.value })}>
            <option value="">{t("org.kit.default", { v: t("org.voice.modeLocal") })}</option>
            <option value="local">{t("org.voice.modeLocal")}</option>
            <option value="remote">{t("org.voice.modeRemote")}</option>
          </select>
        </Field>
        <Field id="voice.language" label={t("org.voice.language")} hint={t("org.voice.languageHint")} locked={f.language !== ""} unsetLabel={sys} onClear={() => set({ language: "" })}>
          <input value={f.language} maxLength={5} placeholder={t("org.voice.languageAuto")} onChange={(e) => set({ language: e.target.value })} />
        </Field>
        {!remote && (
          <>
            <Field id="voice.model" label={t("org.voice.model")} hint={t("org.voice.modelHint")} locked={f.model !== ""} unsetLabel={sys} onClear={() => set({ model: "" })}>
              <select value={f.model} onChange={(e) => set({ model: e.target.value })}>
                <option value="">{t("org.kit.default", { v: "base" })}</option>
                {WHISPER_SIZES.map((s) => <option key={s} value={s}>{s}</option>)}
              </select>
            </Field>
            <Field id="voice.device" label={t("org.voice.device")} locked={f.device !== ""} unsetLabel={sys} onClear={() => set({ device: "" })}>
              <select value={f.device} onChange={(e) => set({ device: e.target.value })}>
                <option value="">{t("org.kit.default", { v: "auto" })}</option>
                <option value="auto">auto</option>
                <option value="cpu">cpu</option>
                <option value="cuda">cuda</option>
              </select>
            </Field>
          </>
        )}
        {remote && (
          <>
            <Field id="voice.remoteUrl" label={t("org.voice.remoteUrl")} locked={f.url !== ""} unsetLabel={sys} onClear={() => set({ url: "" })} wide>
              <input value={f.url} onChange={(e) => set({ url: e.target.value })} placeholder="https://…/v1" />
            </Field>
            <Field id="voice.remoteKeyEnv" label={t("org.voice.remoteKeyEnv")} locked={f.keyEnv !== ""} unsetLabel={sys} onClear={() => set({ keyEnv: "" })}>
              <input value={f.keyEnv} onChange={(e) => set({ keyEnv: e.target.value })} />
            </Field>
            <Field id="voice.remoteModel" label={t("org.voice.remoteModel")} locked={f.remoteModel !== ""} unsetLabel={sys} onClear={() => set({ remoteModel: "" })}>
              <input value={f.remoteModel} onChange={(e) => set({ remoteModel: e.target.value })} />
            </Field>
          </>
        )}
      </SettingsCard>

      <SettingsCard title={t("org.voice.tts")} help={t("org.voice.ttsHelp")} id="voice.tts">
        <TriField id="voice.ttsEnabled" label={t("org.voice.ttsEnabled")} def value={f.ttsEnabled} unsetLabel={sys} onChange={(v) => set({ ttsEnabled: v })} />
        <TriField id="voice.ackEnabled" label={t("org.voice.ackEnabled")} hint={t("org.voice.ackEnabledHint")} def value={f.ackEnabled} unsetLabel={sys} onChange={(v) => set({ ackEnabled: v })} />
        <Field id="voice.ackModel" label={t("org.voice.ackModel")} locked={f.ackModel !== ""} unsetLabel={sys} onClear={() => set({ ackModel: "" })}>
          <input value={f.ackModel} onChange={(e) => set({ ackModel: e.target.value })} />
        </Field>
        <Field id="voice.voicesDir" label={t("org.voice.voicesDir")} locked={f.voicesDir !== ""} unsetLabel={sys} onClear={() => set({ voicesDir: "" })}>
          <input value={f.voicesDir} onChange={(e) => set({ voicesDir: e.target.value })} />
        </Field>
      </SettingsCard>

      <SaveBar dirty={dirty} saving={saving} saved={saved} onSave={() => void save()}
        onDiscard={() => { discard(); setSaved(false); }} label={t("org.voice.save")} note={t("org.platform.applyNote")} />
    </section>
  );
}
