// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Admin search index: tabs + configuration fields. `label` and `kw` are
// i18n keys (search works in the UI language); `extra` = fixed synonyms.
// `anchor` matches `data-setting-id` (settingsKit) to scroll/highlight the field.
import type { I18nKey } from "../../i18n";

export interface AdminSearchEntry {
  tab: string;
  label: I18nKey;
  /** Nav group (to show the path "Platform › Voice"). */
  group: I18nKey;
  /** Parent tab when the entry is a field; absent = the tab itself. */
  parent?: I18nKey;
  anchor?: string;
  kw?: I18nKey;
  extra?: string;
}

const P = "org.nav.platform" as const;
const T = (tab: string, label: I18nKey, group: I18nKey, extra?: string): AdminSearchEntry => ({ tab, label, group, extra });

export const ADMIN_SEARCH_INDEX: AdminSearchEntry[] = [
  T("users", "org.nav.users", "org.nav.people"),
  T("groups", "org.nav.groups", "org.nav.people", "permissões recursos features"),
  T("sessions", "org.nav.sessions", "org.nav.people"),
  T("devices", "org.nav.devices", "org.nav.people"),
  T("models-router", "org.nav.models", P, "model provider llm"),
  T("routing", "org.nav.routing", P, "router rules regras"),
  T("credentials", "org.nav.credentials", P, "api key secrets"),
  T("skill-catalog", "org.nav.skillCatalog", P),
  T("workers", "org.nav.workers", P),
  T("voice", "org.nav.voice", P, "voice audio stt tts whisper"),
  T("branding", "org.nav.branding", P, "marca logo cores fonte brand logo colors font"),
  T("defaults", "org.nav.defaults", P, "agent limits search"),
  T("identity", "org.nav.identity", "org.nav.company", "entra azure sso login"),
  T("sharepoint", "org.nav.sharepoint", "org.nav.company"),
  T("m365", "org.nav.m365", "org.nav.company", "outlook email calendar agenda sharepoint onedrive microsoft graph"),
  T("google", "org.nav.google", "org.nav.company", "gmail email calendar agenda drive sheets planilhas workspace"),
  T("backup", "org.nav.backup", "org.nav.system", "backup restore restaurar restauração s3 sftp recovery kit"),
  T("agents", "org.nav.agents", "org.nav.system", "skills"),
  T("heartbeat", "org.nav.heartbeat", "org.nav.system", "schedule cron"),
  T("dreams", "org.nav.dreams", "org.nav.system"),
  T("alerts", "org.nav.alerts", "org.nav.system", "push notifications"),
  T("usage", "org.nav.usage", "org.nav.consumption", "quota cost custo tokens"),

  // Agent defaults
  ...([
    ["defaults.max_iterations", "org.platform.maxIterations", "org.platform.maxIterations.hint"],
    ["defaults.max_iterations_scheduled", "org.platform.maxIterationsScheduled", "org.platform.maxIterationsScheduled.hint"],
    ["defaults.card_max_iterations", "org.platform.cardMaxIterations", "org.platform.cardMaxIterations.hint"],
    ["defaults.card_max_retries", "org.platform.cardMaxRetries", "org.platform.cardMaxRetries.hint"],
    ["defaults.auto_continue_max", "org.platform.autoContinue", "org.platform.autoContinue.hint"],
    ["defaults.empty_retry_max", "org.platform.emptyRetry", "org.platform.emptyRetry.hint"],
    ["defaults.auto_compact_threshold_pct", "org.platform.compact", "org.platform.compact.hint"],
    ["defaults.prompt_cache", "org.platform.promptCache", "org.platform.promptCache.hint"],
    ["defaults.history_recall", "org.platform.historyRecall", "org.platform.historyRecall.hint"],
    ["defaults.search_enabled", "org.platform.searchEnabled", "org.platform.searchEnabled.hint"],
    ["defaults.search_strategy", "org.platform.searchStrategy", "org.platform.strategy.hint"],
    ["defaults.search_providers", "org.platform.searchProviders", "org.platform.providersHint"],
  ] as [string, I18nKey, I18nKey][]).map(([anchor, label, kw]): AdminSearchEntry => ({
    tab: "defaults", anchor, label, kw, group: P, parent: "org.nav.defaults",
  })),

  // Voz
  ...([
    ["voice.mode", "org.voice.mode"], ["voice.language", "org.voice.language"], ["voice.model", "org.voice.model"],
    ["voice.device", "org.voice.device"], ["voice.remoteUrl", "org.voice.remoteUrl"],
    ["voice.remoteKeyEnv", "org.voice.remoteKeyEnv"], ["voice.remoteModel", "org.voice.remoteModel"],
    ["voice.ttsEnabled", "org.voice.ttsEnabled"], ["voice.ackEnabled", "org.voice.ackEnabled"],
    ["voice.ackModel", "org.voice.ackModel"], ["voice.voicesDir", "org.voice.voicesDir"],
  ] as [string, I18nKey][]).map(([anchor, label]): AdminSearchEntry => ({
    tab: "voice", anchor, label, group: P, parent: "org.nav.voice",
  })),

  // Group permissions (opens the Groups tab; the dialog is opened by the user)
  ...(["org.groupDialog.featVoice", "org.groupDialog.featYoloSession", "org.groupDialog.featYoloJobs",
    "org.groupDialog.featExtension", "org.groupDialog.featIos", "org.groupDialog.featWorkflows", "org.groupDialog.featDesktop", "org.groupDialog.featDashboards", "org.groupDialog.featM365", "org.groupDialog.featGoogle"] as I18nKey[]).map((label): AdminSearchEntry => ({
    tab: "groups", label, group: "org.nav.people", parent: "org.nav.groups",
  })),
];

/** lowercase + accent-stripped, to match "configuracao" with "configuração". */
export const norm = (s: string) => s.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
