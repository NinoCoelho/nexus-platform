// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Padrões globais do agente: limites de execução, memória/custo e busca na web.
// Campo vazio = o usuário decide em Configurações (vale o padrão do sistema);
// preenchido = travado para todos.

import { useEffect, useState } from "react";
import { api } from "../../api";
import { errorMessage, useT } from "../../i18n";
import { Button } from "../Button";
import { Skeleton } from "../ui";
import { Field, NumField, SaveBar, SettingsCard, TriField, useDirtyForm } from "./settingsKit";

type Limits = Record<string, number | boolean | undefined>;
interface SearchProvider { type: string; key_env: string; timeout: number }
interface SearchCfg { enabled?: boolean; strategy?: string; providers?: SearchProvider[] }

// Padrões = core/src/platform_core/config_schema.py.
const LIMIT_FIELDS = [
  { key: "max_iterations", label: "org.platform.maxIterations", hint: "org.platform.maxIterations.hint", def: 32, min: 1, max: 200 },
  { key: "max_iterations_scheduled", label: "org.platform.maxIterationsScheduled", hint: "org.platform.maxIterationsScheduled.hint", def: 64, min: 0, max: 1000 },
  { key: "card_max_iterations", label: "org.platform.cardMaxIterations", hint: "org.platform.cardMaxIterations.hint", def: 128, min: 1, max: 1000 },
  { key: "card_max_retries", label: "org.platform.cardMaxRetries", hint: "org.platform.cardMaxRetries.hint", def: 3, min: 0, max: 10 },
  { key: "auto_continue_max", label: "org.platform.autoContinue", hint: "org.platform.autoContinue.hint", def: 2, min: 0, max: 10 },
  { key: "empty_retry_max", label: "org.platform.emptyRetry", hint: "org.platform.emptyRetry.hint", def: 1, min: 0, max: 5 },
] as const;
const MEMORY_NUM = { key: "auto_compact_threshold_pct", label: "org.platform.compact", hint: "org.platform.compact.hint", def: 85, min: 20, max: 100 } as const;
const BOOL_FIELDS = [
  { key: "prompt_cache", label: "org.platform.promptCache", hint: "org.platform.promptCache.hint" },
  { key: "history_recall", label: "org.platform.historyRecall", hint: "org.platform.historyRecall.hint" },
] as const;
const PROVIDER_TYPES = ["ddgs", "brave", "tavily"];
const STRATEGIES = ["concurrent", "fallback"];

interface Form {
  limits: Record<string, string>;
  enabled: string;
  strategy: string;
  providers: { type: string; key_env: string; timeout: string }[];
}
const EMPTY: Form = { limits: {}, enabled: "", strategy: "", providers: [] };

const tri = (v: boolean | undefined) => (v === undefined ? "" : v ? "on" : "off");
const fromTri = (v: string) => (v === "" ? undefined : v === "on");

export default function PlatformDefaultsSection() {
  const { t } = useT();
  const { value: f, setValue: setF, dirty, load, discard, commit } = useDirtyForm<Form>(EMPTY);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    Promise.all([
      api<Limits>("GET", "/admin/settings/agent"),
      api<SearchCfg>("GET", "/admin/settings/search"),
    ])
      .then(([a, s]) => {
        load({
          limits: Object.fromEntries(Object.entries(a).map(([k, v]) => [k, typeof v === "boolean" ? tri(v) : String(v)])),
          enabled: tri(s.enabled),
          strategy: s.strategy ?? "",
          providers: (s.providers ?? []).map((p) => ({ type: p.type, key_env: p.key_env ?? "", timeout: String(p.timeout ?? 10) })),
        });
      })
      .catch((e) => setError(errorMessage(e)))
      .finally(() => setLoading(false));
  }, [load]);

  const setLimit = (key: string, v: string) => { setSaved(false); setF({ ...f, limits: { ...f.limits, [key]: v } }); };
  const patch = (p: Partial<Form>) => { setSaved(false); setF({ ...f, ...p }); };
  const setProvider = (i: number, p: Partial<Form["providers"][number]>) =>
    patch({ providers: f.providers.map((x, j) => (j === i ? { ...x, ...p } : x)) });

  async function save() {
    setSaving(true);
    setError("");
    try {
      const agent: Record<string, number | boolean> = {};
      for (const nf of [...LIMIT_FIELDS, MEMORY_NUM]) {
        const raw = (f.limits[nf.key] ?? "").trim();
        if (raw !== "" && Number.isFinite(Number(raw))) agent[nf.key] = Number(raw);
      }
      for (const bf of BOOL_FIELDS) {
        const v = fromTri(f.limits[bf.key] ?? "");
        if (v !== undefined) agent[bf.key] = v;
      }
      const s: SearchCfg = {};
      const en = fromTri(f.enabled);
      if (en !== undefined) s.enabled = en;
      if (f.strategy) s.strategy = f.strategy;
      const providers = f.providers
        .filter((p) => p.type)
        .map((p) => ({ type: p.type, key_env: p.type === "ddgs" ? "" : p.key_env.trim(), timeout: Number(p.timeout) || 10 }));
      if (providers.length) s.providers = providers;
      await api("PUT", "/admin/settings/agent", agent);
      await api("PUT", "/admin/settings/search", s);
      commit();
      setSaved(true);
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setSaving(false);
    }
  }

  if (loading) return <Skeleton />;

  const num = (nf: typeof LIMIT_FIELDS[number] | typeof MEMORY_NUM) => (
    <NumField
      key={nf.key}
      id={`defaults.${nf.key}`}
      label={t(nf.label)}
      hint={t(nf.hint)}
      def={nf.def}
      min={nf.min}
      max={nf.max}
      value={f.limits[nf.key] ?? ""}
      onChange={(v) => setLimit(nf.key, v)}
    />
  );
  const searchOff = f.enabled === "off";

  return (
    <section>
      <h3>{t("org.platform.title")}</h3>
      <p className="settings-help">{t("org.platform.help")}</p>
      {error && <p className="settings-error" role="alert">{error}</p>}

      <SettingsCard title={t("org.platform.cardLimits")} help={t("org.platform.cardLimitsHelp")} id="defaults.limits">
        {LIMIT_FIELDS.map(num)}
      </SettingsCard>

      <SettingsCard title={t("org.platform.cardMemory")} help={t("org.platform.cardMemoryHelp")} id="defaults.memory">
        {num(MEMORY_NUM)}
        {BOOL_FIELDS.map((bf) => (
          <TriField
            key={bf.key}
            id={`defaults.${bf.key}`}
            label={t(bf.label)}
            hint={t(bf.hint)}
            def
            value={f.limits[bf.key] ?? ""}
            onChange={(v) => setLimit(bf.key, v)}
          />
        ))}
      </SettingsCard>

      <SettingsCard title={t("org.platform.cardSearch")} help={t("org.platform.cardSearchHelp")} id="defaults.search">
        <TriField
          id="defaults.search_enabled"
          label={t("org.platform.searchEnabled")}
          hint={t("org.platform.searchEnabled.hint")}
          def
          value={f.enabled}
          onChange={(v) => patch({ enabled: v })}
        />
        {!searchOff && (
          <>
            <Field
              id="defaults.search_strategy"
              label={t("org.platform.searchStrategy")}
              hint={t("org.platform.strategy.hint")}
              locked={f.strategy !== ""}
              onClear={() => patch({ strategy: "" })}
            >
              <select value={f.strategy} onChange={(e) => patch({ strategy: e.target.value })}>
                <option value="">{t("org.kit.default", { v: t("org.platform.strategy.concurrent") })}</option>
                {STRATEGIES.map((s) => (
                  <option key={s} value={s}>{t(`org.platform.strategy.${s}` as never)}</option>
                ))}
              </select>
            </Field>
            <div className="settings-field admin-field wide" data-setting-id="defaults.search_providers">
              <span className="admin-field-head">
                <span className="admin-field-label">{t("org.platform.searchProviders")}</span>
                <span className={`admin-badge ${f.providers.length ? "locked" : ""}`}>
                  {f.providers.length ? t("org.kit.locked") : t("org.kit.default", { v: "ddgs" })}
                </span>
              </span>
              <div className="admin-rowlist">
                {f.providers.map((p, i) => (
                  <div key={i} className={`admin-prow ${p.type ? "" : "invalid"}`}>
                    <select value={p.type} aria-label={t("org.platform.providerType")} onChange={(e) => setProvider(i, { type: e.target.value })}>
                      {PROVIDER_TYPES.map((pt) => <option key={pt} value={pt}>{pt}</option>)}
                    </select>
                    <input
                      value={p.type === "ddgs" ? "" : p.key_env}
                      disabled={p.type === "ddgs"}
                      placeholder={p.type === "ddgs" ? t("org.platform.providerNoKey") : "TAVILY_API_KEY"}
                      aria-label={t("org.platform.providerKey")}
                      onChange={(e) => setProvider(i, { key_env: e.target.value })}
                    />
                    <input
                      type="number"
                      min={1}
                      max={120}
                      value={p.timeout}
                      aria-label={t("org.platform.providerTimeout")}
                      title={t("org.platform.providerTimeout")}
                      onChange={(e) => setProvider(i, { timeout: e.target.value })}
                    />
                    <Button variant="ghost" size="compact" onClick={() => patch({ providers: f.providers.filter((_, j) => j !== i) })}>
                      {t("org.kit.remove")}
                    </Button>
                  </div>
                ))}
                <div>
                  <Button
                    variant="secondary"
                    size="compact"
                    onClick={() => patch({ providers: [...f.providers, { type: "ddgs", key_env: "", timeout: "10" }] })}
                  >
                    {t("org.platform.providerAdd")}
                  </Button>
                </div>
              </div>
              <span className="admin-field-hint">{t("org.platform.providersHint")}</span>
            </div>
          </>
        )}
      </SettingsCard>

      <SaveBar
        dirty={dirty}
        saving={saving}
        saved={saved}
        onSave={() => void save()}
        onDiscard={() => { discard(); setSaved(false); }}
        label={t("org.platform.save")}
        note={t("org.platform.applyNote")}
      />
    </section>
  );
}
