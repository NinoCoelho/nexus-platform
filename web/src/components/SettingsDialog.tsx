// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// User settings — extensible shell of sections.
//
// Stable entry point of the dialog (props open/onClose — App.tsx does not
// change). The layout and sections live in settings/SettingsShell.tsx: the
// sections array is there, and growing = adding an entry.

import "../styles/settings.css";
import { SettingsShell } from "./settings/SettingsShell";

export function SettingsDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  return <SettingsShell open={open} onClose={onClose} />;
}
