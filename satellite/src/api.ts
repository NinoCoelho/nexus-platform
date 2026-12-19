// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Ponte com o backend Rust (comandos Tauri) + dados de exemplo fora do Tauri,
// usados só para desenvolver/inspecionar a UI num navegador comum (?mock=...).
import { invoke as tauriInvoke } from "@tauri-apps/api/core";
import { listen as tauriListen } from "@tauri-apps/api/event";

export type ConnState = "unpaired" | "connecting" | "connected" | "disconnected" | "paused" | "update_required";

export interface Status {
  state: ConnState;
  server: string | null;
  device_id: string | null;
  device_name: string;
  latency_ms: number | null;
  app_version: string;
  protocol_version: number;
  min_app_version: string | null;
  last_error: string | null;
  awaiting_confirmation: number;
  running_calls: number;
  catalog: string[];
}

export interface Confirm {
  id: string;
  call_id: string;
  tool: string;
  command: string;
  destination: string;
  cwd: string | null;
  reason: "parked" | "local_strict";
  can_trust: boolean;
  created_at: string;
  queued_offline: boolean;
}

export interface Activity {
  ts: string;
  call_id: string;
  tool: string;
  summary: string;
  outcome: "ok" | "erro" | "negado" | "cancelado" | "tempo_esgotado";
  duration_ms: number;
}

/** Identidade/credencial do dispositivo (`get_identity`): nada secreto. */
export type Identity = { alias: string | null; profile: "interactive" | "autonomous" | "observer"; credential: "rotating" | "permanent" | "none"; signed: "enforced" | "off" };

/** Permissões do controle do desktop (`desktop_permissions`); só o macOS tem o que conceder. */
export type DesktopPerms = { platform: "macos" | "windows" | "other"; screen: boolean; input: boolean };

/** Modo ausente (`away_status`): aprovações remotas + só os apps da lista, por prazo. */
export type AwayStatus = { active: boolean; until: string | null; apps: string[] };

/** Política local de comandos do perfil autônomo (`get_policy_status`). */
export type PolicyStatus = { state: "absent" | "loaded" | "broken"; rules: number; detail: string };

/** Scripts pinados por hash (`list_scripts`). */
export type ScriptsData = {
  approved: { path: string; sha256: string; args: string; approved_at: string }[];
  pending: { path: string; sha256: string; size: number; first_seen: string; last_seen: string; count: number }[];
};

export interface Settings {
  server: string | null;
  device_name: string;
  allowed_dirs: string[];
  trusted_dirs: string[];
  confirm_live_mutable: boolean;
  /** Modo sem supervisão: comandos ao vivo rodam sem confirmar; fila offline é recusada. */
  unattended: boolean;
  /** Modo só leitura: só consultas; recusa terminal, escrita e navegador. */
  read_only: boolean;
  autostart: boolean;
  paused: boolean;
  /** legado (não usado) */
  lang: string;
  /** Idioma da conta cacheado pelo Rust (`pt`|`en`|`es`); null = seguir o dispositivo. */
  account_lang: string | null;
  /** Passo a passo inicial concluído (ou dispensado). */
  onboarded: boolean;
}

export interface AppInfo {
  version: string;
  data_dir: string;
  logs_dir: string;
  platform: string;
}

const inTauri = "__TAURI_INTERNALS__" in window;
const params = new URLSearchParams(location.search);
export const mockMode = inTauri ? "" : params.get("mock") || "connected";

const mockStatus = (): Status => ({
  state: mockMode === "unpaired" ? "unpaired" : mockMode === "paused" ? "paused" : "connected",
  server: mockMode === "unpaired" ? null : "https://nexus.adimax.com.br",
  device_id: mockMode === "unpaired" ? null : "dev-3f9c1a07b2",
  device_name: "MacBook Pro de Ana",
  latency_ms: 38,
  app_version: "0.1.0",
  protocol_version: 1,
  min_app_version: "0.1.0",
  last_error: null,
  awaiting_confirmation: mockMode === "pending" ? 2 : 0,
  running_calls: 0,
  catalog: ["terminal", "terminal_job", "filesystem", "browser", "agent_delegate"],
});

const mockConfirms = (): Confirm[] =>
  mockMode !== "pending"
    ? []
    : [
        {
          id: "c1", call_id: "9f1c", tool: "terminal",
          command: "cd packages/api && pnpm install --frozen-lockfile && pnpm test -- --run \"auth\"",
          destination: "Este computador (MacBook Pro de Ana)", cwd: "/Users/ana/Projetos/nexus-api",
          reason: "parked", can_trust: false, created_at: new Date().toISOString(), queued_offline: true,
        },
        {
          id: "c2", call_id: "a210", tool: "filesystem", command: "write src/config.ts (412 bytes)",
          destination: "Este computador (MacBook Pro de Ana)", cwd: "/Users/ana/Projetos/nexus-api/src",
          reason: "local_strict", can_trust: true, created_at: new Date().toISOString(), queued_offline: false,
        },
      ];

const mockActivity = (): Activity[] => {
  const t = (m: number) => new Date(Date.now() - m * 60000).toISOString();
  return [
    { ts: t(2), call_id: "1", tool: "terminal", summary: "git status --short", outcome: "ok", duration_ms: 84 },
    { ts: t(9), call_id: "2", tool: "terminal_job", summary: "pnpm dev --port 5173", outcome: "ok", duration_ms: 12 },
    { ts: t(31), call_id: "3", tool: "terminal", summary: "rm -rf node_modules", outcome: "negado", duration_ms: 4100 },
    { ts: t(58), call_id: "4", tool: "filesystem", summary: "read README.md (0 bytes)", outcome: "ok", duration_ms: 3 },
    { ts: t(120), call_id: "5", tool: "terminal", summary: "sleep 3600", outcome: "tempo_esgotado", duration_ms: 600000 },
  ];
};

const mockSettings = (): Settings => ({
  server: "https://nexus.adimax.com.br", device_name: "MacBook Pro de Ana",
  allowed_dirs: ["/Users/ana/Projetos", "/Users/ana/Documentos/contratos"],
  trusted_dirs: ["/Users/ana/Projetos/nexus-api"],
  confirm_live_mutable: true, unattended: false, read_only: false, autostart: true, paused: false, lang: "pt-BR",
  account_lang: params.get("lang"), onboarded: params.get("onb") !== "0",
});

export async function call<T>(cmd: string, args?: Record<string, unknown>): Promise<T> {
  if (inTauri) return tauriInvoke<T>(cmd, args);
  switch (cmd) {
    case "get_status": return mockStatus() as T;
    case "get_confirms": return mockConfirms() as T;
    case "get_activity": return mockActivity() as T;
    case "get_settings": return mockSettings() as T;
    case "get_identity": return { alias: "macbook-ana", profile: "interactive", credential: "rotating", signed: "enforced" } as T;
    case "app_info": return { version: "0.1.0", data_dir: "~/Library/Application Support/br.com.opex.nexus-platform.satellite", logs_dir: "…/logs", platform: "macos" } as T;
    case "pending_link": return (mockMode === "link" ? "https://nexus.adimax.com.br" : null) as T;
    default: return undefined as T;
  }
}

export async function on<T>(event: string, fn: (payload: T) => void): Promise<void> {
  if (inTauri) await tauriListen<T>(event, (e) => fn(e.payload));
}
