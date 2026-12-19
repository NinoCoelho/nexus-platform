// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { useEffect, useState } from "react";

export type ThemeSetting = "light" | "dark" | "system";
const KEY = "nxp-theme";
const CHANGE_EVENT = "nxp-theme-change";

export function getThemeSetting(): ThemeSetting {
  return (localStorage.getItem(KEY) as ThemeSetting) || "system";
}

export function setThemeSetting(theme: ThemeSetting) {
  localStorage.setItem(KEY, theme);
  applyTheme();
  window.dispatchEvent(new Event(CHANGE_EVENT));
}

/** Setting reativo: re-renderiza quando o tema muda em qualquer lugar do app. */
export function useThemeSetting(): ThemeSetting {
  const [setting, set] = useState<ThemeSetting>(getThemeSetting);
  useEffect(() => {
    const on = () => set(getThemeSetting());
    window.addEventListener(CHANGE_EVENT, on);
    return () => window.removeEventListener(CHANGE_EVENT, on);
  }, []);
  return setting;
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

/** Applies the persisted theme and reacts to system changes (only when "system"). */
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
