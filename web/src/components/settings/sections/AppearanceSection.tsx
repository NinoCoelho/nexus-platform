// Aparência: tema, densidade e tamanho da fonte (preferências locais do navegador).

import { useState } from "react";

import { api } from "../../../api";
import {
  LANGS, LANG_LABELS, errorMessage, i18nEnabled, setLangPreference, useT, type Lang,
} from "../../../i18n";
import { toast } from "../../ui";

import { setThemeSetting, useThemeSetting, type ThemeSetting } from "../../../styles/theme";
import { SectionFrame, Segmented } from "../common";
import {
  getDensity, getFontSize, setDensity, setFontSize, type Density, type FontSize,
} from "../prefs";

type LangChoice = Lang | "auto";

/** Idioma da interface: grava na conta; "auto" segue o navegador. Só aparece com o i18n ligado. */
function LanguagePicker() {
  const { t } = useT();
  const [choice, setChoice] = useState<LangChoice>(() => {
    try { return (localStorage.getItem("nxp-lang") as Lang | null) ?? "auto"; } catch { return "auto"; }
  });
  const save = async (v: LangChoice) => {
    const prev = choice;
    setChoice(v);
    setLangPreference(v === "auto" ? null : v);
    try {
      await api("PATCH", "/auth/me", { language: v === "auto" ? null : v });
      toast(t("settings.language.saved"), "success");
    } catch (e) {
      setChoice(prev);
      setLangPreference(prev === "auto" ? null : prev);
      toast(`${t("settings.language.error")}: ${errorMessage(e)}`, "error");
    }
  };
  return (
    <Segmented<LangChoice>
      label={`${t("settings.language.title")} — ${t("settings.language.hint")}`}
      value={choice}
      options={[{ id: "auto", label: t("settings.language.auto") }, ...LANGS.map((l) => ({ id: l as LangChoice, label: LANG_LABELS[l] }))]}
      onChange={save}
    />
  );
}

export function AppearanceSection() {
  const theme = useThemeSetting();
  const [density, setDens] = useState<Density>(getDensity);
  const [font, setFont] = useState<FontSize>(getFontSize);

  return (
    <SectionFrame title="Aparência" help="Preferências deste navegador; não afetam outros dispositivos.">
      {i18nEnabled() && <LanguagePicker />}
      <Segmented<ThemeSetting>
        label="Tema"
        value={theme}
        options={[{ id: "light", label: "Claro" }, { id: "dark", label: "Escuro" }, { id: "system", label: "Sistema" }]}
        onChange={(v) => setThemeSetting(v)}
      />
      <Segmented<Density>
        label="Densidade"
        value={density}
        options={[{ id: "compact", label: "Compacta" }, { id: "comfortable", label: "Confortável" }, { id: "spacious", label: "Ampla" }]}
        onChange={(v) => { setDens(v); setDensity(v); }}
      />
      <Segmented<FontSize>
        label="Tamanho da fonte"
        value={font}
        options={[{ id: "small", label: "Pequena" }, { id: "medium", label: "Média" }, { id: "large", label: "Grande" }]}
        onChange={(v) => { setFont(v); setFontSize(v); }}
      />
    </SectionFrame>
  );
}
