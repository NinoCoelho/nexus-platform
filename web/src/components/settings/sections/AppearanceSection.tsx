// Aparência: tema, densidade e tamanho da fonte (preferências locais do navegador).

import { useState } from "react";

import { getThemeSetting, setThemeSetting, type ThemeSetting } from "../../../styles/theme";
import { SectionFrame, Segmented } from "../common";
import {
  getDensity, getFontSize, setDensity, setFontSize, type Density, type FontSize,
} from "../prefs";

export function AppearanceSection() {
  const [theme, setTheme] = useState<ThemeSetting>(getThemeSetting);
  const [density, setDens] = useState<Density>(getDensity);
  const [font, setFont] = useState<FontSize>(getFontSize);

  return (
    <SectionFrame title="Aparência" help="Preferências deste navegador; não afetam outros dispositivos.">
      <Segmented<ThemeSetting>
        label="Tema"
        value={theme}
        options={[{ id: "light", label: "Claro" }, { id: "dark", label: "Escuro" }, { id: "system", label: "Sistema" }]}
        onChange={(v) => { setTheme(v); setThemeSetting(v); }}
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
