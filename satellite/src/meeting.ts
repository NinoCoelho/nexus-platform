// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Meeting mode state, free of the DOM and of Tauri so it can be unit-tested (meeting.test.mjs).
// The Rust side (src-tauri/src/meeting.rs) owns the socket; `meeting-call.ts` is the browser glue.

export type MeetingPhase = "idle" | "connecting" | "live" | "saving";

/** One thing to show in the chat list: a transcribed sentence, a small note, or an error. */
export interface MeetingMsg { role: "m" | "t" | "e"; text: string; who?: string }

export interface MeetingState {
  phase: MeetingPhase;
  /** epoch ms when the meeting went live (the dock and the bar show the elapsed time) */
  since: number | null;
  /** system audio (the other participants) is being captured, not just the microphone */
  system: boolean;
  folder: string;
  msgs: MeetingMsg[];
  /** every transcribed sentence so far ("Você: …"), and how many of them the agent has already been given */
  lines: string[];
  sent: number;
}

export const newMeeting = (): MeetingState => ({ phase: "idle", since: null, system: false, folder: "", msgs: [], lines: [], sent: 0 });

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
): void {
  switch (e.type) {
    case "ready":
      s.phase = "live";
      s.since = s.since ?? Date.now();
      s.folder = e.folder ?? s.folder;
      break;
    case "transcript": {
      const text = (e.text ?? "").trim();
      if (text) {
        s.msgs.push({ role: "m", text, who: e.speaker ?? "" });
        s.lines.push(`${e.speaker ?? ""}: ${text}`);
      }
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
      if (e.folder) s.msgs.push({ role: "t", text: fmtSaved(`${e.folder}/transcript.md`, e.lines ?? 0) });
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
