// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Configurações do usuário — shell extensível de seções.
//
// Ponto de entrada estável do diálogo (props open/onClose — App.tsx não
// muda). O layout e as seções vivem em settings/SettingsShell.tsx: lá
// fica o array de seções, e crescer = acrescentar uma entrada.

import "../styles/settings.css";
import { SettingsShell } from "./settings/SettingsShell";

export function SettingsDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  return <SettingsShell open={open} onClose={onClose} />;
}
