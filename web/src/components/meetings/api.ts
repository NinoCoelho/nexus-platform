// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Client of the worker's /meetings routes (through the gateway).
import { api } from "../../api";
import { getLang } from "../../i18n";
import { appFetch, httpError } from "../apps/http";

export interface MeetingSummary {
  id: string;
  title: string;
  started: string;
  topic: string;
  profile: string;
  duration_s: number;
  tags: string[];
  has_note: boolean;
  snippet?: string;
}
export interface Meeting extends MeetingSummary {
  folder: string;
  transcript: string;
  note: string;
  actions: string;
  artifacts: { label: string; path: string }[];
  captures: string[];
  can_undo_note: boolean;
}
export interface ActionItem { title: string; owner?: string; due?: string; context?: string }
export interface Targets {
  boards: { path: string; title: string; lanes: { id: string; title: string }[] }[];
  calendars: { path: string; title: string }[];
}
export interface Profile { id: string; name: string; summary?: string }

const at = (id: string) => `/api/meetings/${encodeURIComponent(id)}`;

export const meetings = {
  list: (q: string, tag: string) =>
    api<{ meetings: MeetingSummary[]; tags: string[] }>("GET", `/api/meetings?${new URLSearchParams({ q, tag })}`),
  read: (id: string) => api<Meeting>("GET", at(id)),
  update: (id: string, patch: { title?: string; tags?: string[] }) => api<Meeting>("PATCH", at(id), patch),
  remove: (id: string) => api("DELETE", at(id)),
  redo: (id: string, instructions: string) => api<Meeting>("POST", `${at(id)}/report`, { instructions }),
  undo: (id: string) => api<Meeting>("POST", `${at(id)}/report/undo`),
  extract: (id: string) => api<{ items: ActionItem[] }>("POST", `${at(id)}/actions/extract`),
  targets: () => api<Targets>("GET", "/api/meetings/targets"),
  send: (body: { meeting_id: string; items: ActionItem[]; board?: string; lane?: string; calendar?: string }) =>
    api<{ cards: number; events: number; errors: string[] }>("POST", "/api/meetings/actions", body),
  profiles: () => api<{ profiles: Profile[] }>("GET", `/api/meetings/profiles?${new URLSearchParams({ lang: getLang() })}`).then((r) => r.profiles),

  async exportZip(id: string): Promise<Blob> {
    const res = await appFetch(`${at(id)}/export`);
    if (!res.ok) throw await httpError(res);
    return res.blob();
  },
  async importZip(file: File): Promise<Meeting> {
    const form = new FormData();
    form.append("file", file);
    const res = await appFetch("/api/meetings/import", { method: "POST", body: form });
    if (!res.ok) throw await httpError(res);
    return res.json();
  },
};
