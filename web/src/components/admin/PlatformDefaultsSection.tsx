// Padrões globais do agente: busca na web e limites de execução. Campo vazio =
// o usuário decide em Configurações; preenchido = vale para todos.

import { useEffect, useState } from "react";
import { api } from "../../api";
import { errorMessage, useT } from "../../i18n";
import { Button } from "../Button";
import { Skeleton } from "../ui";

type Limits = Record<string, number | boolean | undefined>;
interface SearchProvider { type: string; key_env: string; timeout: number }
interface SearchCfg { enabled?: boolean; strategy?: string; providers?: SearchProvider[] }

const NUM_FIELDS = [
  { key: "max_iterations", label: "org.platform.maxIterations", min: 1, max: 200 },
  { key: "max_iterations_scheduled", label: "org.platform.maxIterationsScheduled", min: 0, max: 1000 },
  { key: "auto_compact_threshold_pct", label: "org.platform.compact", min: 20, max: 100 },
  { key: "auto_continue_max", label: "org.platform.autoContinue", min: 0, max: 10 },
  { key: "empty_retry_max", label: "org.platform.emptyRetry", min: 0, max: 5 },
] as const;
const BOOL_FIELDS = [
  { key: "prompt_cache", label: "org.platform.promptCache" },
  { key: "history_recall", label: "org.platform.historyRecall" },
] as const;

const tri = (v: boolean | undefined) => (v === undefined ? "" : v ? "on" : "off");
const fromTri = (v: string) => (v === "" ? undefined : v === "on");

export default function PlatformDefaultsSection() {
  const { t } = useT();
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);
  const [limits, setLimits] = useState<Record<string, string>>({});
  const [search, setSearch] = useState<{ enabled: string; strategy: string; providers: string }>({
    enabled: "", strategy: "", providers: "",
  });

  useEffect(() => {
    Promise.all([
      api<Limits>("GET", "/admin/settings/agent"),
      api<SearchCfg>("GET", "/admin/settings/search"),
    ])
      .then(([a, s]) => {
        setLimits(Object.fromEntries(Object.entries(a).map(([k, v]) => [k, typeof v === "boolean" ? tri(v) : String(v)])));
        setSearch({
          enabled: tri(s.enabled),
          strategy: s.strategy ?? "",
          // uma linha por provedor: tipo[,variável_de_ambiente[,timeout]]
          providers: (s.providers ?? []).map((p) => [p.type, p.key_env, p.timeout].join(",")).join("\n"),
        });
      })
      .catch((e) => setError(errorMessage(e)))
      .finally(() => setLoading(false));
  }, []);

  async function save() {
    setSaving(true);
    setError("");
    setSaved(false);
    try {
      const agent: Record<string, number | boolean> = {};
      for (const f of NUM_FIELDS) {
        const raw = (limits[f.key] ?? "").trim();
        if (raw !== "" && Number.isFinite(Number(raw))) agent[f.key] = Number(raw);
      }
      for (const f of BOOL_FIELDS) {
        const v = fromTri(limits[f.key] ?? "");
        if (v !== undefined) agent[f.key] = v;
      }
      const providers = search.providers
        .split("\n")
        .map((l) => l.trim())
        .filter(Boolean)
        .map((l) => {
          const [type, key_env = "", timeout = "10"] = l.split(",").map((x) => x.trim());
          return { type, key_env, timeout: Number(timeout) || 10 };
        });
      const s: SearchCfg = {};
      const en = fromTri(search.enabled);
      if (en !== undefined) s.enabled = en;
      if (search.strategy.trim()) s.strategy = search.strategy.trim();
      if (providers.length) s.providers = providers;
      await api("PUT", "/admin/settings/agent", agent);
      await api("PUT", "/admin/settings/search", s);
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
      <h3>{t("org.platform.title")}</h3>
      <p className="settings-help">{t("org.platform.help")}</p>
      {error && <p className="settings-error" role="alert">{error}</p>}

      <h4>{t("org.platform.limits")}</h4>
      {NUM_FIELDS.map((f) => (
        <label key={f.key} className="settings-field">
          <span>{t(f.label)}</span>
          <input
            type="number"
            min={f.min}
            max={f.max}
            value={limits[f.key] ?? ""}
            placeholder={t("org.voice.ttsUnset")}
            onChange={(e) => setLimits({ ...limits, [f.key]: e.target.value })}
          />
        </label>
      ))}
      {BOOL_FIELDS.map((f) => (
        <label key={f.key} className="settings-field">
          <span>{t(f.label)}</span>
          <select value={limits[f.key] ?? ""} onChange={(e) => setLimits({ ...limits, [f.key]: e.target.value })}>
            <option value="">{t("org.voice.ttsUnset")}</option>
            <option value="on">{t("org.voice.ttsOn")}</option>
            <option value="off">{t("org.voice.ttsOff")}</option>
          </select>
        </label>
      ))}

      <h4>{t("org.platform.search")}</h4>
      <label className="settings-field">
        <span>{t("org.platform.searchEnabled")}</span>
        <select value={search.enabled} onChange={(e) => setSearch({ ...search, enabled: e.target.value })}>
          <option value="">{t("org.voice.ttsUnset")}</option>
          <option value="on">{t("org.voice.ttsOn")}</option>
          <option value="off">{t("org.voice.ttsOff")}</option>
        </select>
      </label>
      <label className="settings-field">
        <span>{t("org.platform.searchStrategy")}</span>
        <input value={search.strategy} placeholder="concurrent" onChange={(e) => setSearch({ ...search, strategy: e.target.value })} />
      </label>
      <label className="settings-field">
        <span>{t("org.platform.searchProviders")}</span>
        <textarea
          rows={4}
          value={search.providers}
          placeholder="ddgs&#10;tavily,TAVILY_API_KEY,10"
          onChange={(e) => setSearch({ ...search, providers: e.target.value })}
        />
        <span className="t-caption">{t("org.platform.searchProvidersHelp")}</span>
      </label>

      <Button variant="primary" onClick={() => void save()} disabled={saving}>
        {t("org.platform.save")}
      </Button>
      {saved && <span className="t-caption"> {t("org.voice.saved")}</span>}
    </section>
  );
}
