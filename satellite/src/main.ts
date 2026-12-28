// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import "@fontsource-variable/newsreader/opsz.css";
import "@fontsource-variable/newsreader/opsz-italic.css";
import "@fontsource-variable/ibm-plex-sans";
import "@fontsource/ibm-plex-mono/400.css";
import "./styles.css";
import { LANG_LABELS, LOCALES, getLang, matchLang, rich, setLanguage, t, type Key } from "./i18n";
import { applyEvent, beginTurn, classifyError, clearQueue, newChat, queueTurn, type ChatEvent, type PendingCtx, type TodoCard } from "./chat.ts";
import { renderMd } from "./md.ts";
import { VoiceCall } from "./voice-call.ts";
import { MeetingCall, type MeetingWho } from "./meeting-call.ts";
import { classifyMeetingError, elapsedLabel, meetingContext, type Artifact, type InsightCard } from "./meeting.ts";
import { classifyVoiceError } from "./voice.ts";
import { keepScroll } from "./scroll.ts";
import { cmdMatches, parseCommand, applyPick, botLabel, botMatches, fileInsert, pickTrigger, route, type Bot } from "./route.ts";
import { call, on, mockMode, type Activity, type AppInfo, type Confirm, type AwayStatus, type DesktopPerms, type Identity, type LocalServer, type PolicyStatus, type ScriptsData, type Settings, type SttStatus, type Status, type Notice, type NoticeKind } from "./api";
import { Channel } from "@tauri-apps/api/core";

type View = "chat" | "status" | "notices" | "confirm" | "activity" | "settings";

const state = {
  view: "chat" as View,
  chat: newChat(),
  voice: null as VoiceCall | null,
  meeting: null as MeetingCall | null,
  /** first use: the consent notice is showing in the meeting bar */
  meetingAsk: false,
  /** the "who am I in this meeting" panel before a meeting starts (only when the vault has profiles) */
  meetingPick: null as null | { profiles: { id: string; name: string }[]; profile: string; context: string; paths: string },
  /** local transcription: the switch + model of this machine, and the download in progress (pct, or an error) */
  stt: null as SttStatus | null,
  sttDl: null as { pct: number } | { err: string } | null,
  /** the chat window is the maximized (resizable) one, not the tray popover */
  expanded: false,
  status: null as Status | null,
  confirms: [] as Confirm[],
  activity: [] as Activity[],
  notices: [] as Notice[],
  settings: null as Settings | null,
  policy: null as PolicyStatus | null,
  identity: null as Identity | null,
  perms: null as DesktopPerms | null,
  away: null as AwayStatus | null,
  awayError: "",
  scripts: null as ScriptsData | null,
  /** open preview: key `${path}|${sha256}` → text (or error) */
  preview: {} as Record<string, string>,
  info: null as AppInfo | null,
  link: null as string | null,
  /** standalone app: the server that ships inside it */
  local: { state: "starting" } as LocalServer,
  form: { server: "", code: "", error: "", busy: false },
  confirmUnpair: false,
  wiz: { step: Number(new URLSearchParams(location.search).get("step") ?? 0) },
};

const esc = (s: unknown) =>
  String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]!);
const app = document.getElementById("app")!;
const q = new URLSearchParams(location.search);

if (q.get("theme")) document.documentElement.dataset.theme = q.get("theme")!;

// ---- textos -----------------------------------------------------------------------------------
const STATE_DOT: Record<Status["state"], string> = {
  unpaired: "", connecting: "pause", connected: "on", disconnected: "warn", paused: "pause", update_required: "warn",
};
const STATES_WITH_LEDE = new Set<Status["state"]>(["connecting", "connected", "disconnected", "paused", "update_required"]);
const stateTitle = (st: Status["state"]) => t(`state.${st}.title` as Key);
const stateLede = (st: Status["state"]) => (STATES_WITH_LEDE.has(st) ? t(`state.${st}.lede` as Key) : "");
const TOOL_KEYS = new Set(["terminal", "terminal_job", "filesystem", "browser", "agent_delegate", "site_credentials", "site_credential_fill"]);
const OUTCOMES = new Set(["ok", "erro", "negado", "cancelado", "tempo_esgotado"]);
// An unknown tool name comes back as it came (we don't translate what isn't ours).
const toolLabel = (tool: string) => (TOOL_KEYS.has(tool) ? t(`tool.${tool}` as Key) : tool);
const outcomeLabel = (o: string) => (OUTCOMES.has(o) ? t(`outcome.${o}` as Key) : o);
const hhmm = (iso: string) => new Date(iso).toLocaleTimeString(LOCALES[getLang()], { hour: "2-digit", minute: "2-digit" });
const hostOf = (u: string | null) => { try { return new URL(u ?? "").host; } catch { return u ?? "—"; } };
const dur = (ms: number) => (ms < 1000 ? `${ms} ms` : ms < 60000 ? `${(ms / 1000).toFixed(1)} s` : `${Math.round(ms / 60000)} min`);

// ---- telas -------------------------------------------------------------------------------------
function pairView(): string {
  const f = state.form;
  if (state.link) {
    return `<main><h1>${esc(t("pair.link.title", { host: hostOf(state.link) }))}</h1>
      <p class="lede">${esc(t("pair.link.lede"))}</p>
      <div class="notice attn">${rich("pair.link.warn")}</div>
      <div class="actions"><button class="btn primary" data-act="link-ok" ${f.busy ? "disabled" : ""}>${esc(t("pair.link.ok"))}</button>
      <button class="btn" data-act="link-no">${esc(t("pair.link.no"))}</button></div>
      ${f.error ? `<div class="error">${esc(f.error)}</div>` : ""}</main>`;
  }
  return `<main class="pair"><h1>${rich("pair.title")}</h1>
    <p class="lede">${esc(t("pair.lede"))}</p>
    <ol class="steps"><li>${rich("pair.step1")}</li>
      <li>${rich("pair.step2")}</li></ol>
    <form id="pair-form" autocomplete="off">
      <label class="field"><span>${esc(t("pair.server"))}</span><input name="server" type="text" inputmode="url" placeholder="${esc(t("pair.serverPlaceholder"))}" value="${esc(f.server)}" spellcheck="false" /></label>
      <label class="field"><span>${esc(t("pair.code"))}</span><input name="code" class="mono" type="password" placeholder="${esc(t("pair.codePlaceholder"))}" value="${esc(f.code)}" spellcheck="false" /></label>
      ${f.error ? `<div class="error" role="alert">${esc(f.error)}</div>` : ""}
      <div class="actions"><button class="btn primary" type="submit" ${f.busy ? "disabled" : ""}>${esc(f.busy ? t("pair.busy") : t("pair.submit"))}</button></div>
    </form></main>`;
}

const standalone = (): boolean => !!state.info?.standalone;
const LOCAL_ERRORS = new Set(["port_in_use", "not_single_user"]);

/** Standalone app before its server is up: nothing to pair, only to wait (or a reason it failed). */
function localServerView(): string {
  const l = state.local;
  if (l.state !== "failed") {
    return `<main><h1>${esc(t("local.starting.title"))}</h1><p class="lede">${esc(t("local.starting.lede"))}</p></main>`;
  }
  const why = LOCAL_ERRORS.has(l.code) ? t(`local.failed.${l.code}` as Key) : t("local.failed.other");
  return `<main><h1>${esc(t("local.failed.title"))}</h1><p class="lede">${esc(why)}</p>
    <p class="small muted selectable">${esc(l.detail)}</p></main>`;
}

function statusView(s: Status): string {
  const n = s.awaiting_confirmation;
  const lat = s.latency_ms == null ? "—" : `${s.latency_ms} ms`;
  return `<main>
    ${n > 0 ? `<div class="notice attn">${rich("status.pending", { n })} <button class="link" data-view="confirm">${esc(t("status.pendingView"))}</button></div>` : ""}
    ${s.state === "update_required" && s.last_error ? `<div class="notice">${esc(s.last_error)}</div>` : ""}
    <h1>${esc(stateTitle(s.state))}</h1><p class="lede">${esc(stateLede(s.state))}</p>
    ${s.state === "disconnected" && s.last_error ? `<p class="small muted selectable">${esc(s.last_error)}</p>` : ""}
    <h2>${esc(t("status.connection"))}</h2>
    <dl>
      <div class="row"><dt>${esc(t("status.server"))}</dt><dd class="selectable">${esc(hostOf(s.server))}</dd></div>
      <div class="row"><dt>${esc(t("status.device"))}</dt><dd>${esc(s.device_name || "—")} <span class="mono muted selectable">${esc(s.device_id ?? "")}</span></dd></div>
      <div class="row"><dt>${esc(t("status.latency"))}</dt><dd>${esc(lat)}</dd></div>
      <div class="row"><dt>${esc(t("status.version"))}</dt><dd>${esc(s.app_version)} <span class="muted">· ${esc(t("status.protocol", { v: s.protocol_version }))}${s.min_app_version ? ` · ${esc(t("status.minVersion", { v: s.min_app_version }))}` : ""}</span></dd></div>
      <div class="row"><dt>${esc(t("status.tools"))}</dt><dd>${s.catalog.length ? s.catalog.map((c) => esc(toolLabel(c))).join(", ") : `<span class="muted">${esc(t("status.toolsWaiting"))}</span>`}</dd></div>
    </dl>
    <div class="actions">
      <button class="btn" data-act="pause">${esc(s.state === "paused" ? t("status.resume") : t("status.pause"))}</button>
      ${standalone() ? "" : state.confirmUnpair
        ? `<span class="muted small">${esc(t("status.unpairHint"))}</span> <button class="btn danger" data-act="unpair-yes">${esc(t("status.unpairYes"))}</button> <button class="link" data-act="unpair-no">${esc(t("status.unpairNo"))}</button>`
        : `<button class="link danger" data-act="unpair">${esc(t("status.unpair"))}</button>`}
    </div></main>`;
}

function confirmView(): string {
  if (!state.confirms.length)
    return `<main><h1>${esc(t("confirm.none"))}</h1><div class="empty" style="padding-top:8px"><p>${esc(t("confirm.noneBody"))}</p></div></main>`;
  const n = state.confirms.length;
  return `<main><h1>${esc(t("confirm.title", { n }))}</h1>
    <p class="lede">${esc(t("confirm.lede"))}</p><div style="margin-top:22px">
    ${state.confirms.map((c) => `<section class="ask" data-id="${esc(c.id)}">
      <div class="tool">${esc(toolLabel(c.tool))}</div>
      <pre class="cmd selectable">${esc(c.command)}</pre>
      <div class="meta"><span>${esc(t("confirm.destination"))}</span><span>${esc(c.destination)}</span><span>${esc(t("confirm.folder"))}</span><span class="mono selectable">${esc(c.cwd ?? "—")}</span></div>
      ${c.queued_offline ? `<div class="why">${esc(t("confirm.queued"))}</div>` : ""}
      <div class="actions"><button class="btn primary" data-dec="approve">${esc(t("confirm.approve"))}</button><button class="btn" data-dec="deny">${esc(t("confirm.deny"))}</button>
        <button class="link" data-dec="always" ${c.can_trust ? "" : "disabled"} title="${esc(c.can_trust ? t(c.tool.startsWith("desktop_") ? "confirm.alwaysSessionHint" : "confirm.alwaysHint") : t("confirm.alwaysOff"))}">${esc(t(c.tool.startsWith("desktop_") ? "confirm.alwaysSession" : "confirm.always"))}</button></div>
    </section>`).join("")}</div></main>`;
}

const NOTICE_KINDS: NoticeKind[] = ["enabled", "messages", "hitl", "failures", "alarms", "team", "confirms"];

function noticesView(): string {
  const head = `<h1>${esc(t("notices.title"))}</h1>`;
  if (!state.notices.length) return `<main>${head}<div class="empty"><p>${esc(t("notices.empty"))}</p></div></main>`;
  return `<main>${head}<p class="lede">${esc(t("notices.lede"))}</p>
    <div class="actions" style="margin-top:10px"><button class="btn" data-act="notices-read-all">${esc(t("notices.readAll"))}</button></div>
    <ul class="list" style="margin-top:12px">${state.notices.map((n) => `<li><span style="flex:1;min-width:0;overflow-wrap:anywhere"><strong>${esc(n.title)}</strong>${n.body ? `<p class="small muted">${esc(n.body.slice(0, 160))}</p>` : ""}</span>
      <button class="link" data-act="notice-open" data-id="${n.id}">${esc(t("notices.open"))}</button></li>`).join("")}</ul></main>`;
}

function activityView(): string {
  if (!state.activity.length)
    return `<main><h1>${esc(t("activity.title"))}</h1><div class="empty"><p>${esc(t("activity.empty"))}</p></div></main>`;
  return `<main><h1>${esc(t("activity.title"))}</h1><p class="lede">${esc(t("activity.lede"))}</p><div style="margin-top:22px">
    ${state.activity.map((a) => `<div class="act"><span class="t">${esc(hhmm(a.ts))}</span>
      <span class="s selectable" title="${esc(a.summary)}"><small>${esc(toolLabel(a.tool))}</small>${esc(a.summary)}</span>
      <span class="tag ${esc(a.outcome)}">${esc(outcomeLabel(a.outcome))} · ${esc(dur(a.duration_ms))}</span></div>`).join("")}</div></main>`;
}

/** `/` is how the standalone app stores "everything". */
const dirLabel = (d: string): string => (d === "/" ? t("local.wholeMac") : d);

/** Folder list; in the allowed-folders list the first is the default (where commands run without `cwd`). */
function dirList(list: string[], act: string, empty: string, withDefault: boolean): string {
  if (!list.length) return empty ? `<p class="hint">${esc(empty)}</p>` : "";
  return `<ul class="list">${list.map((d, i) => `<li><span class="mono selectable" title="${esc(d)}">${esc(dirLabel(d))}</span>
    ${withDefault ? (i === 0 ? `<span class="pill">${esc(t("settings.default"))}</span>` : `<button class="link" data-act="default-dir" data-path="${esc(d)}">${esc(t("settings.makeDefault"))}</button>`) : ""}
    <button class="link danger" data-act="${act}" data-path="${esc(d)}">${esc(t("settings.remove"))}</button></li>`).join("")}</ul>`;
}

function settingsView(st: Settings): string {
  const dirs = (list: string[], act: string, empty: string) => dirList(list, act, empty, act === "rm-dir");
  const tog = (id: string, on: boolean, label: string, hint: string) => `<div class="row"><div class="v"><div>${esc(label)}</div><p class="hint">${esc(hint)}</p></div><button class="toggle end" role="switch" aria-checked="${on}" aria-label="${esc(label)}" data-toggle="${id}"></button></div>`;
  return `<main><h1>${esc(t("settings.title"))}</h1>
    <h2>${esc(t("settings.dirs"))}</h2>
    <p class="hint" style="margin-bottom:8px">${esc(t(standalone() ? "local.dirsHelp" : "settings.dirsHelp"))}</p>
    ${dirs(st.allowed_dirs, "rm-dir", t("settings.dirsEmpty"))}
    <div class="actions" style="margin-top:14px"><button class="btn" data-act="add-dir">${esc(t("settings.addDir"))}</button></div>
    <h2>${esc(t("settings.notices"))}</h2>
    ${NOTICE_KINDS.map((k) => tog(`notice:${k}`, st.notices[k], t(`settings.notices.${k}` as Key), t(`settings.notices.${k}Hint` as Key))).join("")}
    <h2>${esc(t("settings.security"))}</h2>
    ${tog("confirm_live", st.confirm_live_mutable, t("settings.confirmLive"), t("settings.confirmLiveHint"))}
    ${tog("unattended", st.unattended, t("settings.unattended"), t("settings.unattendedHint"))}
    ${st.unattended ? policyRow() + scriptsBlock() : ""}
    ${permsBlock()}
    ${awayBlock()}
    ${tog("read_only", st.read_only, t("settings.readOnly"), t("settings.readOnlyHint"))}
    ${st.trusted_dirs.length ? `<p class="hint" style="margin-top:14px">${esc(t("settings.trusted"))}</p>${dirs(st.trusted_dirs, "rm-trusted", "")}` : ""}
    <h2>${esc(t("settings.device"))}</h2>
    ${identityRows()}
    <label class="field" style="margin-top:6px"><span>${esc(t("settings.name"))}</span><input name="device_name" type="text" value="${esc(st.device_name)}" maxlength="60" /></label>
    ${tog("autostart", st.autostart, t("settings.autostart"), t("settings.autostartHint"))}
    ${sttBlock(st)}
    <div class="row"><div class="k">${esc(t("settings.language"))}</div><div class="v">${esc(langValue(st))}</div></div>
    <div class="row"><div class="k">${esc(t("settings.redo"))}</div><div class="v"><button class="link" data-act="redo">${esc(t("settings.redoBtn"))}</button></div></div>
    <div class="row"><div class="k">${esc(t("settings.logs"))}</div><div class="v"><button class="link" data-act="logs">${esc(t("settings.openLogs"))}</button></div></div>
    <div class="row"><div class="k">${esc(t("settings.versionLabel"))}</div><div class="v muted">${esc(state.info?.version ?? "")} <span class="mono selectable">${esc(state.info?.data_dir ?? "")}</span></div></div>
  </main>`;
}

/** Meeting transcription on this computer: the switch, and the model of this machine (download / remove). */
function sttBlock(st: Settings): string {
  const s = state.stt;
  if (!s) return "";
  const dl = state.sttDl;
  const mb = Math.round(s.model.size / 1e6);
  let right: string;
  if (dl && "pct" in dl) right = `<span class="muted" id="stt-pct">${esc(t("settings.stt.downloading", { pct: String(dl.pct) }))}</span>`;
  else if (s.model.installed) right = `<span class="muted">${esc(t("settings.stt.installed"))}</span> <button class="link danger" data-act="stt-remove">${esc(t("settings.stt.remove"))}</button>`;
  else right = `<span class="muted">${esc(t("settings.stt.missing"))}</span> <button class="link" data-act="stt-download">${esc(t("settings.stt.download"))}</button>`;
  const err = dl && "err" in dl ? `<p class="hint">${esc(t("settings.stt.err", { detail: dl.err }))}</p>` : "";
  return `<h2>${esc(t("settings.stt.title"))}</h2>
    <div class="row"><div class="v"><div>${esc(t("meeting.lang.title"))}</div><p class="hint">${esc(t("meeting.lang.hint"))}</p></div><select name="meeting_language" aria-label="${esc(t("meeting.lang.title"))}">${langOptionsHtml(st.meeting_language || "auto", false, false)}</select></div>
    <div class="row"><div class="v"><div>${esc(t("settings.stt.toggle"))}</div><p class="hint">${esc(t("settings.stt.hint"))}</p></div><button class="toggle end" role="switch" aria-checked="${st.local_stt}" aria-label="${esc(t("settings.stt.toggle"))}" data-toggle="local_stt"></button></div>
    <div class="row"><div class="k">${esc(t("settings.stt.model", { id: s.model.id, mb: String(mb) }))}</div><div class="v">${right}</div></div>${err}`;
}

/** macOS permissions for desktop control (Screen Recording + Accessibility). */
function permsBlock(): string {
  const p = state.perms;
  if (!p || p.platform !== "macos") return "";
  const row = (kind: "screen" | "input", label: string, ok: boolean) =>
    `<div class="row"><div class="v"><div>${esc(label)}</div></div>${ok
      ? `<span class="pill">${esc(t("settings.permOk"))}</span>`
      : `<button class="btn" data-act="perm" data-kind="${kind}">${esc(t("settings.permGrant"))}</button>`}</div>`;
  return `<h3>${esc(t("settings.desktop"))}</h3><p class="hint">${esc(t("settings.desktopHelp"))}</p>
    ${row("screen", t("settings.permScreen"), p.screen)}${row("input", t("settings.permInput"), p.input)}
    ${p.screen && p.input ? "" : `<p class="hint">${esc(t("settings.permRestart"))}</p>`}`;
}

/** Away mode: leave home and approve from the phone, only in the chosen apps. */
function awayBlock(): string {
  if (!state.perms || state.perms.platform === "other") return "";
  const a = state.away;
  if (a?.active) {
    const until = a.until ? new Date(a.until).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : "";
    return `<h3>${esc(t("settings.away"))}</h3>
      <p class="hint">${esc(t("settings.awayOn", { until, apps: a.apps.join(", ") }))}</p>
      <div class="row"><div class="v"></div><button class="btn" data-act="away-stop">${esc(t("settings.awayStop"))}</button></div>`;
  }
  return `<h3>${esc(t("settings.away"))}</h3><p class="hint">${esc(t("settings.awayHelp"))}</p>
    <label class="field"><span>${esc(t("settings.awayApps"))}</span><input name="away_apps" type="text" placeholder="${esc(t("settings.awayAppsPh"))}" maxlength="200" /></label>
    <label class="field"><span>${esc(t("settings.awayHours"))}</span><select name="away_hours">${[1, 2, 4, 8].map((h) => `<option value="${h}"${h === 2 ? " selected" : ""}>${h} h</option>`).join("")}</select></label>
    ${state.awayError ? `<p class="hint" style="color:#e5484d">${esc(state.awayError)}</p>` : ""}
    <div class="row"><div class="v"></div><button class="btn primary" data-act="away-start">${esc(t("settings.awayStart"))}</button></div>`;
}

/** "Português" when it comes from the account; "Português (automático)" when it follows the device. */
function langValue(st: Settings): string {
  const name = LANG_LABELS[getLang()];
  return matchLang(st.account_lang) ? name : t("settings.languageValue", { lang: name });
}


// ---- assistente inicial (depois de parear) ---------------------------------------------------------
const WIZ_STEPS = 5;
function wizardView(st: Settings): string {
  const i = Math.min(Math.max(state.wiz.step, 0), WIZ_STEPS - 1);
  const tog = (id: string, on: boolean, label: string, hint: string) => `<div class="row"><div class="v"><div>${esc(label)}</div><p class="hint">${esc(hint)}</p></div><button class="toggle end" role="switch" aria-checked="${on}" aria-label="${esc(label)}" data-toggle="${id}"></button></div>`;
  let body = "";
  if (i === 0) {
    body = `<h1>${esc(t("wiz.welcome.title"))}</h1><p class="lede">${esc(t("wiz.welcome.lede"))}</p>
      <ul class="points"><li>${rich("wiz.welcome.b1")}</li><li>${rich("wiz.welcome.b2")}</li><li>${rich("wiz.welcome.b3")}</li></ul>`;
  } else if (i === 1) {
    body = `<h1>${esc(t(standalone() ? "local.wiz.title" : "wiz.dir.title"))}</h1><p class="lede">${esc(t(standalone() ? "local.wiz.lede" : "wiz.dir.lede"))}</p>
      ${dirList(st.allowed_dirs, "rm-dir", "", true)}
      ${st.allowed_dirs.length ? "" : `<div class="notice">${esc(t("wiz.dir.empty"))}</div>`}
      <div class="actions" style="margin-top:14px"><button class="btn ${st.allowed_dirs.length ? "" : "primary"}" data-act="add-dir">${esc(t("settings.addDir"))}</button></div>
      <p class="hint" style="margin-top:14px">${esc(t(standalone() ? "local.wiz.tip" : "wiz.dir.tip"))}</p>`;
  } else if (i === 2) {
    body = `<h1>${esc(t("wiz.confirm.title"))}</h1><p class="lede">${esc(t("wiz.confirm.lede"))}</p>
      <div style="margin-top:10px">${tog("confirm_live", st.confirm_live_mutable, t("wiz.confirm.on"), t("wiz.confirm.onHint"))}</div>
      <p class="hint" style="margin-top:14px">${esc(t("wiz.confirm.note"))}</p>`;
  } else if (i === 3) {
    body = `<h1>${esc(t("wiz.device.title"))}</h1><p class="lede">${esc(t("wiz.device.lede"))}</p>
      <label class="field" style="margin-top:14px"><span>${esc(t("settings.name"))}</span><input name="device_name" type="text" value="${esc(st.device_name)}" maxlength="60" /></label>
      <div style="margin-top:10px">${tog("autostart", st.autostart, t("wiz.device.autostart"), t("wiz.device.autostartHint"))}</div>`;
  } else {
    const yn = (b: boolean) => t(b ? "wiz.done.yes" : "wiz.done.no");
    body = `<h1>${esc(t("wiz.done.title"))}</h1><p class="lede">${esc(t("wiz.done.lede"))}</p>
      <dl style="margin-top:14px">
        <div class="row"><dt>${esc(t("wiz.done.dirs"))}</dt><dd class="selectable">${st.allowed_dirs.length ? st.allowed_dirs.map((d) => `<div class="mono">${esc(dirLabel(d))}</div>`).join("") : `<span class="muted">${esc(t("wiz.done.dirsNone"))}</span>`}</dd></div>
        <div class="row"><dt>${esc(t("wiz.done.confirm"))}</dt><dd>${esc(t(st.confirm_live_mutable ? "wiz.done.confirmOn" : "wiz.done.confirmOff"))}</dd></div>
        <div class="row"><dt>${esc(t("wiz.done.name"))}</dt><dd>${esc(st.device_name || "—")}</dd></div>
        <div class="row"><dt>${esc(t("wiz.done.autostart"))}</dt><dd>${esc(yn(st.autostart))}</dd></div>
      </dl>`;
  }
  const last = i === WIZ_STEPS - 1;
  const foot = `<div class="wiz-foot">
    ${i === 0 ? `<button class="link" data-act="wiz-skip">${esc(t("wiz.skip"))}</button>` : `<button class="btn" data-act="wiz-back">${esc(t("wiz.back"))}</button>`}
    <span class="dots" aria-hidden="true">${Array.from({ length: WIZ_STEPS }, (_, k) => `<i class="${k === i ? "on" : k < i ? "past" : ""}"></i>`).join("")}</span>
    <button class="btn primary" data-act="${last ? "wiz-finish" : "wiz-next"}">${esc(t(last ? "wiz.finish" : "wiz.next"))}</button></div>`;
  return `<main class="wiz"><div class="wiz-body">${body}</div>${foot}</main>`;
}

// ---- render -------------------------------------------------------------------------------------
let lastDock = "";
/** Tells the minimized pill (dock) what to show; only when something changed. */
function pushDock(): void {
  const v = state.voice;
  const d = {
    enabled: state.view === "chat" && state.status?.state !== "unpaired",
    phase: meetingOn() ? "idle" : v?.state.phase ?? "idle",
    muted: micMuted(),
    busy: state.chat.busy,
    voice: voiceOn(),
    meeting: meetingOn(),
    since: state.meeting?.state.since ?? null,
  };
  const key = JSON.stringify(d);
  if (key === lastDock) return;
  lastDock = key;
  void call("dock_state", { state: d }).catch(() => {});
}

function render(): void {
  const s = state.status;
  if (!s || !state.settings) return;
  const focus = document.activeElement as HTMLInputElement | null;
  const focusName = focus?.name;
  const caret = focus?.selectionStart ?? null;
  const msgsEl = document.getElementById("chat-msgs");
  const atBottom = !msgsEl || msgsEl.scrollHeight - msgsEl.scrollTop - msgsEl.clientHeight < 40;
  const msgsTop = msgsEl?.scrollTop ?? 0;
  const unpaired = s.state === "unpaired";
  const n = s.awaiting_confirmation;
  const dot = STATE_DOT[s.state];
  const wizard = !unpaired && !state.settings.onboarded;
  const nav = unpaired || wizard ? "" : `<nav>${(["chat", "status", "notices", "confirm", "activity", "settings"] as View[])
    .map((v) => `<button data-view="${v}" ${state.view === v ? 'aria-current="page"' : ""}>${esc(t(`nav.${v}` as Key))}${v === "confirm" && n > 0 ? `<span class="badge">${n}</span>` : ""}${v === "notices" && s.notices_unread > 0 ? `<span class="badge">${s.notices_unread}</span>` : ""}</button>`).join("")}</nav>`;
  let body = "";
  if (unpaired) body = standalone() ? localServerView() : pairView();
  else if (wizard) body = wizardView(state.settings);
  else if (state.view === "chat") body = chatView();
  else if (state.view === "confirm") body = confirmView();
  else if (state.view === "activity") body = activityView();
  else if (state.view === "notices") body = noticesView();
  else if (state.view === "settings") body = settingsView(state.settings);
  else body = statusView(s);
  // avoids re-animating the entrance on every event: only animates when the screen changes
  const key = `${unpaired}-${wizard ? `w${state.wiz.step}` : state.view}-${state.link ? 1 : 0}`;
  const same = (app.dataset.key === key);
  app.dataset.key = key;
  // What the native tray menu used to offer, now a footer of the popover.
  const foot = `<footer class="footbar">
    ${unpaired ? "" : `<button class="link" data-act="pause">${esc(t(s.state === "paused" ? "panel.resume" : "panel.pause"))}</button>
    <button class="link" data-act="panel-desktop">${esc(t("panel.desktop"))}</button>`}
    <span class="sp"></span>
    <button class="link" data-act="panel-logs">${esc(t("panel.logs"))}</button>
    <button class="link" data-act="panel-quit">${esc(t("panel.quit"))}</button></footer>`;
  const restoreScroll = keepScroll(app);
  app.innerHTML = `<div class="page"><header class="masthead"><span class="wordmark"><span class="dot ${dot}"></span>${esc(standalone() ? "Nexus" : t("brand"))}</span>${nav}</header>${body}${foot}</div>`;
  document.body.classList.toggle("win", state.expanded);
  pushDock();
  if (same) {
    app.querySelector("main")?.setAttribute("style", "animation:none");
    restoreScroll();
  }
  const m2 = document.getElementById("chat-msgs");
  if (m2) m2.scrollTop = atBottom ? m2.scrollHeight : msgsTop;
  if (focusName) {
    const el = app.querySelector<HTMLInputElement>(`input[name="${focusName}"], textarea[name="${focusName}"]`);
    if (el) { el.focus(); if (caret != null) el.setSelectionRange(caret, caret); }
  }
}

// ---- actions ---------------------------------------------------------------------------------------
/** How the agent sees this computer: alias (editable only on the web), effective profile and credential. */
function identityRows(): string {
  const i = state.identity;
  if (!i) return "";
  const alias = i.alias ? `<span class="mono selectable">${esc(i.alias)}</span>` : `<span class="muted">${esc(t("settings.aliasNone"))}</span>`;
  return `<div class="row"><div class="k">${esc(t("settings.alias"))}</div><div class="v">${alias}<p class="hint">${esc(t("settings.aliasHint"))}</p></div></div>
    <div class="row"><div class="k">${esc(t("settings.profile"))}</div><div class="v">${esc(t(`settings.profile.${i.profile}`))}</div></div>
    <div class="row"><div class="k">${esc(t("settings.credential"))}</div><div class="v">${esc(t(`settings.credential.${i.credential}`))}</div></div>
    <div class="row"><div class="k">${esc(t("settings.signed"))}</div><div class="v">${esc(t(`settings.signed.${i.signed}`))}</div></div>`;
}

function policyRow(): string {
  const p = state.policy;
  const line = !p || p.state === "absent" ? t("settings.policyNone")
    : p.state === "loaded" ? t("settings.policyLoaded", { n: String(p.rules) })
    : t("settings.policyBroken", { e: p.detail });
  const extra = p?.state === "loaded" && p.detail ? `<p class="hint">${esc(p.detail)}</p>` : "";
  return `<div class="row"><div class="v"><div>${esc(t("settings.policy"))}</div><p class="hint">${esc(line)}</p>${extra}</div>
    <button class="link end" data-act="policy-dir">${esc(t("settings.policyOpen"))}</button></div>`;
}

const shortHash = (h: string) => h.slice(0, 12);

/** Agent scripts: the owner SEES the content before approving; approval is valid only for that hash. */
function scriptsBlock(): string {
  const d = state.scripts;
  if (!d || (!d.pending.length && !d.approved.length)) return `<p class="hint">${esc(t("settings.scriptsNone"))}</p>`;
  const pre = (path: string, sha: string) => {
    const txt = state.preview[`${path}|${sha}`];
    return txt === undefined ? "" : `<pre class="code">${esc(txt)}</pre>`;
  };
  const pending = d.pending.map((p) => `<div class="row"><div class="v"><div>${esc(p.path)}</div>
      <p class="hint">${esc(t("settings.scriptPending", { hash: shortHash(p.sha256) }))}</p>${pre(p.path, p.sha256)}</div>
      <span class="end"><button class="link" data-act="script-view" data-path="${esc(p.path)}" data-sha="${esc(p.sha256)}">${esc(t("settings.scriptView"))}</button>
      <button class="link" data-act="script-approve" data-path="${esc(p.path)}" data-sha="${esc(p.sha256)}">${esc(t("settings.scriptApprove"))}</button>
      <button class="link" data-act="script-dismiss" data-path="${esc(p.path)}">${esc(t("settings.scriptDismiss"))}</button></span></div>`).join("");
  const approved = d.approved.map((a) => `<div class="row"><div class="v"><div>${esc(a.path)}</div>
      <p class="hint">${esc(t("settings.scriptApproved", { hash: shortHash(a.sha256) }))}</p>${pre(a.path, a.sha256)}</div>
      <span class="end"><button class="link" data-act="script-view" data-path="${esc(a.path)}" data-sha="${esc(a.sha256)}">${esc(t("settings.scriptView"))}</button>
      <button class="link" data-act="script-revoke" data-path="${esc(a.path)}">${esc(t("settings.scriptRevoke"))}</button></span></div>`).join("");
  return `<h3>${esc(t("settings.scripts"))}</h3><p class="hint">${esc(t("settings.scriptsHelp"))}</p>${pending}${approved}`;
}

// ---- chat tab ------------------------------------------------------------------------------------
// The conversation lives in Rust (src-tauri/src/pointchat): this tab sends text, shows the streamed events and the
// attachment the user pointed at. Streaming patches the message list in place so the composer keeps its focus.

const fmtErr = (d: string): string => {
  const k = classifyError(d);
  return k === "other" ? t("chat.err.other", { detail: d }) : t(`chat.err.${k}` as Key);
};
const fmtNote = (kind: "tool" | "routed", d: Record<string, unknown>): string =>
  kind === "tool"
    ? t("chat.tool", { name: String(d.name ?? d.tool ?? "") })
    : d.kind === "quick"
      ? t("chat.routedQuick")
      : t("chat.routed", { bot: `${d.kind === "coordinator" ? "★ " : ""}@${d.handle}` });

function routeLine(): string {
  const r = route(state.chat.bots, state.chat.draft);
  return r ? t("chat.to", { bot: botLabel(r) }) : t("chat.quickTo");
}

function todoHtml(td: TodoCard, i: number): string {
  const rows = td.items.map((x, n) => `<label class="todo-row"><input type="checkbox" data-todo="chk" data-i="${i}" data-n="${n}"${x.on ? " checked" : ""}${td.state === "done" ? " disabled" : ""}><span><b>${esc(x.title)}</b><small>${esc([x.owner, x.due ?? t("meeting.todo.nodate")].filter(Boolean).join(" · "))}</small></span></label>`).join("");
  let dest = "";
  if (td.state === "idle") dest = `<button type="button" class="chip" data-act="todo-open" data-i="${i}">${esc(t("meeting.todo.send"))}</button>`;
  else if (td.state === "loading") dest = `<small>${esc(t("meeting.todo.loading"))}</small>`;
  else if (td.state === "done") dest = `<small>${esc(td.result ?? "")}</small>`;
  else if (!td.boards.length && !td.calendars.length) dest = `<small>${esc(t("meeting.todo.noTargets"))}</small>`;
  else {
    const opt = (v: string, label: string, cur: string) => `<option value="${esc(v)}"${v === cur ? " selected" : ""}>${esc(label)}</option>`;
    const b = td.boards.find((x) => x.path === td.board);
    dest = `<div class="todo-dest">
      <select data-todo="board" data-i="${i}" aria-label="${esc(t("meeting.todo.board"))}">${opt("", `${t("meeting.todo.board")}: ${t("meeting.todo.none")}`, td.board)}${td.boards.map((x) => opt(x.path, x.title, td.board)).join("")}</select>
      ${b ? `<select data-todo="lane" data-i="${i}" aria-label="${esc(t("meeting.todo.lane"))}">${b.lanes.map((x) => opt(x.id, x.title, td.lane)).join("")}</select>` : ""}
      <select data-todo="cal" data-i="${i}" aria-label="${esc(t("meeting.todo.cal"))}">${opt("", `${t("meeting.todo.cal")}: ${t("meeting.todo.none")}`, td.calendar)}${td.calendars.map((x) => opt(x.path, x.title, td.calendar)).join("")}</select>
      <button type="button" class="chip" data-act="todo-send" data-i="${i}"${td.state === "sending" ? " disabled" : ""}>${esc(t("meeting.todo.go"))}</button>
      ${td.result ? `<small>${esc(td.result)}</small>` : ""}</div>`;
  }
  return `<div class="todo-title">${esc(t("meeting.todo.title"))}</div>${rows}${dest}`;
}

function chatMsgsHtml(): string {
  const c = state.chat;
  if (!c.msgs.length) return `<div class="empty"><p>${esc(t("chat.empty"))}</p></div>`;
  return c.msgs.map((m, i) => {
    const sugs = (m.suggestions ?? []).map((s, j) =>
      `<button type="button" class="chip" data-act="chat-suggest" data-i="${i}" data-j="${j}">${esc(t("chat.sug", { bot: s.bot, label: s.label }))}</button>`).join("");
    const links = (m.links ?? []).map((l) => `<button type="button" class="ins-open" data-act="ins-open" data-path="${esc(l.path)}" title="${esc(l.path)}">📄 ${esc(l.label)}</button>`).join("");
    if (m.role === "m") return `<div class="msg m"><b>${esc(m.who ?? "")}</b> ${esc(m.text)}</div>`;
    if (m.todo) return `<div class="msg t todo">${todoHtml(m.todo, i)}</div>`;
    return `<div class="msg ${m.role}${m.empty ? " wait" : ""}">${m.empty ? '<span class="dots"></span>' : m.role === "a" ? `<div class="md">${renderMd(m.text)}</div>` : esc(m.text)}${links ? `<div class="msg-links">${links}</div>` : ""}${sugs ? `<div class="sugs">${sugs}</div>` : ""}</div>`;
  }).join("");
}

function pickHtml(): string {
  const p = state.chat.pick;
  if (!p) return "";
  if (!p.items.length) return p.kind === "file" ? `<div class="pick"><div class="pickrow none">${esc(t("chat.nohit"))}</div></div>` : "";
  return `<div class="pick" role="listbox">${p.items.map((it, i) =>
    `<button type="button" role="option" class="pickrow${i === p.active ? " on" : ""}" data-act="chat-pick" data-i="${i}"><b>${esc(it.label)}</b><span>${esc(it.sub)}</span></button>`).join("")}</div>`;
}

/** `/clear`: the next message opens a fresh quick-chat thread (same as the "new conversation" button). */
async function clearChat(): Promise<void> {
  const c = state.chat;
  if (c.busy) await stopChat();
  await call("pointchat_new_quick");
  c.msgs = [];
  c.pick = null;
  c.draft = "";
  render();
}

function patchPick(): void {
  const el = document.getElementById("chat-pick");
  if (el) el.innerHTML = pickHtml();
}

let fileTimer: number | undefined;

/** Recomputes the `@`/`#` list for the text before the caret. */
function updatePick(ta: HTMLTextAreaElement): void {
  const c = state.chat;
  const trig = pickTrigger(ta.value.slice(0, ta.selectionStart ?? ta.value.length));
  clearTimeout(fileTimer);
  if (!trig) { c.pick = null; patchPick(); return; }
  if (trig.kind === "cmd") {
    c.pick = { kind: "cmd", start: trig.start, active: 0, items: cmdMatches(trig.query).map((x) => ({ label: `/${x.name}`, sub: t("chat.cmd.clear"), insert: `/${x.name}` })) };
    patchPick();
    return;
  }
  if (trig.kind === "bot") {
    c.pick = { kind: "bot", start: trig.start, active: 0, items: botMatches(c.bots, trig.query).map((b) => ({ label: `${b.kind === "coordinator" ? "★ " : ""}@${b.handle}`, sub: b.name, insert: `@${b.handle}` })) };
    patchPick();
    return;
  }
  fileTimer = window.setTimeout(() => {
    void call<string[]>("pointchat_files", { query: trig.query }).catch(() => [] as string[]).then((paths) => {
      c.pick = { kind: "file", start: trig.start, active: 0, items: (paths ?? []).map((p) => ({ label: p.split("/").pop() ?? p, sub: p, insert: fileInsert(p) })) };
      patchPick();
    });
  }, 120);
}

function choosePick(i: number): void {
  const c = state.chat;
  const ta = app.querySelector<HTMLTextAreaElement>('textarea[name="chatq"]');
  const it = c.pick?.items[i];
  if (!c.pick || !it || !ta) return;
  const r = applyPick(ta.value, ta.selectionStart ?? ta.value.length, { kind: c.pick.kind, query: "", start: c.pick.start }, it.insert);
  ta.value = r.text;
  ta.setSelectionRange(r.caret, r.caret);
  c.draft = r.text;
  c.pick = null;
  patchPick();
  const rl = document.getElementById("chat-route");
  if (rl) rl.textContent = routeLine();
  ta.focus();
}

function ctxCard(x: PendingCtx | null): string {
  if (!x) return "";
  const kind = t(`chat.ctxKind.${x.kind === "element" ? "element" : "window"}` as Key);
  const chars = x.chars ? ` · ${t("chat.ctxChars", { n: String(x.chars) })}` : "";
  return `<div class="ctxcard"><img src="${esc(x.thumb)}" alt="">
    <div class="ctxmeta"><b>${esc(x.label || x.app)}</b><span>${esc(kind)} · ${x.width}×${x.height}${esc(chars)}</span></div>
    <button type="button" class="link" data-act="chat-clear-ctx" title="${esc(t("chat.ctxRemove"))}" aria-label="${esc(t("chat.ctxRemove"))}">×</button></div>`;
}

// ---- voice call -------------------------------------------------------------------------------------
// The socket lives in Rust (src-tauri/src/voice.rs); VoiceCall is the mic/playback glue. Its transcripts are
// appended to the same message list as the chat.
function fmtVoiceErr(detail: string): string {
  const k = classifyVoiceError(detail);
  return k === "other" ? t("voice.err.other", { detail }) : t(`voice.err.${k}` as Key);
}

const voiceOn = (): boolean => !!state.voice?.active;

const AUTOMUTE_KEY = "nexus.voice.automute";
const loadAutoMute = (): boolean => { try { return localStorage.getItem(AUTOMUTE_KEY) === "1"; } catch { return false; } };

function voiceBarHtml(): string {
  const v = state.voice;
  const ph = v?.state.phase ?? "idle";
  if (ph === "idle") return "";
  const manual = !!v?.muted;
  const label = manual ? t("voice.muted") : v?.micMuted ? t("voice.autoMuted") : t(`voice.${ph}` as Key);
  return `<span class="pulse ${manual || v?.micMuted ? "muted" : ph}"></span><span class="vlabel">${esc(label)}</span>
    <label class="small check"><input type="checkbox" data-act="voice-automute"${v?.autoMute ? " checked" : ""}> ${esc(t("voice.automute"))}</label>`;
}

function ensureVoice(): VoiceCall {
  if (!state.voice) { state.voice = new VoiceCall(() => {
    // transcripts/errors produced by the call join the chat list, then repaint the bits that changed
    const v = state.voice;
    if (v) for (const m of v.state.msgs.splice(0)) state.chat.msgs.push({ role: m.role, text: m.text });
    patchChat();
    const icons = document.getElementById("chat-icons");
    if (icons) icons.innerHTML = chatIconsHtml();
    const bar = document.getElementById("voice-bar");
    if (bar) { bar.innerHTML = voiceBarHtml(); bar.hidden = !voiceOn(); }
  }, fmtVoiceErr);
    state.voice.autoMute = loadAutoMute();
  }
  return state.voice;
}

// ---- meeting mode -----------------------------------------------------------------------------------
// The socket and the system audio live in Rust (src-tauri/src/meeting.rs, sysaudio.rs); MeetingCall is the microphone glue.
const CONSENT_KEY = "nexus.meeting.consent";
const hasConsent = (): boolean => { try { return localStorage.getItem(CONSENT_KEY) === "1"; } catch { return false; } };

function fmtMeetingErr(detail: string): string {
  const k = classifyMeetingError(detail);
  return k === "other" ? t("meeting.err.other", { detail }) : t(`meeting.err.${k}` as Key);
}

/** The input picker (always there while live) and, when the microphone has gone quiet, the warning next to it. */
function micPickHtml(m: MeetingCall): string {
  const warn = m.state.micSilent ? `<span class="mic-warn" role="alert">${esc(t("meeting.mic.silent"))}</span>` : "";
  if (m.mics.length < 2) return warn;
  const opts = m.mics.map((d) => `<option value="${esc(d.id)}"${d.id === m.micId ? " selected" : ""}>${esc(d.label)}</option>`).join("");
  return `${warn}<select class="mic-pick${m.state.micSilent ? " warn" : ""}" data-mic title="${esc(t("meeting.mic.pick"))}" aria-label="${esc(t("meeting.mic.pick"))}">${opts}</select>`;
}

const PROFILE_KEY = "nexus.meeting.profile";
const MEETING_LANGS = ["pt", "en", "es", "fr", "de", "it"];

/** The meeting language box: "detect" first, then the language found (or the one the user chose). */
function langOptionsHtml(sel: string, detected: boolean, live: boolean): string {
  const names = new Intl.DisplayNames([getLang()], { type: "language" });
  const nameOf = (c: string): string => { try { return names.of(c) ?? c; } catch { return c; } };
  const codes = MEETING_LANGS.includes(sel) || sel === "auto" ? MEETING_LANGS : [...MEETING_LANGS, sel];
  const auto = live && sel === "auto" ? t("meeting.lang.detecting") : t("meeting.lang.auto");
  return [`<option value="auto"${sel === "auto" ? " selected" : ""}>${esc(auto)}</option>`,
    ...codes.map((c) => `<option value="${c}"${c === sel ? " selected" : ""}>${esc(nameOf(c))}${c === sel && detected ? ` · ${esc(t("meeting.lang.detected"))}` : ""}</option>`)].join("");
}

/** Profile, background text and vault documents the assistant should know before the meeting starts. */
function startPanelHtml(p: NonNullable<typeof state.meetingPick>): string {
  const opts = [`<option value="">${esc(t("meeting.start.none"))}</option>`, ...p.profiles.map((x) => `<option value="${esc(x.id)}"${x.id === p.profile ? " selected" : ""}>${esc(x.name)}</option>`)].join("");
  return `<div class="start-panel">
    <label>${esc(t("meeting.start.profile"))}<select name="mp-profile">${opts}</select></label>
    <label>${esc(t("meeting.start.context"))}<textarea name="mp-context" rows="3" maxlength="60000" placeholder="${esc(t("meeting.start.context.ph"))}">${esc(p.context)}</textarea></label>
    <label>${esc(t("meeting.start.paths"))}<input name="mp-paths" value="${esc(p.paths)}" placeholder="${esc(t("meeting.start.paths.ph"))}" autocomplete="off"></label>
    <div class="start-actions"><button type="button" class="btn small primary" data-act="meeting-go">${esc(t("meeting.start.go"))}</button>
    <button type="button" class="btn small" data-act="meeting-pick-no">${esc(t("meeting.consent.cancel"))}</button></div></div>`;
}

function meetingBarHtml(): string {
  const m = state.meeting;
  if (!m?.active) {
    if (state.meetingPick) return startPanelHtml(state.meetingPick);
    if (!state.meetingAsk) return "";
    return `<span class="vlabel">${esc(t("meeting.consent"))}</span>
      <button type="button" class="btn small primary" data-act="meeting-consent-ok">${esc(t("meeting.consent.ok"))}</button>
      <button type="button" class="btn small" data-act="meeting-consent-no">${esc(t("meeting.consent.cancel"))}</button>`;
  }
  const st = m.state;
  const clock = st.since ? ` · ${elapsedLabel(st.since, Date.now())}` : "";
  const label = st.phase === "connecting" ? t("meeting.connecting")
    : st.phase === "saving" ? t("meeting.saving")
    : `${t(m.muted ? "meeting.mutedMic" : "meeting.live")}${clock} · ${t(st.system ? "meeting.system.on" : "meeting.system.off")} · ${t(st.local ? "meeting.stt.local" : "meeting.stt.server")}`;
  return `<span class="pulse ${st.phase === "live" && !m.muted ? "rec" : st.phase === "live" ? "muted" : "connecting"}"></span><span class="vlabel">${esc(label)}</span>
    ${st.phase === "live" ? micPickHtml(m) : ""}
    ${st.phase === "live" ? `<select class="lang-pick" data-lang title="${esc(t("meeting.lang.title"))}" aria-label="${esc(t("meeting.lang.title"))}">${langOptionsHtml(st.lang, st.langDetected, true)}</select>` : ""}
    ${st.phase === "live" ? `<button type="button" class="ins-toggle${st.insights.on ? " on" : ""}" data-act="ins-toggle" title="${esc(t(st.insights.on ? "meeting.hint.ins.off" : "meeting.hint.ins.on"))}">${IC.spark} ${esc(t("meeting.ins.title"))}</button>` + (st.features.includes("memory") ? `<button type="button" class="ins-toggle${st.memory ? " on" : ""}" data-act="ins-memory" aria-pressed="${st.memory}" title="${esc(t("meeting.hint.memory"))}">${esc(t("meeting.memory"))}</button>` : "") + iconBtn("ins-open-tpl", t("meeting.hint.template"), IC.doc) + iconBtn("meeting-mark", t("meeting.hint.mark"), IC.flag) : ""}`;
}

const sourcesHtml = (s?: string[]): string =>
  s?.length ? `<p class="ins-src">${esc(t("meeting.ins.sources"))}: ${esc(s.join(", "))}</p>` : "";

/** A text box in the insights UI: Enter sends it (`data-q` also keeps focus across repaints). */
const askBox = (key: string, value: string, ph: string): string =>
  `<input type="text" class="ins-q" data-q="${esc(key)}" value="${esc(value)}" placeholder="${esc(ph)}" aria-label="${esc(ph)}" maxlength="500" autocomplete="off">`;

function cardHtml(c: InsightCard, canAsk: boolean): string {
  const btn = (act: string, title: string, glyph: string) => `<button type="button" class="ins-x" data-act="${act}" data-id="${c.id}" title="${esc(title)}" aria-label="${esc(title)}">${glyph}</button>`;
  return `<div class="ins-card k-${esc(c.kind)}"><div><b>${esc(c.title)}</b><span>${canAsk ? btn("ins-ask", t("meeting.ins.ask"), "?") : ""}${btn("ins-dismiss", t("meeting.ins.dismiss"), "×")}</span></div><p>${esc(c.body)}</p>
    ${c.evidence ? `<p class="ins-ev">“${esc(c.evidence)}”</p>` : ""}${sourcesHtml(c.sources)}
    ${c.answer ? `<p class="ins-answer">${esc(c.answer)}</p>${sourcesHtml(c.answerSources)}` : ""}
    ${c.pending ? `<p class="ins-wait"><i class="ins-spin"></i> ${esc(t("meeting.ins.ask.pending"))}</p>` : c.asking ? askBox(`card:${c.id}`, c.q ?? "", t("meeting.ins.ask.ph")) : ""}
    ${c.failed ? `<p class="ins-fail">${esc(t("meeting.ins.ask.fail"))}</p>` : ""}</div>`;
}

function insightsHtml(): string {
  const m = state.meeting;
  if (!m?.live) return "";
  const i = m.state.insights;
  if (!i.on) return "";
  const topic = i.topic ? `<div class="ins-topic"><b>${esc(t("meeting.ins.topic"))}:</b> ${esc(i.topic)}${i.locked ? ` <span class="ins-lock">· ${esc(t("meeting.ins.topicLocked"))}</span>` : ""}</div>` : "";
  const canAsk = m.state.features.includes("ask");
  const cards = i.cards.length
    ? i.cards.map((c) => cardHtml(c, canAsk)).join("")
    : `<p class="ins-wait">${esc(t("meeting.ins.waiting"))}</p>`;
  return `${topic}<div class="ins-cards">${cards}</div>`;
}

/** The support buttons the assistant thinks fit the conversation NOW; they sit right above the message box. */
/** A support button that was clicked: the SAME button now spins while the draft is written (hover → cancel),
 *  changes colour when ready (click → opens it) and can be dropped if it failed. */
function artChipHtml(a: Artifact): string {
  const x = (act: string, title: string, glyph: string) => `<button type="button" class="ins-x art-x" data-act="${act}" data-id="${esc(a.id)}" title="${esc(title)}" aria-label="${esc(title)}">${glyph}</button>`;
  if (a.state === "pending") return `<span class="ins-chip run"><span class="ins-go"><i class="ins-spin"></i>${esc(a.label)}</span>${x("art-cancel", t("meeting.ins.art.cancel"), "×")}</span>`;
  if (a.refining) return `<span class="ins-chip run"><span class="ins-go"><i class="ins-spin"></i>${esc(a.label)}</span>${x("art-cancel", t("meeting.ins.art.cancel"), "×")}</span>`;
  if (a.state === "ready" && a.path) {
    const tools = state.meeting?.state.features.includes("refine")
      ? x("art-edit", t("meeting.ins.art.refine"), "✎") + (a.undo ? x("art-undo", t("meeting.ins.art.undo"), "↶") : "") : "";
    const failed = a.failed ? `<span class="ins-fail">${esc(t("meeting.ins.art.error"))}</span>` : "";
    return `<span class="ins-chip ready"><button type="button" class="ins-go" data-act="ins-open" data-path="${esc(a.path)}" title="${esc(t("meeting.ins.art.open"))}">✓ ${esc(a.label)}</button>${tools}</span>${failed}`
      + (a.editing ? askBox(`art:${a.id}`, a.q ?? "", t("meeting.ins.art.refine.ph")) : "");
  }
  return `<span class="ins-chip err"><span class="ins-go">${esc(a.label)} — ${esc(t("meeting.ins.art.error"))}</span>${x("art-drop", t("meeting.ins.dismiss"), "×")}</span>`;
}

function actionsHtml(): string {
  const m = state.meeting;
  if (!m?.live || !m.state.insights.on) return "";
  const a = m.state.insights.actions;
  const arts = m.state.insights.arts.map((x) => artChipHtml(x)).join("");
  const chips = arts + a.map((x, n) => `<span class="ins-chip"><button type="button" class="ins-go" data-act="ins-act" data-n="${n}" title="${esc(x.prompt)}">${esc(x.label)}</button><button type="button" class="ins-x" data-act="ins-act-x" data-n="${n}" title="${esc(t("meeting.ins.dismiss"))}" aria-label="${esc(t("meeting.ins.dismiss"))}">×</button></span>`).join("");
  const more = `<button type="button" class="ins-more" data-act="ins-refresh" title="${esc(t("meeting.ins.more.hint"))}">↻ ${esc(t("meeting.ins.more"))}</button>`;
  return `${chips || `<span class="ins-wait">${esc(t("meeting.ins.noActions"))}</span>`}${more}`;
}

function paintInsights(): void {
  const el = document.getElementById("ins-panel");
  if (!el) return;
  const html = insightsHtml();
  // a repaint while the user types a question must not take the box away from under them
  const typing = document.activeElement as HTMLInputElement | null;
  const key = typing?.dataset?.q;
  const caret = key ? typing!.selectionStart : null;
  el.hidden = !html;
  if (el.innerHTML !== html) el.innerHTML = html;
  const ac = document.getElementById("ins-actions");
  if (ac) {
    const h = actionsHtml();
    ac.hidden = !h;
    if (ac.innerHTML !== h) ac.innerHTML = h;
  }
  if (key) {
    const box = [...document.querySelectorAll<HTMLInputElement>("input[data-q]")].find((b) => b.dataset.q === key);
    if (box && box !== document.activeElement) { box.focus(); box.setSelectionRange(caret, caret); }
  }
}

function paintMeeting(): void {
  paintInsights();
  const icons = document.getElementById("chat-icons");
  if (icons) icons.innerHTML = chatIconsHtml();
  const bar = document.getElementById("meeting-bar");
  // never rewrite the panel under the user's hands: typed text and focus would be lost
  const typing = !!bar && bar.contains(document.activeElement) && !!(document.activeElement as HTMLElement | null)?.closest?.(".start-panel");
  if (bar && !typing) { bar.innerHTML = meetingBarHtml(); }
  if (bar) bar.hidden = !meetingOn() && !state.meetingAsk && !state.meetingPick;
  const ta = app.querySelector<HTMLTextAreaElement>('textarea[name="chatq"]');
  if (ta) ta.placeholder = t(meetingLive() ? "meeting.placeholder" : "chat.placeholder");
  pushDock();
}

function ensureMeeting(): MeetingCall {
  if (!state.meeting) {
    state.meeting = new MeetingCall(() => {
      // sentences and notes produced by the meeting join the chat list, then repaint the bits that changed
      const m = state.meeting;
      if (m) for (const x of m.state.msgs.splice(0)) state.chat.msgs.push({ role: x.role, text: x.text, who: x.who, links: x.links, todo: x.todo });
      patchChat();
      paintMeeting();
    }, fmtMeetingErr,
    (path, lines) => t("meeting.saved", { path, n: String(lines) }),
    (kind, detail) => (kind === "screen" ? t("meeting.sysErr.screen") : t("meeting.sysErr.other", { detail })),
    (k) => t(`meeting.lab.${k}` as Key),
    (why) => t("meeting.stt.fallback", { why }));
  }
  return state.meeting;
}

async function toggleMeeting(): Promise<void> {
  const m = ensureMeeting();
  if (m.active) { await m.stop(); return; }
  if (!hasConsent()) { state.meetingAsk = true; paintMeeting(); return; }
  await beginMeeting();
}

/** With profiles in the vault the user says who they are first; without any, the meeting starts at once as before. */
async function beginMeeting(): Promise<void> {
  state.meetingAsk = false;
  let profiles: { id: string; name: string }[] = [];
  try { profiles = (await call<{ profiles: { id: string; name: string }[] }>("meeting_profiles")).profiles ?? []; } catch { /* old server or offline: no panel */ }
  if (!profiles.length) { await startMeeting(); return; }
  let last = ""; try { last = localStorage.getItem(PROFILE_KEY) ?? ""; } catch { /* private mode */ }
  state.meetingPick = { profiles, profile: profiles.some((x) => x.id === last) ? last : "", context: "", paths: "" };
  paintMeeting();
}

async function startMeeting(who: MeetingWho = {}): Promise<void> {
  state.meetingAsk = false;
  state.meetingPick = null;
  // both capture the microphone: a meeting replaces a running voice call
  if (state.voice?.active) await state.voice.stop();
  await ensureMeeting().start("", who);
}

// the elapsed time in the bar
window.setInterval(() => {
  if (!meetingLive()) return;
  // repainting would close an open dropdown
  if (document.activeElement instanceof HTMLSelectElement && (document.activeElement.hasAttribute("data-mic") || document.activeElement.hasAttribute("data-lang"))) return;
  const bar = document.getElementById("meeting-bar");
  if (bar) bar.innerHTML = meetingBarHtml();
}, 1000);

// Stroke icons (18px, currentColor): same visual language as the web composer's icon buttons.
const svg = (d: string): string => `<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${d}</svg>`;
const IC = {
  send: svg('<path d="M12 19V5M5 12l7-7 7 7"/>'),
  stop: svg('<rect x="6" y="6" width="12" height="12" rx="2" fill="currentColor"/>'),
  point: svg('<circle cx="12" cy="12" r="3"/><path d="M12 2v4M12 18v4M2 12h4M18 12h4"/>'),
  mic: svg('<rect x="9" y="3" width="6" height="12" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/>'),
  micOff: svg('<rect x="9" y="3" width="6" height="12" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3M4 4l16 16"/>'),
  call: svg('<path d="M3 12h2M7 8v8M11 5v14M15 8v8M19 10v4"/>'),
  rec: svg('<circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="3" fill="currentColor"/>'),
  doc: svg('<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5M9 13h6M9 17h6"/>'),
  spark: svg('<path d="M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8z"/><path d="M19 16l.7 2 2 .7-2 .7-.7 2-.7-2-2-.7 2-.7z"/>'),
  flag: svg('<path d="M5 21V4M5 4h11l-2 4 2 4H5"/>'),
  plus: svg('<path d="M12 5v14M5 12h14"/>'),
  expand: svg('<path d="M14 4h6v6M10 20H4v-6M20 4l-7 7M4 20l7-7"/>'),
  collapse: svg('<path d="M20 10h-6V4M4 14h6v6M14 10l7-7M3 21l7-7"/>'),
};

/** Icon button with an instant tooltip (`data-tip`; the native `title` shows up too late in a popover). */
function iconBtn(act: string, tip: string, icon: string, cls = "", extra = ""): string {
  return `<button type="button" class="cicon ${cls}" data-act="${act}" data-tip="${esc(tip)}" aria-label="${esc(tip)}"${extra}>${icon}</button>`;
}

const meetingOn = (): boolean => !!state.meeting?.active;
const meetingLive = (): boolean => !!state.meeting?.live;
const micLive = (): boolean => voiceOn() || meetingOn();
/** Manual mute of whichever of the two is running (they never run together: both own the microphone). */
const micMuted = (): boolean => (meetingOn() ? !!state.meeting?.muted : !!state.voice?.muted);

/** The buttons inside the message box (right side). Repainted whenever busy/voice/expanded change. */
function chatIconsHtml(): string {
  const c = state.chat;
  const v = voiceOn();
  return [
    iconBtn("chat-point", t("chat.hint.point"), IC.point),
    iconBtn("voice-toggle", t(v ? "voice.hint.stop" : "voice.hint.start"), v ? IC.stop : IC.call, v ? "live" : "", ` aria-pressed="${v}" id="voice-btn"`),
    iconBtn("meeting-toggle", t(meetingOn() ? "meeting.hint.stop" : "meeting.hint.start"), meetingOn() ? IC.stop : IC.rec, meetingOn() ? "rec" : ""),
    // The mute sits right next to the call/meeting buttons while one is live: it is the control you reach for first.
    micLive() ? iconBtn("voice-mute", t(micMuted() ? "voice.unmute" : "voice.mute"), micMuted() ? IC.micOff : IC.mic, micMuted() ? "danger" : "", ` aria-pressed="${micMuted()}"`) : "",
    iconBtn("chat-new", t("chat.new"), IC.plus),
    standalone() ? iconBtn("nexus-open", t("chat.hint.openNexus"), IC.expand) : iconBtn("chat-expand", t(state.expanded ? "chat.hint.collapse" : "chat.hint.expand"), state.expanded ? IC.collapse : IC.expand),
    c.busy ? iconBtn("chat-stop", t("chat.hint.stop"), IC.stop, "stop") : "",
    `<button class="cicon send" id="chat-send" type="submit" data-tip="${esc(t("chat.hint.send"))}" aria-label="${esc(t("chat.send"))}">${IC.send}</button>`,
  ].join("");
}

function queueHtml(): string {
  return state.chat.queue.map((q) => `<span class="qchip" title="${esc(q)}"><i>${esc(t("chat.queued"))}</i> ${esc(q)}</span>`).join("");
}

function chatView(): string {
  const c = state.chat;
  return `<main class="chat"><div id="chat-msgs" class="msgs">${chatMsgsHtml()}</div>
    <form id="chat-form" autocomplete="off">${ctxCard(c.ctx)}
      <div class="qchips" id="chat-queue">${queueHtml()}</div>
      <div class="pickwrap" id="chat-pick">${pickHtml()}</div>
      <div class="ins-actions" id="ins-actions"${meetingLive() && state.meeting?.state.insights.on ? "" : " hidden"}>${actionsHtml()}</div>
      <div class="composer-box"><textarea name="chatq" rows="2" placeholder="${esc(t(meetingLive() ? "meeting.placeholder" : "chat.placeholder"))}">${esc(c.draft)}</textarea>
        <div class="cicons" id="chat-icons">${chatIconsHtml()}</div></div>
      <div class="route" id="chat-route">${esc(routeLine())}</div>
      <div class="voicebar" id="voice-bar" role="status" aria-live="polite"${voiceOn() ? "" : " hidden"}>${voiceBarHtml()}</div>
      <div class="voicebar meetingbar" id="meeting-bar" role="status" aria-live="polite"${meetingOn() || state.meetingAsk || state.meetingPick ? "" : " hidden"}>${meetingBarHtml()}</div></form><div class="ins-panel" id="ins-panel"${meetingLive() && state.meeting?.state.insights.on ? "" : " hidden"}>${insightsHtml()}</div></main>`;
}

/** Streaming update without re-rendering the page (keeps focus, caret and scroll). */
function patchChat(): void {
  const box = document.getElementById("chat-msgs");
  if (state.view !== "chat" || !box) return;
  const atBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 40;
  box.innerHTML = chatMsgsHtml();
  if (atBottom) box.scrollTop = box.scrollHeight;
  const icons = document.getElementById("chat-icons");
  if (icons) icons.innerHTML = chatIconsHtml();
  const qc = document.getElementById("chat-queue");
  if (qc) qc.innerHTML = queueHtml();
  const r = document.getElementById("chat-route");
  if (r) r.textContent = routeLine();
  pushDock();
}

async function stopChat(): Promise<void> {
  const c = state.chat;
  await call("pointchat_stop");
  clearQueue(c);
  applyEvent(c, { ev: "end", data: {} }, fmtErr, fmtNote);
  patchChat();
}

/** Enter / send button. While an answer is running the message is queued instead of dropped; during a voice call the
 *  text goes to the call (the agent treats it like something just said). */
async function sendChat(): Promise<void> {
  const c = state.chat;
  const text = c.draft.trim();
  const inMeeting = meetingLive();
  // In a meeting, pointing at something and pressing Enter with nothing typed just adds the capture to the transcript.
  if (!text && !(inMeeting && c.ctx)) return;
  if (parseCommand(text)) {
    const ta0 = app.querySelector<HTMLTextAreaElement>('textarea[name="chatq"]');
    if (ta0) ta0.value = "";
    await clearChat();
    return;
  }
  c.draft = "";
  const ta = app.querySelector<HTMLTextAreaElement>('textarea[name="chatq"]');
  if (ta) ta.value = "";
  const r = document.getElementById("chat-route");
  if (r) r.textContent = routeLine();
  if (inMeeting) {
    // What was pointed at is part of the meeting record either way; it only stays pending when it also goes to the agent.
    if (c.ctx) {
      const label = await call<string | null>("pointchat_ctx_to_meeting", { consume: !text }).catch(() => null);
      if (!text) c.ctx = null;
      if (label) c.msgs.push({ role: "t", text: t("meeting.captureAdded", { label }) });
    }
    if (!text) { render(); return; }
    state.meeting?.note("text", text); // the record stays complete: what you wrote is part of the meeting
  }
  if (voiceOn()) {
    await call("voice_text", { text }).catch(() => {});
    return;
  }
  // Every message is answered by the same quick-chat agent (one conversation, its earlier messages are its memory); in a
  // meeting it also gets the transcript: its path, and what was said since its last message.
  const context = inMeeting && state.meeting ? meetingContext(state.meeting.state) : null;
  if (c.busy) queueTurn(c, text);
  else beginTurn(c, text);
  patchChat();
  void call("pointchat_send", { text, context });
}

async function refreshCtx(): Promise<void> {
  const x = await call<PendingCtx | null>("pointchat_pending").catch(() => null);
  state.chat.ctx = x ?? null;
  if (x) {
    state.view = "chat";
    if (x.draft) state.chat.draft = x.draft;
  }
  render();
  if (x?.submit) void sendChat();
  else if (x) app.querySelector<HTMLTextAreaElement>('textarea[name="chatq"]')?.focus();
}

function loadBots(): void {
  void call<Bot[]>("pointchat_bots").then((b) => { state.chat.bots = b ?? []; patchChat(); }).catch(() => {});
}

async function refresh(): Promise<void> {
  [state.status, state.confirms, state.activity, state.settings, state.link, state.policy, state.scripts, state.identity, state.perms] = await Promise.all([
    call<Status>("get_status"), call<Confirm[]>("get_confirms"), call<Activity[]>("get_activity"),
    call<Settings>("get_settings"), call<string | null>("pending_link"), call<PolicyStatus>("get_policy_status"),
    call<ScriptsData>("list_scripts"), call<Identity>("get_identity"),
    call<DesktopPerms>("desktop_permissions").catch(() => null),
  ]);
  state.stt = await call<SttStatus>("stt_status").catch(() => null);
  state.away = await call<AwayStatus>("away_status").catch(() => null);
  setLanguage(state.settings?.account_lang);
  render();
}

async function act(name: string, el: HTMLElement): Promise<void> {
  const st = state.settings!;
  switch (name) {
    case "pause": await call("set_paused", { paused: state.status!.state !== "paused" }); break;
    case "chat-point": await call("pointchat_repick"); return;
    case "voice-mute": if (meetingOn()) state.meeting?.toggleMute(); else state.voice?.toggleMute(); return;
    case "voice-toggle": {
      if (meetingOn()) { state.chat.msgs.push({ role: "t", text: t("meeting.busyForVoice") }); patchChat(); return; }
      const v = ensureVoice();
      if (v.active) await v.stop(); else await v.start();
      return;
    }
    case "todo-open": {
      const td = state.chat.msgs[Number(el.dataset.i)]?.todo; if (!td) return;
      td.state = "loading"; patchChat();
      try {
        const r = await call<{ boards: TodoCard["boards"]; calendars: TodoCard["calendars"] }>("meeting_targets");
        td.boards = r.boards; td.calendars = r.calendars; td.state = "open";
      } catch { td.state = "idle"; td.result = t("meeting.todo.fail"); }
      patchChat(); return;
    }
    case "todo-send": {
      const td = state.chat.msgs[Number(el.dataset.i)]?.todo; if (!td || td.state === "sending") return;
      const board = td.board && td.lane ? td.board : null;
      if (!board && !td.calendar) { td.result = t("meeting.todo.pick"); patchChat(); return; }
      const items = td.items.filter((x) => x.on).map(({ title, owner, due, context }) => ({ title, owner, due, context }));
      if (!items.length) return;
      td.state = "sending"; td.result = ""; patchChat();
      try {
        const r = await call<{ cards: number; events: number; errors: string[] }>("meeting_send_actions", { meetingId: td.meetingId, items, board, lane: board ? td.lane : null, calendar: td.calendar || null });
        td.result = t("meeting.todo.done", { c: r.cards, e: r.events }); td.state = r.errors.length ? "open" : "done";
        if (r.errors.length) td.result += ` (${r.errors.length} ✗)`;
      } catch { td.state = "open"; td.result = t("meeting.todo.fail"); }
      patchChat(); return;
    }
    case "meeting-toggle": await toggleMeeting(); return;
    case "meeting-consent-ok": try { localStorage.setItem(CONSENT_KEY, "1"); } catch { /* private mode: asks again next time */ } await beginMeeting(); return;
    case "meeting-pick-no": state.meetingPick = null; paintMeeting(); return;
    case "meeting-go": {
      const p = state.meetingPick;
      if (!p) return;
      try { localStorage.setItem(PROFILE_KEY, p.profile); } catch { /* private mode */ }
      await startMeeting({ profile: p.profile, context: p.context, paths: p.paths.split(/[,\n]/).map((x) => x.trim()).filter(Boolean) });
      return;
    }
    case "meeting-consent-no": state.meetingAsk = false; paintMeeting(); return;
    case "ins-toggle": { const m = state.meeting; if (m?.live) { m.setInsights(!m.state.insights.on); m.state.insights.on = !m.state.insights.on; paintMeeting(); } return; }
    case "ins-dismiss": { const i = state.meeting?.state.insights; if (i) { const c = i.cards.find((x) => x.id === Number(el.dataset.id)); if (c) state.meeting?.dismiss(c.title); i.cards = i.cards.filter((x) => x.id !== Number(el.dataset.id)); paintInsights(); } return; }
    case "ins-act": { const m = state.meeting; const a = m?.state.insights.actions[Number(el.dataset.n)]; if (m && a) {
      const id = `a${Date.now().toString(36)}${(++m.state.insights.seq).toString(36)}`;
      m.runAction(id, a.label, a.prompt);
      m.state.insights.arts.unshift({ id, label: a.label, state: "pending" });
      m.state.insights.actions = m.state.insights.actions.filter((y) => y !== a); paintInsights();
    } return; }
    case "art-cancel": { const m = state.meeting; if (m) { m.cancel(el.dataset.id ?? ""); m.state.insights.arts = m.state.insights.arts.filter((x) => x.id !== el.dataset.id || x.refining); paintInsights(); } return; }
    case "art-edit": { const a = state.meeting?.state.insights.arts.find((x) => x.id === el.dataset.id); if (a) { a.editing = !a.editing; a.failed = false; paintInsights(); focusBox(`art:${a.id}`); } return; }
    case "art-undo": state.meeting?.undoRefine(el.dataset.id ?? ""); return;
    case "ins-ask": { const c = state.meeting?.state.insights.cards.find((x) => x.id === Number(el.dataset.id)); if (c) { c.asking = !c.asking; c.failed = false; paintInsights(); focusBox(`card:${c.id}`); } return; }
    case "ins-memory": { const m = state.meeting; if (m?.live) { m.setMemory(!m.state.memory); paintMeeting(); } return; }
    case "art-drop": { const m = state.meeting; if (m) { m.state.insights.arts = m.state.insights.arts.filter((x) => x.id !== el.dataset.id); paintInsights(); } return; }
    case "ins-act-x": { const m = state.meeting; const i = m?.state.insights; const x = i?.actions[Number(el.dataset.n)]; if (m && i && x) { m.dismiss(x.label); i.actions = i.actions.filter((y) => y !== x); paintInsights(); } return; }
    case "ins-open": await call("artifact_open", { path: el.dataset.path }).catch(() => { state.chat.msgs.push({ role: "e", text: t("meeting.ins.art.openFail") }); patchChat(); }); return;
    case "ins-open-tpl": await call("artifact_open", { path: "meetings/report-template.md" }).catch(() => { state.chat.msgs.push({ role: "e", text: t("meeting.ins.art.openFail") }); patchChat(); }); return;
    case "ins-refresh": state.meeting?.refresh(); return;
    case "meeting-mark": state.meeting?.note("mark", ""); state.chat.msgs.push({ role: "t", text: t("meeting.marked") }); patchChat(); return;
    case "voice-automute": {
      const on = (el as HTMLInputElement).checked;
      try { localStorage.setItem(AUTOMUTE_KEY, on ? "1" : "0"); } catch { /* private mode: session only */ }
      state.voice?.setAutoMute(on);
      return;
    }
    case "chat-stop": await stopChat(); return;
    case "nexus-open":
      try { await call("open_nexus_window"); } catch (e) { state.chat.msgs.push({ role: "t", text: t("local.openFailed", { e: String(e) }) }); patchChat(); }
      return;
    case "chat-expand": state.expanded = await call<boolean>("panel_expand", { on: !state.expanded }).catch(() => state.expanded); render(); return;
    case "chat-new": await call("pointchat_new_quick"); state.chat.msgs = []; state.chat.pick = null; render(); return;
    case "chat-pick": choosePick(Number(el.dataset.i)); return;
    case "chat-suggest": {
      const c = state.chat;
      const m = c.msgs[Number(el.dataset.i)];
      const sg = m?.suggestions?.[Number(el.dataset.j)];
      if (!m || !sg || c.busy) return;
      m.suggestions = undefined;
      // the bot has not seen the quick answer: hand it over with the question
      const message = `${sg.message}\n\n(Quick-chat answer so far: ${m.text.slice(0, 600)})`;
      beginTurn(c, `@${sg.bot} ${sg.message}`);
      patchChat();
      void call("pointchat_forward", { handle: sg.bot, message });
      return;
    }
    case "chat-clear-ctx": await call("pointchat_clear_ctx"); state.chat.ctx = null; render(); return;
    case "panel-desktop": await call("desktop_toggle"); break;
    case "panel-logs": await call("open_logs_dir"); return;
    case "panel-quit": await call("quit_app"); return;
    case "unpair": state.confirmUnpair = true; render(); return;
    case "unpair-no": state.confirmUnpair = false; render(); return;
    case "unpair-yes": state.confirmUnpair = false; await call("unpair"); state.view = "status"; break;
    case "add-dir": try { await call("add_allowed_dir"); } catch (e) { alert(String(e)); } break;
    case "rm-dir": await call("remove_allowed_dir", { path: el.dataset.path }); break;
    case "rm-trusted": await call("remove_trusted_dir", { path: el.dataset.path }); break;
    case "default-dir": await call("make_default_dir", { path: el.dataset.path }); break;
    case "wiz-next": state.wiz.step = Math.min(state.wiz.step + 1, WIZ_STEPS - 1); render(); return;
    case "wiz-back": state.wiz.step = Math.max(state.wiz.step - 1, 0); render(); return;
    case "wiz-skip": case "wiz-finish": await call("set_onboarded", { done: true }); state.wiz.step = 0; state.view = "status"; break;
    case "redo": await call("set_onboarded", { done: false }); state.wiz.step = 0; break;
    case "logs": await call("open_logs_dir"); return;
    case "stt-download": {
      state.sttDl = { pct: 0 };
      render();
      const ch = new Channel<{ type: string; done?: number; total?: number; text?: string }>();
      ch.onmessage = (m) => {
        if (m.type === "progress") {
          // many per second: only the number changes, the screen is not redrawn
          if (!m.total) return;
          const pct = Math.floor(((m.done ?? 0) * 100) / m.total);
          state.sttDl = { pct };
          const el = document.getElementById("stt-pct");
          const text = t("settings.stt.downloading", { pct: String(pct) });
          if (el && el.textContent !== text) el.textContent = text;
          return;
        }
        if (m.type === "error") state.sttDl = { err: m.text ?? "" };
        else if (m.type === "done") state.sttDl = null;
        if (state.view === "settings") render();
      };
      await call("stt_download", { events: ch }).catch(() => {});
      await refresh();
      return;
    }
    case "stt-remove": await call("stt_remove"); await refresh(); return;
    case "away-start": {
      const apps = (document.querySelector<HTMLInputElement>('[name="away_apps"]')?.value ?? "").split(",").map((x) => x.trim()).filter(Boolean);
      const hours = Number(document.querySelector<HTMLSelectElement>('[name="away_hours"]')?.value ?? "2");
      try { state.away = await call<AwayStatus>("away_start", { hours, apps }); state.awayError = ""; }
      catch (e) { state.awayError = String(e); }
      await refresh(); return;
    }
    case "away-stop": state.away = await call<AwayStatus>("away_stop"); state.awayError = ""; await refresh(); return;
    case "perm": await call("desktop_permission_action", { kind: el.dataset.kind }).catch((e) => { alert(String(e)); }); await refresh(); return;
    case "policy-dir": await call("open_data_dir"); return;
    case "notice-open": await call("notice_open", { id: Number(el.dataset.id) }).catch((e) => { alert(String(e)); }); return;
    case "notices-read-all": await call("notice_read_all").catch((e) => { alert(String(e)); }); return;
    case "script-view": {
      const { path = "", sha = "" } = el.dataset;
      state.preview[`${path}|${sha}`] = await call<string>("script_preview", { path, sha256: sha }).catch((e) => String(e));
      render(); return;
    }
    case "script-approve": {
      const { path = "", sha = "" } = el.dataset;
      // approves EXACTLY the request's hash; if the file changed, the backend refuses
      await call("approve_script", { path, sha256: sha }).catch((e) => { alert(String(e)); });
      state.preview = {}; await refresh(); return;
    }
    case "script-revoke": await call("revoke_script", { path: el.dataset.path ?? "" }).catch((e) => { alert(String(e)); }); state.preview = {}; await refresh(); return;
    case "script-dismiss": await call("dismiss_script", { path: el.dataset.path ?? "" }); await refresh(); return;
    case "link-no": await call("dismiss_link"); state.link = null; break;
    case "link-ok":
      state.form.busy = true; state.form.error = ""; render();
      try { await call("confirm_link"); state.link = null; } catch (e) { state.form.error = String(e); }
      state.form.busy = false; break;
  }
  void st;
  await refresh();
}

// Approve/deny without the mouse: the robot is using the pointer, so the keyboard handles the first request.
window.addEventListener("keydown", (ev) => {
  if (state.view !== "confirm" || !state.confirms.length || ev.repeat) return;
  if (ev.key !== "Enter" && ev.key !== "Escape") return;
  const el = ev.target as HTMLElement | null;
  if (el && el.closest("button,a,input,textarea,select")) return; // focus already has its own Enter
  ev.preventDefault();
  void call("resolve_confirm", { id: state.confirms[0].id, decision: ev.key === "Enter" ? "approve" : "deny" }).then(refresh);
});

app.addEventListener("click", (ev) => {
  const t = (ev.target as HTMLElement).closest<HTMLElement>("[data-view],[data-act],[data-dec],[data-toggle]");
  if (!t) return;
  if (t.dataset.view) { state.view = t.dataset.view as View; render(); return; }
  if (t.dataset.act) { void act(t.dataset.act, t); return; }
  if (t.dataset.dec) {
    const id = t.closest<HTMLElement>("[data-id]")?.dataset.id;
    if (id) void call("resolve_confirm", { id, decision: t.dataset.dec }).then(refresh);
    return;
  }
  if (t.dataset.toggle) {
    const on = t.getAttribute("aria-checked") !== "true";
    t.setAttribute("aria-checked", String(on));
    const cmd: Record<string, string> = {
      autostart: "set_autostart", unattended: "set_unattended", read_only: "set_read_only", local_stt: "stt_enable",
    };
    // autostart/unattended may be refused (no allowed folder…): warns and the refresh reverts the button
    const kind = t.dataset.toggle.startsWith("notice:") ? t.dataset.toggle.slice("notice:".length) : "";
    const p = (kind ? call("set_notice", { kind, enabled: on }) : call(cmd[t.dataset.toggle] ?? "set_confirm_live", { enabled: on }))
      .catch((e) => { alert(String(e)); });
    void p.then(refresh);
  }
});

const focusBox = (key: string): void => {
  [...document.querySelectorAll<HTMLInputElement>("input[data-q]")].find((b) => b.dataset.q === key)?.focus();
};

/** What a `data-q` box belongs to: a card ("card:3") or a draft ("art:a1b2"). */
function boxTarget(key: string): { card?: InsightCard; art?: Artifact } {
  const [kind, id] = key.split(":");
  const i = state.meeting?.state.insights;
  return kind === "card" ? { card: i?.cards.find((c) => c.id === Number(id)) } : { art: i?.arts.find((a) => a.id === id) };
}

function sendBox(key: string): void {
  const m = state.meeting;
  const { card, art } = boxTarget(key);
  const text = (card?.q ?? art?.q ?? "").trim();
  if (!m?.live || !text) return;
  if (card && !card.pending) { card.pending = true; card.failed = false; card.answer = ""; m.ask(String(card.id), card.title, text); }
  if (art && !art.refining) { art.refining = true; art.editing = false; m.refine(art.id, text); }
  paintInsights();
}

app.addEventListener("input", (ev) => {
  const i = ev.target as HTMLInputElement;
  if (i.dataset?.q) { const { card, art } = boxTarget(i.dataset.q); const x = card ?? art; if (x) x.q = i.value; return; }
  if (i.name === "server") state.form.server = i.value;
  if (i.name === "code") state.form.code = i.value;
  if (state.meetingPick) {
    if (i.name === "mp-context") state.meetingPick.context = i.value;
    if (i.name === "mp-paths") state.meetingPick.paths = i.value;
  }
  if (i.name === "chatq") {
    state.chat.draft = i.value;
    const r = document.getElementById("chat-route");
    if (r) r.textContent = routeLine();
    updatePick(i as unknown as HTMLTextAreaElement);
  }
});
app.addEventListener("keydown", (ev) => {
  const el = ev.target as HTMLElement;
  // these boxes sit inside the chat form: Enter must not send the chat message
  if (el.dataset?.q) { if (ev.key === "Enter" && !ev.isComposing) { ev.preventDefault(); sendBox(el.dataset.q); } return; }
  if (el.getAttribute?.("name") !== "chatq") return;
  const pk = state.chat.pick;
  if (pk && pk.items.length && !ev.isComposing) {
    const move = (d: number) => { ev.preventDefault(); pk.active = (pk.active + d + pk.items.length) % pk.items.length; patchPick(); };
    if (ev.key === "ArrowDown") return move(1);
    if (ev.key === "ArrowUp") return move(-1);
    if (ev.key === "Enter" || ev.key === "Tab") { ev.preventDefault(); choosePick(pk.active); return; }
  }
  if (pk && ev.key === "Escape") { ev.stopPropagation(); state.chat.pick = null; patchPick(); return; }
  if (ev.key === "Enter" && !ev.shiftKey && !ev.isComposing) { ev.preventDefault(); void sendChat(); }
});
addEventListener("keydown", (ev) => { if (ev.key === "Escape" && !state.expanded) void call("panel_hide"); });
addEventListener("focus", loadBots);
app.addEventListener("change", (ev) => {
  const i = ev.target as HTMLInputElement;
  if (i.dataset && "lang" in i.dataset) { void state.meeting?.setLanguage(i.value); return; }
  if (i.name === "meeting_language") { void call<string>("meeting_language", { lang: i.value }).then((c) => { if (state.settings) state.settings.meeting_language = c; }).catch(() => {}); return; }
  if (i.dataset && "mic" in i.dataset) { void state.meeting?.switchMic(i.value); return; }
  if (i.name === "mp-profile" && state.meetingPick) { state.meetingPick.profile = i.value; return; }
  const tk = i.dataset?.todo;
  if (tk) {
    const td = state.chat.msgs[Number(i.dataset.i)]?.todo;
    if (td) {
      if (tk === "chk") td.items[Number(i.dataset.n)].on = i.checked;
      else if (tk === "board") { td.board = i.value; td.lane = td.boards.find((b) => b.path === i.value)?.lanes[0]?.id ?? ""; patchChat(); }
      else if (tk === "lane") td.lane = i.value;
      else if (tk === "cal") td.calendar = i.value;
    }
    return;
  }
  if (i.name === "device_name") void call("set_device_name", { name: i.value }).then(refresh);
});
app.addEventListener("submit", async (ev) => {
  ev.preventDefault();
  if ((ev.target as HTMLElement).id === "chat-form") { void sendChat(); return; }
  const f = state.form;
  f.error = ""; f.busy = true; render();
  try { await call("pair_with_code", { server: f.server, code: f.code }); f.code = ""; state.view = "chat"; }
  catch (e) { f.error = String(e); }
  f.busy = false;
  await refresh();
});

on<Status>("status", (s) => { state.status = s; render(); void call<Settings>("get_settings").then((x) => { state.settings = x; setLanguage(x.account_lang); render(); }); });
on<Confirm[]>("confirms", (c) => { state.confirms = c; if (c.length) state.view = "confirm"; render(); });
on<{ path: string }>("note-deleted", (e) => {
  const m = state.meeting;
  if (m) { m.state.insights.arts = m.state.insights.arts.filter((x) => x.path !== e.path); paintInsights(); }
  for (const msg of state.chat.msgs) if (msg.links) msg.links = msg.links.filter((l) => l.path !== e.path);
  patchChat();
});
on<ChatEvent>("pointchat-event", (e) => { applyEvent(state.chat, e, fmtErr, fmtNote); patchChat(); });
on<null>("pointchat-context", () => void refreshCtx());
window.addEventListener("pagehide", () => { void state.voice?.stop(); void state.meeting?.stop(); });
on<string>("panel-view", (v) => { state.view = v as View; render(); });
on<string>("panel-mode", (m) => { state.expanded = m === "window"; render(); });
// The pill (src/../public/dock.html) asks for mute/stop here: this page owns the call and the conversation.
on<string>("dock-action", (a) => {
  if (a === "meeting") { if (!meetingOn() && !state.meetingAsk && !state.meetingPick) void toggleMeeting(); }
  else if (a === "mute") { if (meetingOn()) state.meeting?.toggleMute(); else state.voice?.toggleMute(); }
  else if (a === "stop") void (meetingOn() ? state.meeting?.stop() : voiceOn() ? state.voice?.stop() : state.chat.busy ? stopChat() : undefined);
});
on<null>("notices", () => void call<Notice[]>("notice_list").then((l) => { state.notices = l; if (state.view === "notices") render(); }));
on<Activity>("activity", (a) => { state.activity = [a, ...state.activity].slice(0, 100); if (state.view === "activity") render(); });
on<LocalServer>("local-server", (l) => { state.local = l; render(); });
on<{ server: string }>("pair_link", (p) => { state.link = p.server; render(); });

setLanguage(null); // until settings arrive: device language
void (async () => {
  state.info = await call<AppInfo>("app_info");
  if (standalone()) state.local = await call<LocalServer>("local_server_state");
  state.expanded = await call<boolean>("panel_is_expanded").catch(() => false);
  await refresh();
  state.notices = await call<Notice[]>("notice_list").catch(() => []);
  loadBots();
  void refreshCtx();
  const v = q.get("view") as View | null;
  if (v) state.view = v;
  else if (state.confirms.length || mockMode === "pending") state.view = "confirm";
  render();
})();
