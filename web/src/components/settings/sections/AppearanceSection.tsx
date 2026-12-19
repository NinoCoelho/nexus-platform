// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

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
      label={t("settings.language.title")}
      help={t("settings.language.hint")}
      value={choice}
      options={[{ id: "auto", label: t("settings.language.auto") }, ...LANGS.map((l) => ({ id: l as LangChoice, label: LANG_LABELS[l] }))]}
      onChange={save}
    />
  );
}

export function AppearanceSection() {
  const { t } = useT();
  const theme = useThemeSetting();
  const [density, setDens] = useState<Density>(getDensity);
  const [font, setFont] = useState<FontSize>(getFontSize);

  return (
    <SectionFrame title={t("settings.appearance.title")} help={t("settings.appearance.help")}>
      {i18nEnabled() && <LanguagePicker />}
      <Segmented<ThemeSetting>
        label={t("settings.appearance.theme")}
        value={theme}
        options={[{ id: "light", label: t("settings.appearance.theme.light") }, { id: "dark", label: t("settings.appearance.theme.dark") }, { id: "system", label: t("settings.appearance.theme.system") }]}
        onChange={(v) => setThemeSetting(v)}
      />
      <Segmented<Density>
        label={t("settings.appearance.density")}
        value={density}
        options={[{ id: "compact", label: t("settings.appearance.density.compact") }, { id: "comfortable", label: t("settings.appearance.density.comfortable") }, { id: "spacious", label: t("settings.appearance.density.spacious") }]}
        onChange={(v) => { setDens(v); setDensity(v); }}
      />
      <Segmented<FontSize>
        label={t("settings.appearance.font")}
        value={font}
        options={[{ id: "small", label: t("settings.appearance.font.small") }, { id: "medium", label: t("settings.appearance.font.medium") }, { id: "large", label: t("settings.appearance.font.large") }]}
        onChange={(v) => { setFont(v); setFontSize(v); }}
      />
    </SectionFrame>
  );
}
