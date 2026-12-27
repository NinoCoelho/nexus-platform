// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Settings dialog shell — section nav + render of the active section.
//
// Extension point: to grow, add an entry to the SECTIONS array
// (the section component fetches its own data; the shell fetches nothing).
// Desktop usa nav lateral; em largura estreita a nav vira chips (CSS em
// app.css, bloco "settings shell").

import { shows } from "../../edition";
import { useMemo, useState, type ComponentType } from "react";

import { Button } from "../Button";
import { useT, type I18nKey } from "../../i18n";
import { Dialog } from "../ui";
import { PasswordSection } from "./sections/PasswordSection";
import { CredentialsSection } from "./sections/CredentialsSection";
import { McpSection } from "./sections/McpSection";
import { DevicesSection } from "./sections/DevicesSection";
import { GoogleSection } from "./sections/GoogleSection";
import { M365Section } from "./sections/M365Section";
import { SkillsSection } from "./sections/SkillsSection";
import { AboutSection } from "./sections/AboutSection";
import { AgentSection } from "./sections/AgentSection";
import { AppearanceSection } from "./sections/AppearanceSection";
import { NotificationsSection } from "./sections/NotificationsSection";
import { SearchSection } from "./sections/SearchSection";
import { ShortcutsSection } from "./sections/ShortcutsSection";
import { TranscriptionSection } from "./sections/TranscriptionSection";
import { VaultHistorySection } from "./sections/VaultHistorySection";
import { TerminalWorkspaceSection } from "./sections/TerminalWorkspaceSection";
import "./settings-extra.css";

interface SettingsSectionEntry {
  id: string;
  labelKey: I18nKey;
  component: ComponentType;
}

// Models/providers belong to admin (gateway) — they do not go here.
const SECTIONS: SettingsSectionEntry[] = [
  { id: "credentials", labelKey: "settings.nav.credentials", component: CredentialsSection },
  { id: "mcp", labelKey: "settings.nav.mcp", component: McpSection },
  { id: "m365", labelKey: "settings.nav.m365", component: M365Section },
  { id: "google", labelKey: "settings.nav.google", component: GoogleSection },
  { id: "password", labelKey: "settings.nav.password", component: PasswordSection },
  { id: "skills", labelKey: "settings.nav.skills", component: SkillsSection },
  { id: "devices", labelKey: "settings.nav.devices", component: DevicesSection },
  { id: "terminal", labelKey: "settings.nav.terminal", component: TerminalWorkspaceSection },
  { id: "appearance", labelKey: "settings.nav.appearance", component: AppearanceSection },
  { id: "agent", labelKey: "settings.nav.agent", component: AgentSection },
  { id: "search", labelKey: "settings.nav.search", component: SearchSection },
  { id: "voice", labelKey: "settings.nav.voice", component: TranscriptionSection },
  { id: "vault-history", labelKey: "settings.nav.vaultHistory", component: VaultHistorySection },
  { id: "notifications", labelKey: "settings.nav.notifications", component: NotificationsSection },
  { id: "shortcuts", labelKey: "settings.nav.shortcuts", component: ShortcutsSection },
  { id: "about", labelKey: "settings.nav.about", component: AboutSection },
];

export function SettingsShell({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { t } = useT();
  const [activeId, setActiveId] = useState(SECTIONS[0].id);
  const ActiveSection = (SECTIONS.find((s) => s.id === activeId) ?? SECTIONS[0]).component;
  const [query, setQuery] = useState("");
  const visible = useMemo(() => {
    const q = query.trim().toLowerCase();
    return SECTIONS.filter((s) => shows("settings", s.id) && (!q || t(s.labelKey).toLowerCase().includes(q)));
  }, [query, t]);

  return (
    <Dialog open={open} title={t("settings.title")} onClose={onClose} wide>
      <div className="settings-body">
        <div className="settings-side">
          <input
            type="search"
            className="settings-search"
            value={query}
            placeholder={t("settings.search.placeholder")}
            aria-label={t("settings.search.placeholder")}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && visible.length > 0) {
                setActiveId(visible[0].id);
                setQuery("");
              }
            }}
          />
          <nav className="settings-nav" aria-label={t("settings.nav.aria")}>
            {visible.map((s) => (
              <button
                key={s.id}
                type="button"
                className={`settings-nav-item ${s.id === activeId ? "active" : ""}`}
                aria-current={s.id === activeId}
                onClick={() => setActiveId(s.id)}
              >
                {t(s.labelKey)}
              </button>
            ))}
            {visible.length === 0 && <p className="settings-nav-empty">{t("settings.search.empty")}</p>}
          </nav>
        </div>
        <div className="settings-content">
          <ActiveSection />
        </div>
      </div>
      <footer className="settings-footer">
        <Button onClick={onClose}>{t("common.close")}</Button>
      </footer>
    </Dialog>
  );
}
