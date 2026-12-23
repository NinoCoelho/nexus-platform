// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Pure helpers for the "connect a computer" dialog: OS detection, installer choice, one-liner.

export type DeviceOs = "macos" | "linux" | "windows";
export type DlFile = { filename: string; size: number; url: string; platform: string };

export function detectOs(ua: string): DeviceOs {
  if (/windows/i.test(ua)) return "windows";
  if (/mac/i.test(ua)) return "macos";
  if (/linux|x11|cros/i.test(ua)) return "linux";
  return "macos";
}

/** The Mac installer: prefers the .dmg over .app.tar.gz. */
export function macInstaller(files: DlFile[]): DlFile | null {
  const mac = files.filter((f) => f.platform === "macos");
  return mac.find((f) => f.filename.endsWith(".dmg")) ?? mac[0] ?? null;
}

/** Linux binaries for manual install (not install.sh). */
export function linuxBinaries(files: DlFile[]): DlFile[] {
  return files.filter((f) => f.platform === "linux" && f.filename !== "install.sh");
}

export const hasInstallScript = (files: DlFile[]): boolean => files.some((f) => f.filename === "install.sh");

export function linuxOneLiner(server: string, code: string): string {
  return `curl -fsSL ${server}/download/satellite/install.sh | sudo sh -s -- --server ${server} --code ${code}`;
}
