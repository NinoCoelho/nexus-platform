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
