// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Shared state of the data-mapping UI: what a step can read (provided by StepDrawer) and which
// text field last had focus (so a click in the data panel knows where to insert).
import { createContext, useContext } from "react";
import { type DataSource, type PathIndex, pathIndex } from "./variables.ts";

export interface DataMap { sources: DataSource[]; index: PathIndex; paths: string[] }

export const DataMapContext = createContext<DataMap | null>(null);
export const useDataMap = () => useContext(DataMapContext);

export function buildDataMap(sources: DataSource[]): DataMap {
  return { sources, index: pathIndex(sources), paths: sources.flatMap((s) => s.paths.map((p) => p.path)) };
}

/** MIME type carried by dragged data nodes (`text/plain` carries the same token as a fallback). */
export const DRAG_TYPE = "text/x-wf-var";

let active: { owner: object; insert: (token: string) => void } | null = null;
export function setActiveField(owner: object, insert: (token: string) => void) { active = { owner, insert }; }
export function clearActiveField(owner: object) { if (active?.owner === owner) active = null; }
/** Insert into the last focused rich field; false when there is none. */
export function insertIntoActive(token: string): boolean {
  if (!active) return false;
  active.insert(token);
  return true;
}
export function hasActiveField(): boolean { return active !== null; }
