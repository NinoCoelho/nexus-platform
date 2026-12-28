import type { TodoCard } from "./chat";
// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Meeting mode state, free of the DOM and of Tauri so it can be unit-tested (meeting.test.mjs).
// The Rust side (src-tauri/src/meeting.rs) owns the socket; `meeting-call.ts` is the browser glue.

export type MeetingPhase = "idle" | "connecting" | "live" | "saving";

/** One thing to show in the chat list: a transcribed sentence, a small note, or an error. */
export interface MeetingLink { label: string; path: string }
export interface MeetingMsg { role: "m" | "t" | "e"; text: string; who?: string; links?: MeetingLink[]; todo?: TodoCard }

export interface InsightCard {
  id: number; kind: string; title: string; body: string;
  /** what was said that the card comes from, and the reference files it rests on (newer servers) */
  evidence?: string; sources?: string[];
  /** "ask about this card": the question box, and the short answer */
  asking?: boolean; q?: string; pending?: boolean; answer?: string; answerSources?: string[]; failed?: boolean;
}
export interface InsightAction { label: string; prompt: string }
/** A draft the user asked for: running, ready (with the vault path) or failed. */
export interface Artifact {
  id: string; label: string; state: "pending" | "ready" | "error"; path?: string;
  /** the instruction box, a rewrite in progress, whether it failed, and whether the previous version can come back */
  editing?: boolean; q?: string; refining?: boolean; failed?: boolean; undo?: boolean;
}
export interface InsightsState { on: boolean; topic: string; locked: boolean; cards: InsightCard[]; actions: InsightAction[]; arts: Artifact[]; seq: number }
export const newInsights = (): InsightsState => ({ on: false, topic: "", locked: false, cards: [], actions: [], arts: [], seq: 0 });

export interface MeetingState {
  insights: InsightsState;
  phase: MeetingPhase;
  /** epoch ms when the meeting went live (the dock and the bar show the elapsed time) */
  since: number | null;
  /** system audio (the other participants) is being captured, not just the microphone */
  system: boolean;
  /** transcribed on this computer (the audio never leaves it) */
  local: boolean;
  folder: string;
  msgs: MeetingMsg[];
  /** every transcribed sentence so far ("Você: …"), and how many of them the agent has already been given */
  lines: string[];
  sent: number;
  /** the microphone has been digitally silent for a while (wrong input, or a virtual device nobody feeds) */
  micSilent: boolean;
  /** label of the input device in use */
  micName: string;
  /** `auto` while the language is still being detected, else the language code in use (set by the user or detected) */
  lang: string;
  /** `lang` came from detection, not from the user */
  langDetected: boolean;
  /** what this server can do beyond the basics (`ready.features`); an older one lists nothing */
  features: string[];
  /** reports of earlier meetings are used as reference material */
  memory: boolean;
}

export const newMeeting = (): MeetingState => ({ phase: "idle", since: null, system: false, local: false, folder: "", msgs: [], lines: [], sent: 0, micSilent: false, micName: "", lang: "auto", langDetected: false, features: [], memory: false, insights: newInsights() });

export interface MeetingEvent {
  type: string;
  channel?: string;
  speaker?: string;
  text?: string;
  kind?: string;
  at?: number;
  meeting_id?: string;
  folder?: string;
  lines?: number;
  code?: number;
  reason?: string;
  enabled?: boolean;
  topic?: string;
  locked?: boolean;
  items?: { kind: string; title: string; body: string; evidence?: string; sources?: string[] }[];
  features?: string[];
  sources?: string[];
  undo?: boolean;
  cancelled?: boolean;
  actions?: InsightAction[];
  action_items?: { title: string; owner?: string | null; due?: string | null; context?: string }[];
  id?: string;
  label?: string;
  path?: string;
  lang?: string;
  detected?: boolean;
  files?: { transcript?: string; report?: string | null; template?: string; drafts?: { label: string; path: string }[] };
}

export type MeetingErrKind = "mic" | "unpaired" | "disabled" | "running" | "unavailable" | "other";

/** Raw failure text (Rust handshake detail, close reason, browser exception name) → what a person can act on. */
export function classifyMeetingError(detail: string): MeetingErrKind {
  if (/NotAllowedError|PermissionDenied|NotFoundError|Permission denied/i.test(detail)) return "mic";
  if (/^not_paired|HTTP 40[13]|unpaired|device_revoked/.test(detail)) return "unpaired";
  if (/voice_disabled|HTTP 403|4403/.test(detail)) return "disabled";
  if (/meeting_running|busy|HTTP 429|4429/.test(detail)) return "running";
  if (/worker_unavailable|1013|HTTP 50[0-9]|timeout/.test(detail)) return "unavailable";
  return "other";
}

/** Why the system audio is missing → a hint key (the rest is "other" and shows the raw detail). */
export function classifySystemAudioError(detail: string): "screen" | "other" {
  return /screen_recording_permission_missing|screen_capture|permission/i.test(detail) ? "screen" : "other";
}

/** Applies one server event. `fmtErr` turns a raw failure into the shown text; `fmtSaved` the "saved at" line. */
export function applyMeetingEvent(
  s: MeetingState,
  e: MeetingEvent,
  fmtErr: (detail: string) => string,
  fmtSaved: (path: string, lines: number) => string,
  lab: (key: "report" | "transcript" | "template" | "pending" | "reportFail") => string = (k) => k,
): void {
  switch (e.type) {
    case "ready":
      s.phase = "live";
      s.since = s.since ?? Date.now();
      s.folder = e.folder ?? s.folder;
      s.features = Array.isArray(e.features) ? e.features : [];
      break;
    case "transcript": {
      const text = (e.text ?? "").trim();
      if (text) {
        s.msgs.push({ role: "m", text, who: e.speaker ?? "" });
        s.lines.push(`${e.speaker ?? ""}: ${text}`);
      }
      break;
    }
    case "report_pending": s.msgs.push({ role: "t", text: lab("pending") }); break;
    case "report_error": s.msgs.push({ role: "e", text: lab("reportFail") }); break;
    case "insights_state": s.insights.on = !!e.enabled; break;
    case "topic": s.insights.topic = e.topic ?? ""; s.insights.locked = !!e.locked; break;
    case "insights": {
      const i = s.insights;
      for (const c of e.items ?? []) i.cards.unshift({ id: ++i.seq, kind: c.kind, title: c.title, body: c.body, evidence: c.evidence, sources: c.sources });
      if (i.cards.length > 40) i.cards.length = 40;
      if (e.actions) i.actions = e.actions; // the model returns the whole list it wants on screen
      break;
    }
    case "language": if (typeof e.lang === "string" && e.lang) { s.lang = e.lang; s.langDetected = !!e.detected; } break;
    case "artifact_pending": if (!s.insights.arts.some((x) => x.id === e.id)) s.insights.arts.unshift({ id: e.id ?? "", label: e.label ?? "", state: "pending" }); break;
    case "artifact_cancelled": s.insights.arts = s.insights.arts.filter((x) => x.id !== e.id); break;
    case "artifact":
    case "artifact_error": {
      const a = s.insights.arts.find((x) => x.id === e.id && x.state === "pending");
      if (a) { a.state = e.type === "artifact" ? "ready" : "error"; a.path = e.path; }
      break;
    }
    case "memory_state": s.memory = !!e.enabled; break;
    case "answer":
    case "ask_error": {
      const c = s.insights.cards.find((x) => String(x.id) === e.id);
      if (!c) break;
      c.pending = false;
      c.failed = e.type === "ask_error";
      if (!c.failed) { c.answer = e.text ?? ""; c.answerSources = e.sources; c.asking = false; c.q = ""; }
      break;
    }
    case "refine_pending":
    case "refined":
    case "refine_error": {
      const a = s.insights.arts.find((x) => x.id === e.id);
      if (!a) break;
      a.refining = e.type === "refine_pending";
      a.failed = e.type === "refine_error" && !e.cancelled;
      if (e.type === "refined") { a.undo = !!e.undo; a.editing = false; a.q = ""; }
      break;
    }
    case "error":
      // a single failed sentence ("stt") is not worth interrupting the user for
      if ((e.text ?? "") !== "stt") s.msgs.push({ role: "e", text: fmtErr(e.text ?? "unknown") });
      break;
    case "closed": {
      const detail = e.reason || (e.code && e.code !== 1000 ? `closed ${e.code}` : "");
      if (detail) s.msgs.push({ role: "e", text: fmtErr(detail) });
      break;
    }
    case "end":
      if (e.folder) {
        // everything the meeting produced is one tap away: report first, then the transcript, the drafts and the template
        const f = e.files ?? {};
        const links: MeetingLink[] = [];
        if (f.report) links.push({ label: lab("report"), path: f.report });
        links.push({ label: lab("transcript"), path: f.transcript ?? `${e.folder}/transcript.md` });
        for (const d of f.drafts ?? []) links.push({ label: d.label, path: d.path });
        if (f.template) links.push({ label: lab("template"), path: f.template });
        s.msgs.push({ role: "t", text: fmtSaved(`${e.folder}/transcript.md`, e.lines ?? 0), links });
        // action items found in the report: a card the user may ignore (nothing is created on its own)
        const todos = (e.action_items ?? []).filter((x) => x && typeof x.title === "string" && x.title);
        if (todos.length && e.meeting_id) {
          s.msgs.push({ role: "t", text: "", todo: {
            meetingId: e.meeting_id, state: "idle", boards: [], calendars: [], board: "", lane: "", calendar: "",
            items: todos.map((x) => ({ title: x.title!, owner: x.owner ?? null, due: x.due ?? null, context: x.context ?? "", on: true })),
          } });
        }
      }
      s.phase = "idle";
      s.since = null;
      s.system = false;
      break;
  }
}

/** "12:05" / "1:02:05" */
export function elapsedLabel(sinceMs: number, nowMs: number): string {
  const s = Math.max(0, Math.floor((nowMs - sinceMs) / 1000));
  const p = (n: number) => String(n).padStart(2, "0");
  return (s >= 3600 ? `${Math.floor(s / 3600)}:` : "") + `${p(Math.floor(s / 60) % 60)}:${p(s % 60)}`;
}

/** Sent in front of the user's message while a meeting is live, so the agent answers with the meeting in mind: where the
 *  full live transcript is (the agent can read it) and what was said since its last message (the tail, bounded). */
export function meetingContext(s: MeetingState, maxChars = 6000): string {
  const file = `${s.folder}/transcript.md`;
  const fresh = s.lines.slice(s.sent);
  s.sent = s.lines.length;
  const head = `[Meeting in progress. The user typed the message below in the chat during the meeting; answer it using the meeting as context. The live transcript is in the vault at ${file} (read it when you need anything older than the lines below).`;
  if (!fresh.length) return `${head} No new transcript lines since your last message.]`;
  let body = fresh.join("\n");
  if (body.length > maxChars) body = "…" + body.slice(body.length - maxChars);
  return `${head} Transcript since your last message:]\n${body}`;
}

// ---- microphone health ---------------------------------------------------------------------------------

/** Peak at or below this over a whole second is digital silence (a live microphone always has a noise floor). */
export const SILENT_PEAK = 8;
/** Seconds of digital silence before warning. */
export const SILENT_SECS = 10;

/** Highest absolute sample of a PCM16 little-endian frame. */
export function pcmPeak(buf: ArrayBuffer): number {
  const v = new Int16Array(buf, 0, buf.byteLength >> 1);
  let p = 0;
  for (let i = 0; i < v.length; i++) { const a = Math.abs(v[i]); if (a > p) p = a; }
  return p;
}

/** Turns one-second peaks into "went silent" / "has signal again" transitions. */
export class SilenceWatch {
  private quiet = 0;
  private silent = false;
  /** `true` the moment the input has been silent for `SILENT_SECS`; `false` when it recovers; `null` otherwise. */
  tick(peak: number): boolean | null {
    if (peak > SILENT_PEAK) {
      this.quiet = 0;
      if (this.silent) { this.silent = false; return false; }
      return null;
    }
    this.quiet += 1;
    if (this.quiet >= SILENT_SECS && !this.silent) { this.silent = true; return true; }
    return null;
  }
  reset(): void { this.quiet = 0; this.silent = false; }
}

/** Devices that carry other apps' audio (or nothing at all), not a person's voice. */
const VIRTUAL_MIC = /blackhole|loopback|soundflower|zoom|teams|aggregate|multi-?output|virtual|obs|krisp|vb-?cable|ndi|background music/i;
export const isVirtualMic = (label: string): boolean => VIRTUAL_MIC.test(label);

export interface MicInfo { id: string; label: string }

/** The input to open: the saved one if it is still plugged in, else the default, unless the default is virtual
 *  and a real one exists. `undefined` = let the browser pick. */
export function chooseMic(mics: MicInfo[], saved: string | null, defaultId: string | null): string | undefined {
  if (saved && mics.some((m) => m.id === saved)) return saved;
  const def = mics.find((m) => m.id === "default") ?? mics.find((m) => m.id === defaultId);
  if (def && !isVirtualMic(def.label)) return undefined;
  const real = mics.find((m) => m.id !== "default" && m.id !== "communications" && !isVirtualMic(m.label));
  return real?.id;
}
