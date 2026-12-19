// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Kit das telas de configuração do Admin: cartão, campo com ajuda/padrão/badge de
// "travado", formulário com detecção de alterações e barra de salvar. Mantém as
// telas (Agent defaults, Voz, …) com o mesmo vocabulário visual e de texto.

import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import { useT } from "../../i18n";
import { Button } from "../Button";

/** Cartão com título, ajuda curta e grade de campos (2 colunas, 1 em telas estreitas). */
export function SettingsCard({ title, help, children, id }: {
  title: string; help?: string; children: ReactNode; id?: string;
}) {
  return (
    <section className="settings-section admin-card" data-setting-id={id}>
      <h4 className="admin-card-title">{title}</h4>
      {help && <p className="admin-card-help">{help}</p>}
      <div className="admin-card-grid">{children}</div>
    </section>
  );
}

interface FieldProps {
  label: string;
  hint?: string;
  /** true = o admin definiu um valor (vale para todos). */
  locked: boolean;
  /** Texto do badge quando vazio (padrão: "Usuário decide"). */
  unsetLabel?: string;
  onClear?: () => void;
  id?: string;
  wide?: boolean;
  children: ReactNode;
}

/** Rótulo + controle + dica, com badge de estado (travado / livre) e botão limpar. */
export function Field({ label, hint, locked, unsetLabel, onClear, id, wide, children }: FieldProps) {
  const { t } = useT();
  return (
    <label className={`settings-field admin-field ${wide ? "wide" : ""}`} data-setting-id={id}>
      <span className="admin-field-head">
        <span className="admin-field-label">{label}</span>
        <span className={`admin-badge ${locked ? "locked" : ""}`}>
          {locked ? t("org.kit.locked") : (unsetLabel ?? t("org.kit.userDecides"))}
        </span>
        {locked && onClear && (
          <button type="button" className="admin-field-clear" onClick={onClear} aria-label={t("org.kit.clear")} title={t("org.kit.clear")}>
            ×
          </button>
        )}
      </span>
      {children}
      {hint && <span className="admin-field-hint">{hint}</span>}
    </label>
  );
}

/** Campo numérico: vazio = não definido; o padrão do sistema aparece no placeholder. */
export function NumField({ label, hint, def, min, max, value, onChange, id, unsetLabel }: {
  label: string; hint?: string; def: number; min: number; max: number;
  value: string; onChange: (v: string) => void; id?: string; unsetLabel?: string;
}) {
  const { t } = useT();
  return (
    <Field label={label} hint={hint} locked={value.trim() !== ""} unsetLabel={unsetLabel} onClear={() => onChange("")} id={id}>
      <input
        type="number"
        min={min}
        max={max}
        value={value}
        placeholder={t("org.kit.default", { v: String(def) })}
        onChange={(e) => onChange(e.target.value)}
      />
    </Field>
  );
}

/** Campo ligado/desligado/indefinido ("" | "on" | "off"). */
export function TriField({ label, hint, def, value, onChange, id, unsetLabel }: {
  label: string; hint?: string; def: boolean; value: string; onChange: (v: string) => void;
  id?: string; unsetLabel?: string;
}) {
  const { t } = useT();
  const defText = def ? t("org.voice.ttsOn") : t("org.voice.ttsOff");
  return (
    <Field label={label} hint={hint} locked={value !== ""} unsetLabel={unsetLabel} onClear={() => onChange("")} id={id}>
      <select value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">{t("org.kit.default", { v: defText })}</option>
        <option value="on">{t("org.voice.ttsOn")}</option>
        <option value="off">{t("org.voice.ttsOff")}</option>
      </select>
    </Field>
  );
}

/** Estado de formulário com snapshot: `dirty`, `discard` e `commit` (após salvar). */
export function useDirtyForm<T>(empty: T) {
  const [value, setValue] = useState<T>(empty);
  const [base, setBase] = useState<T>(empty);
  const dirty = useMemo(() => JSON.stringify(value) !== JSON.stringify(base), [value, base]);
  const load = useCallback((v: T) => { setValue(v); setBase(v); }, []);
  const discard = useCallback(() => setValue(base), [base]);
  const commit = useCallback(() => setBase(value), [value]);
  // Aviso nativo ao fechar a aba com alterações pendentes.
  useEffect(() => {
    if (!dirty) return;
    const h = (e: BeforeUnloadEvent) => { e.preventDefault(); };
    window.addEventListener("beforeunload", h);
    return () => window.removeEventListener("beforeunload", h);
  }, [dirty]);
  return { value, setValue, dirty, load, discard, commit };
}

/** Barra de ações: Salvar (só com alterações), Descartar e feedback. */
export function SaveBar({ dirty, saving, saved, onSave, onDiscard, label, note }: {
  dirty: boolean; saving: boolean; saved: boolean; onSave: () => void; onDiscard: () => void;
  label: string; note?: string;
}) {
  const { t } = useT();
  return (
    <div className="admin-savebar">
      <Button variant="primary" onClick={onSave} disabled={saving || !dirty}>{label}</Button>
      <Button variant="ghost" onClick={onDiscard} disabled={saving || !dirty}>{t("org.kit.discard")}</Button>
      <span className="t-caption admin-savebar-msg" role="status">
        {dirty ? t("org.kit.unsaved") : saved ? `${t("org.voice.saved")}${note ? ` — ${note}` : ""}` : ""}
      </span>
    </div>
  );
}
