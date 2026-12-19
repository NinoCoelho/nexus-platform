// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Comportamento do agente (config.agent). O modelo padrão é gerido pelo admin.

import { useEffect, useState } from "react";

import { api } from "../../../api";

import { useT, type I18nKey } from "../../../i18n";
import { SectionFrame, Toggle, featureAllowed, useEngineConfig } from "../common";

interface NumField { key: string; label: I18nKey; help: I18nKey; min: number; max: number; step?: number }

const FIELDS: NumField[] = [
  { key: "max_iterations", label: "settings.agent.maxIterations", help: "settings.agent.maxIterations.help", min: 1, max: 200 },
  { key: "max_iterations_scheduled", label: "settings.agent.maxIterationsScheduled", help: "settings.agent.maxIterationsScheduled.help", min: 0, max: 1000 },
  { key: "card_max_iterations", label: "settings.agent.cardMaxIterations", help: "settings.agent.cardMaxIterations.help", min: 1, max: 1000 },
  { key: "card_max_retries", label: "settings.agent.cardMaxRetries", help: "settings.agent.cardMaxRetries.help", min: 0, max: 10 },
  { key: "auto_compact_threshold_pct", label: "settings.agent.compact", help: "settings.agent.compact.help", min: 20, max: 100 },
  { key: "auto_continue_max", label: "settings.agent.autoContinue", help: "settings.agent.autoContinue.help", min: 0, max: 10 },
  { key: "empty_retry_max", label: "settings.agent.emptyRetry", help: "settings.agent.emptyRetry.help", min: 0, max: 5 },
  { key: "temperature", label: "settings.agent.temperature", help: "settings.agent.temperature.help", min: 0, max: 2, step: 0.1 },
];

interface YoloSettings { yolo_mode?: boolean; yolo_scheduled?: boolean }

export function AgentSection() {
  const { t } = useT();
  const { cfg, error, saved, patch } = useEngineConfig();
  const [yolo, setYolo] = useState<YoloSettings>({});
  useEffect(() => {
    api<YoloSettings>("GET", "/api/settings").then(setYolo).catch(() => {});
  }, []);
  async function patchYolo(body: YoloSettings) {
    setYolo((y) => ({ ...y, ...body }));
    try { setYolo(await api<YoloSettings>("POST", "/api/settings", body)); } catch { /* mantém o estado otimista */ }
  }
  const [draft, setDraft] = useState<Record<string, string>>({});

  useEffect(() => {
    if (!cfg) return;
    setDraft(Object.fromEntries(FIELDS.map((f) => [f.key, String(cfg.agent[f.key] ?? "")])));
  }, [cfg]);

  if (!cfg) return <SectionFrame title={t("settings.agent.title")} error={error}>{!error && <p className="muted">{t("settings.loading")}</p>}</SectionFrame>;

  const lockedAgent = new Set(cfg.host?.locked?.agent ?? []);
  const yoloSessionOk = featureAllowed(cfg, "can_yolo_session");
  const yoloJobsOk = featureAllowed(cfg, "can_yolo_jobs");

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
    <SectionFrame title={t("settings.agent.title")} help={t("settings.agent.help")} error={error} saved={saved}>
      {FIELDS.map((f) => (
        <label key={f.key} className="set-row">
          <span className="set-row-text">
            <span className="set-row-label">{t(f.label)}</span>
            <span className="set-row-help">
              {lockedAgent.has(f.key) ? t("settings.voice.managedByAdmin") : t(f.help)}
            </span>
          </span>
          <input
            type="number"
            disabled={lockedAgent.has(f.key)}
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
        label={t("settings.agent.yolo")}
        help={yoloSessionOk ? t("settings.agent.yolo.help") : t("settings.agent.yoloBlocked")}
        disabled={!yoloSessionOk}
        checked={yoloSessionOk && yolo.yolo_mode === true}
        onChange={(v) => void patchYolo({ yolo_mode: v })}
      />
      <Toggle
        label={t("settings.agent.yoloScheduled")}
        help={yoloJobsOk ? t("settings.agent.yoloScheduled.help") : t("settings.agent.yoloBlocked")}
        disabled={!yoloJobsOk}
        checked={yoloJobsOk && yolo.yolo_scheduled === true}
        onChange={(v) => void patchYolo({ yolo_scheduled: v })}
      />
      <Toggle
        label={t("settings.agent.promptCache")}
        help={t("settings.agent.promptCache.help")}
        disabled={lockedAgent.has("prompt_cache")}
        checked={cfg.agent.prompt_cache !== false}
        onChange={(v) => void patch({ agent: { prompt_cache: v } })}
      />
      <Toggle
        label={t("settings.agent.historyRecall")}
        help={t("settings.agent.historyRecall.help")}
        disabled={lockedAgent.has("history_recall")}
        checked={cfg.agent.history_recall !== false}
        onChange={(v) => void patch({ agent: { history_recall: v } })}
      />
    </SectionFrame>
  );
}
