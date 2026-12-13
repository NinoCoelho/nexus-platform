import { useEffect } from "react";

export type ThemeSetting = "light" | "dark" | "system";
const KEY = "nxp-theme";

export function getThemeSetting(): ThemeSetting {
  return (localStorage.getItem(KEY) as ThemeSetting) || "system";
}

export function setThemeSetting(theme: ThemeSetting) {
  localStorage.setItem(KEY, theme);
  applyTheme();
}

export function resolvedTheme(): "light" | "dark" {
  const setting = getThemeSetting();
  if (setting === "system") {
    return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  }
  return setting;
}

export function applyTheme() {
  document.documentElement.dataset.theme = resolvedTheme();
}

/** Aplica o tema persistido e reage a mudanças do sistema (só quando "system"). */
export function useThemeEffect() {
  useEffect(() => {
    applyTheme();
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    const onChange = () => {
      if (getThemeSetting() === "system") applyTheme();
    };
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, []);
}
