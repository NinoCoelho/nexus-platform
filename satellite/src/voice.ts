// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Voice call state, free of the DOM and of Tauri so it can be unit-tested (voice.test.mjs).
// The Rust side (src-tauri/src/voice.rs) owns the socket; `voice-call.ts` is the browser glue.

export type Phase = "idle" | "connecting" | "listening" | "thinking" | "speaking";

export interface VoiceMsg { role: "u" | "a" | "e"; text: string }

export interface VoiceState {
  phase: Phase;
  /** Messages produced since the call started (the caller merges them into the chat list). */
  msgs: VoiceMsg[];
}

export const newVoice = (): VoiceState => ({ phase: "idle", msgs: [] });

/** True when the microphone must not reach the agent right now: muted by hand, or auto-mute while
 *  the agent is speaking (stops it hearing itself on speakers, at the cost of barge-in). */
export const micGated = (muted: boolean, autoMute: boolean, phase: Phase): boolean =>
  muted || (autoMute && phase === "speaking");

/** What the server/Rust side sends as JSON on the call channel. */
export interface VoiceEvent {
  type: string;
  text?: string;
  role?: string;
  final?: boolean;
  code?: number;
  reason?: string;
}

export type VoiceErrKind = "mic" | "unpaired" | "disabled" | "busy" | "unavailable" | "other";

/** Raw failure text (Rust handshake detail, close reason, browser exception name) → what a person can act on. */
export function classifyVoiceError(detail: string): VoiceErrKind {
  if (/NotAllowedError|PermissionDenied|NotFoundError|mic_denied|Permission denied/i.test(detail)) return "mic";
  if (/^not_paired|HTTP 40[13]\b|unpaired|^auth:|device_revoked/.test(detail)) return "unpaired";
  if (/voice_disabled|HTTP 4\d\d.*voice/i.test(detail)) return "disabled";
  if (/^busy|too_many_calls/.test(detail)) return "busy";
  if (/worker_unavailable|^timeout|HTTP 50[234]|worker unavailable|refused|unreachable/i.test(detail)) return "unavailable";
  return "other";
}

/** Applies one JSON event from the call. Pure: returns nothing, mutates `s`. */
export function applyVoiceEvent(s: VoiceState, e: VoiceEvent, fmtErr: (detail: string) => string): void {
  switch (e.type) {
    case "ready":
      s.phase = "listening";
      break;
    case "transcript": {
      const text = (e.text ?? "").trim();
      if (!text || !e.final) break;
      if (e.role === "user") {
        s.msgs.push({ role: "u", text });
        s.phase = "thinking";
      } else {
        s.msgs.push({ role: "a", text });
        // the audio is still playing: `playbackDrained` returns us to listening
        if (s.phase === "thinking") s.phase = "listening";
      }
      break;
    }
    case "interrupt":
      if (s.phase === "speaking" || s.phase === "thinking") s.phase = "listening";
      break;
    case "error":
      s.msgs.push({ role: "e", text: fmtErr(e.text ?? "unknown") });
      break;
    case "closed": {
      // the server refused or dropped the call: a reason beats a silent hang-up
      const detail = e.reason || (e.code && e.code !== 1000 ? `closed ${e.code}` : "");
      if (detail) s.msgs.push({ role: "e", text: fmtErr(detail) });
      break;
    }
    case "end":
      s.phase = "idle";
      break;
  }
}

/** First agent audio of a reply arrived. */
export function audioArrived(s: VoiceState): void {
  if (s.phase === "listening" || s.phase === "thinking") s.phase = "speaking";
}

/** Playback queue emptied (the agent finished talking, or was cut off). */
export function playbackDrained(s: VoiceState): void {
  if (s.phase === "speaking") s.phase = "listening";
}

// ---- PCM16 <-> Float32 (WebAudio uses Float32 in [-1, 1]) ---------------------------------------------

export function floatToPcm16(f: Float32Array): Int16Array {
  const out = new Int16Array(f.length);
  for (let i = 0; i < f.length; i++) {
    const v = Math.max(-1, Math.min(1, f[i]));
    out[i] = v < 0 ? Math.round(v * 0x8000) : Math.round(v * 0x7fff);
  }
  return out;
}

/** Little-endian PCM16 bytes → Float32. A dangling odd byte is ignored. */
export function pcm16ToFloat(buf: ArrayBuffer): Float32Array {
  const n = buf.byteLength >> 1;
  const view = new DataView(buf);
  const out = new Float32Array(n);
  for (let i = 0; i < n; i++) out[i] = view.getInt16(i * 2, true) / 0x8000;
  return out;
}

/** Group incoming chunks so playback creates one buffer per ~`minBytes`, not one per 20 ms packet. */
export class Coalescer {
  private parts: Uint8Array[] = [];
  private size = 0;
  private readonly minBytes: number;
  // explicit field, not a parameter property: node's type stripping (the tests) only erases types
  constructor(minBytes: number) { this.minBytes = minBytes; }

  /** Adds a chunk; returns a merged buffer once enough bytes are waiting, else null. */
  push(chunk: ArrayBuffer): ArrayBuffer | null {
    this.parts.push(new Uint8Array(chunk));
    this.size += chunk.byteLength;
    return this.size >= this.minBytes ? this.take() : null;
  }

  /** Whatever is waiting (timer / end of reply). Always even-length (whole samples). */
  take(): ArrayBuffer | null {
    if (!this.size) return null;
    const out = new Uint8Array(this.size);
    let o = 0;
    for (const p of this.parts) { out.set(p, o); o += p.length; }
    this.parts = [];
    this.size = 0;
    return out.buffer.slice(0, out.length & ~1);
  }

  /** Bytes waiting (read-only: does not consume them). */
  get pending(): number { return this.size; }

  clear(): void { this.parts = []; this.size = 0; }
}
