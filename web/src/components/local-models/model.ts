// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Pure rules of the local models screen (tested with node --test).

export interface LocalModel {
  id: string;
  label: string;
  repo: string;
  size: number;
  license: string;
  license_url: string;
  license_note: string;
  params_b: number;
  active_params_b: number;
  min_ram_gb: number;
  fits: boolean;
  experimental: boolean;
  recommended: boolean;
  linked: boolean;
  state: "absent" | "downloading" | "cancelled" | "error" | "ready";
  error: string | null;
  downloaded: number;
  in_use: boolean;
  loaded: boolean;
}

export interface LocalModelsView {
  unavailable: string | null;
  ram_gb: number;
  models: LocalModel[];
}

export type Action = "download" | "resume" | "cancel" | "use" | "remove";

/** What can be done now. An unavailable engine still lets the person free disk space. */
export function actions(m: LocalModel, view: LocalModelsView): Action[] {
  const usable = !view.unavailable && m.fits;
  if (m.state === "downloading") return ["cancel"];
  if (m.state === "ready") return [...(usable && !m.in_use ? (["use"] as const) : []), "remove"];
  if (m.linked) return ["remove"]; // its folder is gone: nothing to download
  const partial = m.downloaded > 0;
  const other = view.models.some((x) => x.state === "downloading");
  return [
    ...(usable && !other ? ([partial ? "resume" : "download"] as const) : []),
    ...(partial ? (["remove"] as const) : []),
  ];
}

/** Whole percent; 100 only when finished. */
export const percent = (m: LocalModel): number =>
  m.size ? Math.min(m.state === "ready" ? 100 : 99, Math.floor((m.downloaded / m.size) * 100)) : 0;

/** Decimal units, as Finder shows them. */
export function gigabytes(bytes: number, fmt: (n: number) => string): string {
  const gb = bytes / 1e9;
  return gb >= 0.1 || !bytes ? `${fmt(Number(gb.toFixed(1)))} GB` : `${fmt(Math.max(1, Math.round(bytes / 1e6)))} MB`;
}

/** Changes when the lists of models and providers below must be read again. */
export const catalogKey = (view: LocalModelsView): string =>
  view.models.filter((m) => m.state === "ready").map((m) => `${m.id}${m.in_use ? "*" : ""}`).join();
