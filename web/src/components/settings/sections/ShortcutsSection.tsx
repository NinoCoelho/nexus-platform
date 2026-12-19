// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Keyboard shortcuts (reference). Only lists shortcuts that exist in the app.

import { useT, type I18nKey } from "../../../i18n";

const MAC = typeof navigator !== "undefined" && /Mac|iP(hone|ad|od)/.test(navigator.platform);
const MOD = MAC ? "⌘" : "Ctrl";

const GROUPS: { title: I18nKey; items: { keys: string[]; label: I18nKey }[] }[] = [
  {
    title: "settings.kbd.nav",
    items: [
      { keys: [MOD, "K"], label: "settings.kbd.openPalette" },
      { keys: ["Esc"], label: "settings.kbd.closeDialog" },
      { keys: ["↑", "↓"], label: "settings.kbd.movePalette" },
      { keys: ["Enter"], label: "settings.kbd.confirmPalette" },
    ],
  },
  {
    title: "settings.kbd.chat",
    items: [
      { keys: ["Enter"], label: "settings.kbd.send" },
      { keys: ["Shift", "Enter"], label: "settings.kbd.newline" },
    ],
  },
  {
    title: "settings.kbd.sidebar",
    items: [{ keys: ["←", "→"], label: "settings.kbd.resize" }],
  },
];

export function ShortcutsSection() {
  const { t } = useT();
  return (
    <section className="settings-section">
      <h3>{t("settings.kbd.title")}</h3>
      {GROUPS.map((g) => (
        <div key={g.title} className="set-kbd-group">
          <h4>{t(g.title)}</h4>
          {g.items.map((it) => (
            <div key={it.label} className="set-kbd-row">
              <span>{t(it.label)}</span>
              <span className="set-kbd-keys">{it.keys.map((k) => <kbd key={k}>{k}</kbd>)}</span>
            </div>
          ))}
        </div>
      ))}
    </section>
  );
}
