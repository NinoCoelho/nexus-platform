// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Peças compartilhadas pelas seções de configuração.

import { useCallback, useEffect, useState, type ReactNode } from "react";

import { api } from "../../api";
import { errorMessage, useT } from "../../i18n";

export interface EngineConfig {
  agent: Record<string, number | string | boolean>;
  search: {
    enabled: boolean;
    strategy: string;
    providers: { type: string; key_env: string; timeout: number; ready: boolean }[];
  };
  transcription: {
    mode: "local" | "remote";
    model: string;
    language: string;
    device: string;
    compute_type: string;
    remote: { base_url: string; api_key_env: string; model: string };
  };
  tts: { enabled: boolean; ack_enabled: boolean; ack_mode: "voice" | "always"; ack_model: string };
  ui: { language: string };
  /** Política do gateway: permissões do grupo + chaves que o admin controla. */
  host?: {
    features: Record<string, boolean>;
    locked: { transcription?: string[]; tts?: string[]; search?: string[]; agent?: string[] };
  };
}

/** O grupo permite `key`? Sem declaração do host = permitido (core avulso). */
export function featureAllowed(cfg: EngineConfig | null, key: string): boolean {
  const v = cfg?.host?.features?.[key];
  return v === undefined ? true : v;
}

/** GET/PATCH /api/config do worker do usuário. */
export function useEngineConfig() {
  const [cfg, setCfg] = useState<EngineConfig | null>(null);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    api<EngineConfig>("GET", "/api/config").then(setCfg).catch((e) => setError(errorMessage(e)));
  }, []);

  const patch = useCallback(async (body: Record<string, unknown>) => {
    setError("");
    try {
      setCfg(await api<EngineConfig>("PATCH", "/api/config", body));
      setSaved(true);
      setTimeout(() => setSaved(false), 1500);
    } catch (e) {
      setError(errorMessage(e));
    }
  }, []);
  return { cfg, error, saved, patch };
}

export function Toggle({
  label, help, checked, onChange, disabled,
}: { label: string; help?: string; checked: boolean; onChange: (v: boolean) => void; disabled?: boolean }) {
  return (
    <label className="set-row">
      <span className="set-row-text">
        <span className="set-row-label">{label}</span>
        {help && <span className="set-row-help">{help}</span>}
      </span>
      <input type="checkbox" checked={checked} disabled={disabled} onChange={(e) => onChange(e.target.checked)} />
    </label>
  );
}

export function Segmented<T extends string>({
  label, help, value, options, onChange,
}: { label: string; help?: string; value: T; options: { id: T; label: string }[]; onChange: (v: T) => void }) {
  return (
    <div className={help ? "set-row set-row--stack" : "set-row"}>
      <span className="set-row-text">
        <span className="set-row-label">{label}</span>
        {help && <span className="set-row-help">{help}</span>}
      </span>
      <div className="set-seg" role="radiogroup" aria-label={label}>
        {options.map((o) => (
          <button
            key={o.id}
            type="button"
            role="radio"
            aria-checked={o.id === value}
            className={o.id === value ? "active" : ""}
            onClick={() => onChange(o.id)}
          >
            {o.label}
          </button>
        ))}
      </div>
    </div>
  );
}

export function SectionFrame({
  title, help, error, saved, children,
}: { title: string; help?: string; error?: string; saved?: boolean; children: ReactNode }) {
  const { t } = useT();
  return (
    <>
      {error && <div className="banner">{error}</div>}
      <section className="settings-section">
        <h3>{title}{saved && <span className="set-saved"> · {t("settings.saved")}</span>}</h3>
        {help && <p className="muted settings-help">{help}</p>}
        {children}
      </section>
    </>
  );
}
