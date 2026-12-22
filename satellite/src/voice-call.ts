// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Browser glue for a voice call: microphone (getUserMedia + AudioWorklet) → Rust (`voice_push`) and
// agent audio (Channel) → WebAudio playback. The socket and the credential live in Rust
// (src-tauri/src/voice.rs); this page never sees a token. Pure state rules are in voice.ts.

import { Channel, invoke } from "@tauri-apps/api/core";
import {
  Coalescer, applyVoiceEvent, audioArrived, micGated, newVoice, pcm16ToFloat, playbackDrained,
  type VoiceEvent, type VoiceState,
} from "./voice.ts";

/** Sample rate used in BOTH directions (the worker resamples Piper's output to it). */
const RATE = 24000;
/** ~60 ms of 24 kHz PCM16: fewer, larger buffers = no gaps between 20 ms packets. */
const COALESCE_BYTES = 2880;
const FLUSH_MS = 30;
/** Small lead so a buffer scheduled "now" is never in the past. */
const LEAD_S = 0.03;

export class VoiceCall {
  readonly state: VoiceState = newVoice();
  private ctx: AudioContext | null = null;
  private stream: MediaStream | null = null;
  private node: AudioWorkletNode | null = null;
  private ready = false;
  private next = 0;
  private sources = new Set<AudioBufferSourceNode>();
  private co = new Coalescer(COALESCE_BYTES);
  private timer: number | null = null;
  /** Manual mute (the button). Resets with every new call. */
  muted = false;
  /** Setting: also mute while the agent speaks. Survives calls (the caller persists it). */
  autoMute = false;

  /** `onChange` fires after every state change; `fmtErr` turns a raw failure into the shown text. */
  constructor(private readonly onChange: () => void, private readonly fmtErr: (detail: string) => string) {}

  get active(): boolean { return this.state.phase !== "idle"; }

  async start(): Promise<void> {
    if (this.active) return;
    this.state.msgs = [];
    this.muted = false;
    this.state.phase = "connecting";
    this.onChange();
    try {
      this.stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
      });
      this.ctx = new AudioContext({ sampleRate: RATE });
      await this.ctx.resume();
      await this.ctx.audioWorklet.addModule("/voice-worklet.js");
      this.node = new AudioWorkletNode(this.ctx, "mic-capture");
      this.node.port.onmessage = (e: MessageEvent<ArrayBuffer>) => {
        // frames only flow once the server said `ready`; a full Rust queue drops them (latency > completeness)
        if (!this.ready) return;
        // A gated mic sends silence instead of nothing: the server's VAD still sees the pause, so a
        // half-said sentence ends, and the stream stays alive.
        const frame = micGated(this.muted, this.autoMute, this.state.phase)
          ? new Uint8Array(e.data.byteLength)
          : new Uint8Array(e.data);
        void invoke("voice_push", frame).catch(() => {});
      };
      this.ctx.createMediaStreamSource(this.stream).connect(this.node);

      const events = new Channel<ArrayBuffer | VoiceEvent>();
      events.onmessage = (m) => this.onServer(m);
      await invoke("voice_start", { rate: RATE, events });
    } catch (e) {
      this.fail(e);
    }
  }

  toggleMute(): void {
    this.muted = !this.muted;
    this.onChange();
  }

  setAutoMute(on: boolean): void {
    this.autoMute = on;
    this.onChange();
  }

  /** What the status line should say about the microphone. */
  get micMuted(): boolean { return micGated(this.muted, this.autoMute, this.state.phase); }

  /** The user's own stop button. */
  async stop(): Promise<void> {
    if (!this.active) return;
    await invoke("voice_stop").catch(() => {});
    this.teardown();
  }

  /** Cuts the agent off locally and tells the server (the server's VAD also does it on speech). */
  interrupt(): void {
    this.flushPlayback();
    playbackDrained(this.state);
    void invoke("voice_control", { kind: "interrupt" }).catch(() => {});
    this.onChange();
  }

  private onServer(m: ArrayBuffer | VoiceEvent): void {
    if (m instanceof ArrayBuffer) {
      audioArrived(this.state);
      const merged = this.co.push(m);
      if (merged) this.play(merged);
      else if (this.timer === null) this.timer = window.setTimeout(() => this.flushTimer(), FLUSH_MS);
      this.onChange();
      return;
    }
    if (m.type === "ready") this.ready = true;
    if (m.type === "interrupt") this.flushPlayback();
    applyVoiceEvent(this.state, m, this.fmtErr);
    if (m.type === "end" || m.type === "closed") this.teardown();
    this.onChange();
  }

  private flushTimer(): void {
    this.timer = null;
    const rest = this.co.take();
    if (rest) this.play(rest);
  }

  private play(bytes: ArrayBuffer): void {
    const ctx = this.ctx;
    if (!ctx) return;
    const f = pcm16ToFloat(bytes);
    if (!f.length) return;
    const buf = ctx.createBuffer(1, f.length, RATE);
    buf.copyToChannel(f as Float32Array<ArrayBuffer>, 0);
    const src = ctx.createBufferSource();
    src.buffer = buf;
    src.connect(ctx.destination);
    const at = Math.max(ctx.currentTime + LEAD_S, this.next);
    src.start(at);
    this.next = at + buf.duration;
    this.sources.add(src);
    src.onended = () => {
      this.sources.delete(src);
      // drained only when nothing is playing AND nothing is still waiting to be scheduled
      if (!this.sources.size && !this.co.pending) {
        playbackDrained(this.state);
        this.onChange();
      }
    };
  }

  /** Barge-in / end: stop everything queued and forget what was waiting to be scheduled. */
  private flushPlayback(): void {
    if (this.timer !== null) { clearTimeout(this.timer); this.timer = null; }
    this.co.clear();
    for (const s of this.sources) { s.onended = null; try { s.stop(); } catch { /* already ended */ } }
    this.sources.clear();
    this.next = 0;
  }

  private fail(e: unknown): void {
    const detail = e instanceof DOMException ? e.name : String((e as { message?: string })?.message ?? e);
    this.state.msgs.push({ role: "e", text: this.fmtErr(detail) });
    void invoke("voice_stop").catch(() => {});
    this.teardown();
  }

  private teardown(): void {
    this.ready = false;
    this.flushPlayback();
    this.node?.port.close();
    this.node?.disconnect();
    this.stream?.getTracks().forEach((t) => t.stop());
    void this.ctx?.close().catch(() => {});
    this.node = null; this.stream = null; this.ctx = null;
    this.state.phase = "idle";
    this.onChange();
  }
}
