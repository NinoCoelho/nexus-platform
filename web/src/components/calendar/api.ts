/**
 * Cliente das rotas `/vault/calendar*` do engine (via gateway, autenticado
 * pelo helper `api` de `../../api`). Cada calendário é um .md do vault com
 * `calendar-plugin: basic` no frontmatter.
 */
import { ApiError, api } from "../../api";

export type EventStatus = "scheduled" | "triggered" | "done" | "failed" | "missed" | "cancelled";
export type EventTrigger = "on_start" | "off";

export interface CalendarEvent {
  id: string;
  title: string;
  /** UTC ISO ("...Z") ou "YYYY-MM-DD" para dia inteiro. */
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
  remind_before_min?: number | null;
  completed_occurrences?: string[];
  /** Presentes nas consultas por janela. */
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

/** Corpo para criar evento. */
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
  remind_before_min: number | null;
  complete_occurrence: string;
  uncomplete_occurrence: string;
}>;

/** Mensagem legível de um erro da API (usa `detail` do FastAPI quando houver). */
export function errMsg(e: unknown): string {
  if (e instanceof ApiError) {
    const b = e.body as { detail?: unknown } | null;
    if (b && typeof b === "object" && typeof b.detail === "string") return b.detail;
    return `Erro ${e.status}`;
  }
  return e instanceof Error ? e.message : String(e);
}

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

/** Apaga o arquivo .md do calendário (rota genérica de arquivo do vault). */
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
