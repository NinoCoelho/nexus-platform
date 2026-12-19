// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Marca da organização (nome, logo, 5 cores, fonte) com pré-visualização ao vivo.
// Só master. O gateway valida tudo (cores, logo, SVG ativo, https) e devolve 422.

import { useEffect, useRef, useState } from "react";
import { api } from "../../api";
import { errorMessage, useT } from "../../i18n";
import { Button } from "../Button";
import { Skeleton } from "../ui";
import { brandingToCssVars, DEFAULT_BRANDING, type Branding } from "../../branding";
import { Field, SaveBar, SettingsCard, useDirtyForm } from "./settingsKit";

const MAX_LOGO = 300 * 1024;
const COLOR_KEYS = ["primary", "accent", "background", "surface", "text"] as const;

interface Form {
  name: string; logo: string | null; family: string; fontUrl: string;
  colors: Record<(typeof COLOR_KEYS)[number], string>;
}

const fromBranding = (b: Branding): Form => ({
  name: b.name ?? "",
  logo: b.logo ?? null,
  family: b.font?.family ?? "",
  fontUrl: b.font?.url ?? "",
  colors: { ...DEFAULT_BRANDING.colors, ...(b.colors ?? {}) },
});
const DEFAULT_FORM = fromBranding(DEFAULT_BRANDING);

export default function BrandingSection() {
  const { t } = useT();
  const { value: f, setValue: setF, dirty, load, discard, commit } = useDirtyForm<Form>(DEFAULT_FORM);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    api<Branding>("GET", "/admin/settings/branding")
      .then((b) => load(fromBranding(b)))
      .catch((e) => setError(errorMessage(e)))
      .finally(() => setLoading(false));
  }, [load]);

  // Carrega a fonte escolhida só para a pré-visualização (https, validado no servidor ao salvar).
  useEffect(() => {
    if (!/^https:\/\//.test(f.fontUrl)) return;
    const link = document.createElement("link");
    link.rel = "stylesheet";
    link.href = f.fontUrl;
    document.head.appendChild(link);
    return () => { link.remove(); };
  }, [f.fontUrl]);

  const set = (p: Partial<Form>) => { setSaved(false); setF({ ...f, ...p }); };

  function onFile(file: File | undefined) {
    if (!file) return;
    setError("");
    if (!/^image\/(png|svg\+xml|webp)$/.test(file.type)) { setError(t("org.branding.logoType")); return; }
    if (file.size > MAX_LOGO) { setError(t("org.branding.logoTooBig")); return; }
    const r = new FileReader();
    r.onload = () => set({ logo: String(r.result) });
    r.readAsDataURL(file);
  }

  async function save() {
    setSaving(true);
    setError("");
    try {
      const out = await api<Branding>("PUT", "/admin/settings/branding", {
        name: f.name.trim(),
        logo: f.logo,
        colors: f.colors,
        font: { family: f.family.trim(), url: f.fontUrl.trim() || null },
      });
      load(fromBranding(out));
      commit();
      setSaved(true);
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setSaving(false);
    }
  }

  if (loading) return <Skeleton />;

  const vars = brandingToCssVars({
    colors: f.colors, font: { family: f.family },
  }) as React.CSSProperties;

  return (
    <section>
      <h3>{t("org.branding.title")}</h3>
      <p className="settings-help">{t("org.branding.help")}</p>
      {error && <p className="settings-error" role="alert">{error}</p>}

      <SettingsCard title={t("org.branding.name")} id="branding.name">
        <Field id="branding.name" label={t("org.branding.name")} locked={f.name !== ""} onClear={() => set({ name: "" })}>
          <input value={f.name} maxLength={80} onChange={(e) => set({ name: e.target.value })} />
        </Field>
        <Field id="branding.logo" label={t("org.branding.logo")} hint={t("org.branding.logoHint")} locked={f.logo !== null} onClear={() => set({ logo: null })}>
          <div style={{ display: "flex", gap: "var(--space-2)", alignItems: "center" }}>
            {f.logo && <img src={f.logo} alt="" style={{ maxHeight: 32, maxWidth: 96 }} />}
            <input ref={fileRef} type="file" accept="image/png,image/svg+xml,image/webp" hidden
              onChange={(e) => { onFile(e.target.files?.[0]); e.target.value = ""; }} />
            <Button variant="ghost" onClick={() => fileRef.current?.click()}>{t("org.branding.logoUpload")}</Button>
            {f.logo && <Button variant="ghost" onClick={() => set({ logo: null })}>{t("org.branding.logoRemove")}</Button>}
          </div>
        </Field>
      </SettingsCard>

      <SettingsCard title={t("org.branding.colors")} id="branding.colors">
        {COLOR_KEYS.map((k) => (
          <Field key={k} id={`branding.${k}`} label={t(`org.branding.${k}`)} locked={f.colors[k] !== DEFAULT_FORM.colors[k]}
            onClear={() => set({ colors: { ...f.colors, [k]: DEFAULT_FORM.colors[k] } })}>
            <input type="color" value={f.colors[k]} onChange={(e) => set({ colors: { ...f.colors, [k]: e.target.value } })} />
          </Field>
        ))}
      </SettingsCard>

      <SettingsCard title={t("org.branding.font")} id="branding.font">
        <Field id="branding.fontFamily" label={t("org.branding.fontFamily")} locked={f.family !== ""} onClear={() => set({ family: "" })}>
          <input value={f.family} maxLength={100} placeholder="Inter" onChange={(e) => set({ family: e.target.value })} />
        </Field>
        <Field id="branding.fontUrl" label={t("org.branding.fontUrl")} locked={f.fontUrl !== ""} onClear={() => set({ fontUrl: "" })} wide>
          <input value={f.fontUrl} placeholder="https://fonts.googleapis.com/css2?family=Inter" onChange={(e) => set({ fontUrl: e.target.value })} />
        </Field>
      </SettingsCard>

      <SettingsCard title={t("org.branding.preview")} id="branding.preview">
        <div style={{
          ...vars, gridColumn: "1 / -1", background: "var(--brand-background)", color: "var(--brand-text)",
          fontFamily: "var(--brand-font)", padding: "var(--space-4)", borderRadius: "var(--radius-control)",
          border: "1px solid var(--border)",
        }}>
          <div style={{ display: "flex", alignItems: "center", gap: "var(--space-2)", marginBottom: "var(--space-3)" }}>
            {f.logo && <img src={f.logo} alt="" style={{ maxHeight: 28, maxWidth: 80 }} />}
            <strong>{f.name || t("org.branding.previewTitle")}</strong>
          </div>
          <div style={{ background: "var(--brand-surface)", padding: "var(--space-3)", borderRadius: "var(--radius-control)" }}>
            <div style={{ fontSize: 12, opacity: 0.7 }}>{t("org.branding.previewKpi")}</div>
            <div style={{ fontSize: 28, fontWeight: 600, color: "var(--brand-primary)" }}>R$ 128.400</div>
            <div style={{ height: 6, width: "60%", background: "var(--brand-accent)", borderRadius: 3, margin: "var(--space-2) 0" }} />
            <div style={{ fontSize: 13 }}>{t("org.branding.previewBody")}</div>
          </div>
        </div>
      </SettingsCard>

      <div style={{ margin: "var(--space-2) 0" }}>
        <Button variant="ghost" onClick={() => set(DEFAULT_FORM)}>{t("org.branding.reset")}</Button>
      </div>
      <SaveBar dirty={dirty} saving={saving} saved={saved} onSave={() => void save()} onDiscard={discard} label={t("org.branding.save")} />
    </section>
  );
}
