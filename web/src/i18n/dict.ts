// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/** Dictionaries per namespace. To add a namespace: create
 * `{pt,en,es}/<ns>.json` and add the three imports below.
 * `pt` is the source — the `Key` type comes from its keys (a wrong key does not compile). */
import ptCommon from "./pt/common.json";
import ptShell from "./pt/shell.json";
import ptAuth from "./pt/auth.json";
import ptChat from "./pt/chat.json";
import ptSessions from "./pt/sessions.json";
import ptVault from "./pt/vault.json";
import ptCalendar from "./pt/calendar.json";
import ptKanban from "./pt/kanban.json";
import ptWorkflows from "./pt/workflows.json";
import ptDashboards from "./pt/dashboards.json";
import ptKb from "./pt/kb.json";
import ptMind from "./pt/mind.json";
import ptSkills from "./pt/skills.json";
import ptApps from "./pt/apps.json";
import ptAdmin from "./pt/admin.json";
import ptOrg from "./pt/org.json";
import ptApi from "./pt/api.json";
import ptSettings from "./pt/settings.json";
import ptErr from "./pt/err.json";
import ptNotifications from "./pt/notifications.json";
import ptCollab from "./pt/collab.json";
import ptBackup from "./pt/backup.json";
import ptMeetings from "./pt/meetings.json";
import enCommon from "./en/common.json";
import enShell from "./en/shell.json";
import enAuth from "./en/auth.json";
import enChat from "./en/chat.json";
import enSessions from "./en/sessions.json";
import enVault from "./en/vault.json";
import enCalendar from "./en/calendar.json";
import enKanban from "./en/kanban.json";
import enWorkflows from "./en/workflows.json";
import enDashboards from "./en/dashboards.json";
import enKb from "./en/kb.json";
import enMind from "./en/mind.json";
import enSkills from "./en/skills.json";
import enApps from "./en/apps.json";
import enAdmin from "./en/admin.json";
import enOrg from "./en/org.json";
import enApi from "./en/api.json";
import enSettings from "./en/settings.json";
import enErr from "./en/err.json";
import enNotifications from "./en/notifications.json";
import enCollab from "./en/collab.json";
import enBackup from "./en/backup.json";
import enMeetings from "./en/meetings.json";
import esCommon from "./es/common.json";
import esShell from "./es/shell.json";
import esAuth from "./es/auth.json";
import esChat from "./es/chat.json";
import esSessions from "./es/sessions.json";
import esVault from "./es/vault.json";
import esCalendar from "./es/calendar.json";
import esKanban from "./es/kanban.json";
import esWorkflows from "./es/workflows.json";
import esDashboards from "./es/dashboards.json";
import esKb from "./es/kb.json";
import esMind from "./es/mind.json";
import esSkills from "./es/skills.json";
import esApps from "./es/apps.json";
import esAdmin from "./es/admin.json";
import esOrg from "./es/org.json";
import esApi from "./es/api.json";
import esSettings from "./es/settings.json";
import esErr from "./es/err.json";
import esNotifications from "./es/notifications.json";
import esCollab from "./es/collab.json";
import esBackup from "./es/backup.json";
import esMeetings from "./es/meetings.json";
import type { Lang } from "./config";

export type Entry = string | string[];
export type Dict = Record<string, Entry>;

const pt = { ...ptCommon, ...ptShell, ...ptAuth, ...ptChat, ...ptSessions, ...ptVault, ...ptCalendar, ...ptKanban, ...ptWorkflows, ...ptDashboards, ...ptKb, ...ptMind, ...ptSkills, ...ptApps, ...ptAdmin, ...ptOrg, ...ptApi, ...ptSettings, ...ptErr, ...ptNotifications, ...ptCollab, ...ptBackup, ...ptMeetings };
const en: Dict = { ...enCommon, ...enShell, ...enAuth, ...enChat, ...enSessions, ...enVault, ...enCalendar, ...enKanban, ...enWorkflows, ...enDashboards, ...enKb, ...enMind, ...enSkills, ...enApps, ...enAdmin, ...enOrg, ...enApi, ...enSettings, ...enErr, ...enNotifications, ...enCollab, ...enBackup, ...enMeetings };
const es: Dict = { ...esCommon, ...esShell, ...esAuth, ...esChat, ...esSessions, ...esVault, ...esCalendar, ...esKanban, ...esWorkflows, ...esDashboards, ...esKb, ...esMind, ...esSkills, ...esApps, ...esAdmin, ...esOrg, ...esApi, ...esSettings, ...esErr, ...esNotifications, ...esCollab, ...esBackup, ...esMeetings };

export const DICTS: Record<Lang, Dict> = { pt, en, es };

/** Every key present in the source dictionary (includes those with a plural suffix). */
export type Key = keyof typeof pt & string;
type PluralSuffix = "zero" | "one" | "two" | "few" | "many" | "other";
/** "Base" key: `foo_one`/`foo_other` can also be called as `foo` with `{n}`. */
export type BaseKey = Key extends infer K
  ? K extends `${infer B}_${PluralSuffix}` ? B : K
  : never;
export type AnyKey = Key | BaseKey;
