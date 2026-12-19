// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { api } from "../../api";
import { fmtNumber } from "../../i18n";

/** Resposta de `GET /api/satellite/download`. */
export type SatelliteDownload = {
  available: boolean;
  version: string;
  min_app_version: string;
  files: { filename: string; size: number; url: string; platform: string }[];
};

/** Satélite pareado (`GET /api/satellite/devices`). */
export type SatelliteDevice = {
  device_id: string;
  name: string;
  /** Nome que o agente usa em `target` (único por conta, editável). */
  alias: string;
  tags: string[];
  default: boolean;
  os: string | null;
  hostname: string | null;
  tools: string[];
  allowed_roots: string[];
  /** Sensores locais anunciados pelo satélite (só nome/kind/metric; vazio em satélites antigos). */
  sensors?: { name: string; kind: string; metric: string }[];
  /** Modos declarados pelo satélite (a recusa é sempre local à máquina). */
  read_only: boolean;
  unattended: boolean;
  /** Perfil declarado pelo satélite no hello (interactive | autonomous | observer). */
  profile: "interactive" | "autonomous" | "observer" | "edge";
  /** Quando o refresh vence (ISO); depois disso o app precisa parear de novo. Null = token permanente. */
  refresh_expires_at: string | null;
  last_seen: string;
  connected: boolean;
};

export type SatelliteProfile = { alias?: string; tags?: string[]; default?: boolean };

export const fetchSatelliteDownload = () => api<SatelliteDownload>("GET", "/api/satellite/download");
export const fetchSatelliteDevices = () => api<SatelliteDevice[]>("GET", "/api/satellite/devices");
export const updateSatelliteDevice = (id: string, body: SatelliteProfile) =>
  api<{ device: SatelliteDevice | null }>("PATCH", `/api/satellite/devices/${encodeURIComponent(id)}`, body);
export const revokeSatelliteDevice = (id: string) =>
  api<{ revoked: boolean }>("DELETE", `/api/satellite/devices/${encodeURIComponent(id)}`);

export function fmtMb(bytes: number): string {
  return `${fmtNumber(bytes / 1048576, { minimumFractionDigits: 1, maximumFractionDigits: 1 })} MB`;
}

/** Extensão do Chrome pareada (`GET /ext/devices`). */
export type ChromeDevice = {
  device_id: string; name: string; created_at: string; last_seen: string | null;
  /** Versão da extensão instalada (informada pela própria extensão ao renovar o acesso). */
  client_version?: string | null;
};

/** Pacote que o servidor oferece em /downloads/chrome. */
export type ChromePackage = { version: string; filename: string; size: number };
/** null = servidor sem pacote (ou sem a rota): a UI só esconde o bloco de versão. */
export const fetchChromePackage = async (): Promise<ChromePackage | null> => {
  try {
    const r = await api<unknown>("GET", "/downloads/chrome/info");
    const o = r as Partial<ChromePackage> | null;
    return o && typeof o.version === "string" ? (o as ChromePackage) : null;
  } catch {
    return null;
  }
};

/** a < b, comparando "1.0.9" < "1.0.10" número a número. */
export function versionLess(a: string, b: string): boolean {
  const pa = a.split(".").map(Number), pb = b.split(".").map(Number);
  for (let i = 0; i < Math.max(pa.length, pb.length); i++) {
    const x = pa[i] ?? 0, y = pb[i] ?? 0;
    if (x !== y) return x < y;
  }
  return false;
}

/** Sempre um array: um gateway sem a rota (ou um proxy que devolve HTML) não pode derrubar a tela. */
export const fetchChromeDevices = async (): Promise<ChromeDevice[]> => {
  const r = await api<unknown>("GET", "/ext/devices");
  return Array.isArray(r) ? (r as ChromeDevice[]) : [];
};
export const revokeChromeDevice = (id: string) =>
  api<{ ok: boolean }>("DELETE", `/ext/devices/${encodeURIComponent(id)}`);
/** Step-up: confere a senha de quem já está logado e devolve um tíquete curto (não abre sessão). */
export const reauthForPairing = (password: string) =>
  api<{ ticket: string; expires_at: string }>("POST", "/ext/reauth", { password });
export const createChromePairCode = (ticket: string) =>
  api<{ code: string; expires_at: string }>("POST", "/ext/pair-code", { ticket });

/** Satélite: convite de uso único (exige o tíquete da senha). O token permanente nunca sai aqui. */
export type SatelliteInviteIdentity = { alias?: string; tags?: string[]; make_default?: boolean };
export type SatelliteInvite = {
  deep_link: string;
  code: string;
  server: string;
  expires_at: string;
  /** Status do convite (p/ fechar só no device NOVO, não em qualquer connected). */
  invite_id: string;
};
export const createSatellitePairCode = (ticket: string, identity: SatelliteInviteIdentity = {}) =>
  api<SatelliteInvite>("POST", "/api/satellite/pair-code", { ticket, ...identity });

/** Status do convite: active | consumed | expired (+ device que consumiu). */
export type SatelliteInviteStatus = {
  status: "active" | "consumed" | "expired";
  expires_at: string;
  device_id?: string;
  device_alias?: string;
};
export const fetchSatelliteInviteStatus = (inviteId: string) =>
  api<SatelliteInviteStatus>("GET", `/api/satellite/invites/${encodeURIComponent(inviteId)}`);

/** iPhone pareado por QR (`GET /mobile/devices`). */
export type MobileDevice = ChromeDevice;
export const fetchMobileDevices = async (): Promise<MobileDevice[]> => {
  const r = await api<unknown>("GET", "/mobile/devices");
  return Array.isArray(r) ? (r as MobileDevice[]) : [];
};
export const revokeMobileDevice = (id: string) =>
  api<{ ok: boolean }>("DELETE", `/mobile/devices/${encodeURIComponent(id)}`);
/** `qr` já traz endereço + código embutidos: a tela só o desenha, nunca o mostra como texto. */
export const createMobilePairQr = (ticket: string) =>
  api<{ qr: string; expires_at: string }>("POST", "/mobile/pair-code", { ticket });
