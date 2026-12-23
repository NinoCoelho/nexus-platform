// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/**
 * Client for the engine's `/vault/calendar*` routes (via the authenticated
 * gateway, through the `api` helper from `../../api`). Each calendar is a vault .md with
 * `calendar-plugin: basic` in the frontmatter.
 */
import { api } from "../../api";
import { errorMessage } from "../../i18n";

export type EventStatus = "scheduled" | "triggered" | "done" | "failed" | "missed" | "cancelled";
export type EventTrigger = "on_start" | "off";

export interface CalendarEvent {
  id: string;
  title: string;
  /** UTC ISO ("...Z") or "YYYY-MM-DD" for all-day. */
  start: string;
  end?: string;
  body?: string;
  status: EventStatus;
  trigger?: EventTrigger | null;
  rrule?: string | null;
  session_id?: string | null;
  all_day?: boolean;
  fire_from?: string | null;
  fire_to?: string | null;
  fire_every_min?: number | null;
  model?: string | null;
  /** "agent", "user" ou "agent,user". */
  assignee?: string | null;
  /** E-mails of other people this event is assigned to. */
  people?: string[];
  /** @handle (no "@") of the bot that runs the event when it fires. */
  bot?: string | null;
  remind_before_min?: number | null;
  completed_occurrences?: string[];
  /** Human completion: latest completion (ISO UTC) and who did it. */
  completed_at?: string;
  completed_by?: string;
  /** Presentes nas consultas por janela. */
  completed?: boolean;
  occurrence_start?: string;
  path?: string;
  calendar_title?: string;
}

export interface CalendarSummary {
  path: string;
  title: string;
  timezone: string;
  auto_trigger: boolean;
  event_count: number;
  color?: string | null;
}

export interface CalendarFile {
  path: string;
  title: string;
  calendar_prompt?: string | null;
  timezone?: string;
  auto_trigger?: boolean;
  default_duration_min?: number;
  color?: string | null;
}

/** Body to create an event. */
export interface NewEvent {
  title: string;
  start: string;
  end?: string;
  body?: string;
  trigger?: EventTrigger;
  rrule?: string;
  all_day?: boolean;
  status?: EventStatus;
  fire_from?: string;
  fire_to?: string;
  fire_every_min?: number;
  model?: string;
  assignee?: string;
  people?: string[];
  bot?: string;
  remind_before_min?: number | null;
}

export type EventPatch = Partial<{
  title: string;
  body: string;
  start: string;
  end: string | null;
  status: EventStatus;
  trigger: EventTrigger | "";
  rrule: string | null;
  all_day: boolean;
  fire_from: string | null;
  fire_to: string | null;
  fire_every_min: number | null;
  model: string | null;
  assignee: string | null;
  people: string[];
  /** Empty string clears. */
  bot: string;
  remind_before_min: number | null;
  complete_occurrence: string;
  uncomplete_occurrence: string;
}>;

/** Readable message of an API error (uses FastAPI's `detail` when present). */
export const errMsg = errorMessage;

const q = encodeURIComponent;

export async function listCalendars(): Promise<CalendarSummary[]> {
  const r = await api<{ calendars: CalendarSummary[] }>("GET", "/api/vault/calendar/list");
  return r.calendars ?? [];
}

export function createCalendar(path: string, title: string): Promise<CalendarFile> {
  return api("POST", "/api/vault/calendar", { path, title });
}

export function getCalendar(path: string): Promise<CalendarFile> {
  return api("GET", `/api/vault/calendar?path=${q(path)}`);
}

export function patchCalendar(
  path: string,
  updates: { title?: string; prompt?: string; timezone?: string; auto_trigger?: boolean; default_duration_min?: number; color?: string | null },
): Promise<CalendarFile> {
  return api("PATCH", `/api/vault/calendar?path=${q(path)}`, updates);
}

/** Deletes the calendar's .md file (generic vault file route). */
export async function deleteCalendar(path: string): Promise<void> {
  await api("DELETE", `/api/vault/file?path=${q(path)}`);
}

export async function queryEvents(from: string, to: string): Promise<CalendarEvent[]> {
  const r = await api<{ events: CalendarEvent[] }>(
    "GET",
    `/api/vault/calendar/events?from=${q(from)}&to=${q(to)}`,
  );
  return Array.isArray(r.events) ? r.events : [];
}

export function addEvent(path: string, body: NewEvent): Promise<CalendarEvent> {
  return api("POST", `/api/vault/calendar/events?path=${q(path)}`, body);
}

export function patchEvent(path: string, id: string, updates: EventPatch): Promise<CalendarEvent> {
  return api("PATCH", `/api/vault/calendar/events/${q(id)}?path=${q(path)}`, updates);
}

export async function deleteEvent(path: string, id: string): Promise<void> {
  await api("DELETE", `/api/vault/calendar/events/${q(id)}?path=${q(path)}`);
}

export function fireEvent(path: string, id: string): Promise<{ session_id: string }> {
  return api("POST", `/api/vault/calendar/events/${q(id)}/fire?path=${q(path)}`);
}

/** Mark an event done; recurring events need the instance's UTC start (`occurrence_start`). */
export function completeEvent(path: string, id: string, occurrence?: string): Promise<CalendarEvent> {
  return api("POST", `/api/vault/calendar/events/${q(id)}/complete?path=${q(path)}`, { occurrence });
}

export function reopenEvent(path: string, id: string, occurrence?: string): Promise<CalendarEvent> {
  return api("POST", `/api/vault/calendar/events/${q(id)}/reopen?path=${q(path)}`, { occurrence });
}

/** Not-yet-completed events of a window that list `person` (e-mail) in `people`. */
export async function pendingEventsFor(person: string, from: string, to: string): Promise<CalendarEvent[]> {
  const r = await api<{ events: CalendarEvent[] }>("POST", "/api/vault/calendar/query", {
    from, to, person, completed: false, limit: 200,
  });
  return Array.isArray(r.events) ? r.events : [];
}
