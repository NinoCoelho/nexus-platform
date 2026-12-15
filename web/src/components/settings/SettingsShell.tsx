// Shell do diálogo de configurações — nav de seções + render da seção ativa.
//
// Ponto de extensão: crescer = acrescentar uma entrada no array SECTIONS
// (o componente da seção busca os próprios dados; o shell não busca nada).
// Desktop usa nav lateral; em largura estreita a nav vira chips (CSS em
// app.css, bloco "settings shell").

import { useState, type ComponentType } from "react";

import { Button } from "../Button";
import { Dialog } from "../ui";
import { CredentialsSection } from "./sections/CredentialsSection";
import { DevicesSection } from "./sections/DevicesSection";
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
  label: string;
  component: ComponentType;
}

// Modelos/provedores são do admin (gateway) — não entram aqui.
const SECTIONS: SettingsSectionEntry[] = [
  { id: "credentials", label: "Credenciais", component: CredentialsSection },
  { id: "skills", label: "Skills", component: SkillsSection },
  { id: "devices", label: "Dispositivos", component: DevicesSection },
  { id: "terminal", label: "Terminal", component: TerminalWorkspaceSection },
  { id: "appearance", label: "Aparência", component: AppearanceSection },
  { id: "agent", label: "Agente", component: AgentSection },
  { id: "search", label: "Busca", component: SearchSection },
  { id: "voice", label: "Voz", component: TranscriptionSection },
  { id: "vault-history", label: "Histórico do vault", component: VaultHistorySection },
  { id: "notifications", label: "Notificações", component: NotificationsSection },
  { id: "shortcuts", label: "Atalhos", component: ShortcutsSection },
  { id: "about", label: "Sobre", component: AboutSection },
];

export function SettingsShell({ open, onClose }: { open: boolean; onClose: () => void }) {
  const [activeId, setActiveId] = useState(SECTIONS[0].id);
  const ActiveSection = (SECTIONS.find((s) => s.id === activeId) ?? SECTIONS[0]).component;

  return (
    <Dialog open={open} title="Configurações" onClose={onClose} wide>
      <div className="settings-body">
        <nav className="settings-nav" aria-label="Seções das configurações">
          {SECTIONS.map((s) => (
            <button
              key={s.id}
              type="button"
              className={`settings-nav-item ${s.id === activeId ? "active" : ""}`}
              aria-current={s.id === activeId}
              onClick={() => setActiveId(s.id)}
            >
              {s.label}
            </button>
          ))}
        </nav>
        <div className="settings-content">
          <ActiveSection />
        </div>
      </div>
      <footer className="settings-footer">
        <Button onClick={onClose}>Fechar</Button>
      </footer>
    </Dialog>
  );
}
