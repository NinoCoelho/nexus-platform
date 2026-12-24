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

/** Paired satellite (`GET /api/satellite/devices`). */
export type SatelliteDevice = {
  device_id: string;
  name: string;
  /** Name the agent uses in `target` (unique per account, editable). */
  alias: string;
  tags: string[];
  default: boolean;
  os: string | null;
  hostname: string | null;
  tools: string[];
  allowed_roots: string[];
  /** Local sensors announced by the satellite (name/kind/metric only; empty on old satellites). */
  sensors?: { name: string; kind: string; metric: string }[];
  /** Modes declared by the satellite (refusal is always local to the machine). */
  read_only: boolean;
  unattended: boolean;
  /** Profile declared by the satellite in hello (interactive | autonomous | observer). */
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

/** Paired Chrome extension (`GET /ext/devices`). */
export type ChromeDevice = {
  device_id: string; name: string; created_at: string; last_seen: string | null;
  /** Installed extension version (reported by the extension itself when renewing access). */
  client_version?: string | null;
};

/** Package the server offers at /downloads/chrome. */
export type ChromePackage = { version: string; filename: string; size: number };
/** null = server without a package (or without the route): the UI just hides the version block. */
export const fetchChromePackage = async (): Promise<ChromePackage | null> => {
  try {
    const r = await api<unknown>("GET", "/downloads/chrome/info");
    const o = r as Partial<ChromePackage> | null;
    return o && typeof o.version === "string" ? (o as ChromePackage) : null;
  } catch {
    return null;
  }
};

/** a < b, comparing "1.0.9" < "1.0.10" number by number. */
export function versionLess(a: string, b: string): boolean {
  const pa = a.split(".").map(Number), pb = b.split(".").map(Number);
  for (let i = 0; i < Math.max(pa.length, pb.length); i++) {
    const x = pa[i] ?? 0, y = pb[i] ?? 0;
    if (x !== y) return x < y;
  }
  return false;
}

/** Always an array: a gateway without the route (or a proxy returning HTML) must not crash the screen. */
export const fetchChromeDevices = async (): Promise<ChromeDevice[]> => {
  const r = await api<unknown>("GET", "/ext/devices");
  return Array.isArray(r) ? (r as ChromeDevice[]) : [];
};
export const revokeChromeDevice = (id: string) =>
  api<{ ok: boolean }>("DELETE", `/ext/devices/${encodeURIComponent(id)}`);
/** Step-up: checks the password of the already logged-in user and returns a short ticket (does not open a session). */
export const fetchReauthMethods = () => api<{ oidc: boolean; label: string }>("GET", "/ext/reauth/methods");
export const beginEntraReauth = () => api<{ flow_id: string; url: string }>("POST", "/ext/reauth/oidc");
export const pollEntraReauth = (flowId: string) =>
  api<{ status: "pending" | "done"; ticket: string; expires_at: string }>("POST", `/ext/reauth/oidc/${flowId}`);

export const reauthForPairing = (password: string) =>
  api<{ ticket: string; expires_at: string }>("POST", "/ext/reauth", { password });
export const createChromePairCode = (ticket: string) =>
  api<{ code: string; expires_at: string }>("POST", "/ext/pair-code", { ticket });

/** Satellite: single-use invite (requires the password ticket). The permanent token never leaves here. */
export type SatelliteInviteIdentity = { alias?: string; tags?: string[]; make_default?: boolean };
export type SatelliteInvite = {
  deep_link: string;
  code: string;
  server: string;
  expires_at: string;
  /** Invite status (to close only on the NEW device, not on any connected one). */
  invite_id: string;
};
export const createSatellitePairCode = (ticket: string, identity: SatelliteInviteIdentity = {}) =>
  api<SatelliteInvite>("POST", "/api/satellite/pair-code", { ticket, ...identity });

/** Invite status: active | consumed | expired (+ device that consumed it). */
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
/** `qr` already embeds address + code: the screen only draws it, never shows it as text. */
export const createMobilePairQr = (ticket: string) =>
  api<{ qr: string; expires_at: string }>("POST", "/mobile/pair-code", { ticket });
