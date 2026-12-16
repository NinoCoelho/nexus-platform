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
export type SatelliteDevice = { device_id: string; name: string; last_seen: string; connected: boolean };

export const fetchSatelliteDownload = () => api<SatelliteDownload>("GET", "/api/satellite/download");
export const fetchSatelliteDevices = () => api<SatelliteDevice[]>("GET", "/api/satellite/devices");
export const revokeSatelliteDevice = (id: string) =>
  api<{ revoked: boolean }>("DELETE", `/api/satellite/devices/${encodeURIComponent(id)}`);

export function fmtMb(bytes: number): string {
  return `${fmtNumber(bytes / 1048576, { minimumFractionDigits: 1, maximumFractionDigits: 1 })} MB`;
}

/** Extensão do Chrome pareada (`GET /ext/devices`). */
export type ChromeDevice = { device_id: string; name: string; created_at: string; last_seen: string | null };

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
