// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Browser glue for meeting mode: the microphone (getUserMedia + AudioWorklet, 16 kHz) → Rust (`meeting_push`).
// The socket, the credential and the system audio live in Rust (src-tauri/src/meeting.rs, sysaudio.rs). State rules
// are in meeting.ts.

import { Channel, invoke } from "@tauri-apps/api/core";
import { applyMeetingEvent, chooseMic, classifySystemAudioError, newInsights, newMeeting, pcmPeak, SilenceWatch, type MeetingEvent, type MeetingState, type MicInfo } from "./meeting.ts";

const RATE = 16000;
const MIC_KEY = "nexus.meeting.mic";
const MEMORY_KEY = "nexus.meeting.memory";
const savedMemory = (): boolean => { try { return localStorage.getItem(MEMORY_KEY) === "1"; } catch { return false; } };
const savedMic = (): string | null => { try { return localStorage.getItem(MIC_KEY); } catch { return null; } };

/** Who the user is in this meeting and what the assistant should know (all optional; the server validates). */
export interface MeetingWho { profile?: string; context?: string; paths?: string[] }

interface Started { language: string; system: boolean; system_error: string; local: boolean; local_error: string }

export class MeetingCall {
  readonly state: MeetingState = newMeeting();
  private ctx: AudioContext | null = null;
  private stream: MediaStream | null = null;
  private node: AudioWorkletNode | null = null;
  private ready = false;
  /** Manual mute of the microphone (silence is sent instead of nothing, so the server's pauses stay honest). */
  muted = false;
  /** inputs the user can pick from (filled once the microphone permission is granted) */
  mics: MicInfo[] = [];
  /** id of the input in use */
  micId = "";
  private readonly watch = new SilenceWatch();
  private peak = 0;
  private tickTimer = 0;
  private source: MediaStreamAudioSourceNode | null = null;

  constructor(
    private readonly onChange: () => void,
    private readonly fmtErr: (detail: string) => string,
    private readonly fmtSaved: (path: string, lines: number) => string,
    private readonly fmtSystem: (kind: "screen" | "other", detail: string) => string,
    private readonly lab: (key: "report" | "transcript" | "template" | "pending" | "reportFail") => string = (k) => k,
    private readonly fmtLocal: (why: string) => string = (w) => w,
  ) {}

  get active(): boolean { return this.state.phase !== "idle"; }
  get live(): boolean { return this.state.phase === "live"; }

  async start(title = "", who: MeetingWho = {}): Promise<void> {
    if (this.active) return;
    this.state.msgs = [];
    this.state.folder = "";
    this.state.lines = [];
    this.state.sent = 0;
    this.state.features = [];
    this.state.memory = false;
    this.state.insights = newInsights();
    this.muted = false;
    this.state.phase = "connecting";
    this.onChange();
    try {
      this.stream = await this.openMic();
      this.ctx = new AudioContext({ sampleRate: RATE });
      await this.ctx.resume();
      await this.ctx.audioWorklet.addModule("/voice-worklet.js");
      this.node = new AudioWorkletNode(this.ctx, "mic-capture");
      this.node.port.onmessage = (e: MessageEvent<ArrayBuffer>) => {
        this.peak = Math.max(this.peak, pcmPeak(e.data));
        if (!this.ready) return;
        const frame = this.muted ? new Uint8Array(e.data.byteLength) : new Uint8Array(e.data);
        void invoke("meeting_push", frame).catch(() => {});
      };
      this.source = this.ctx.createMediaStreamSource(this.stream);
      this.source.connect(this.node);
      this.tickTimer = window.setInterval(() => this.tickMic(), 1000);

      const events = new Channel<MeetingEvent>();
      events.onmessage = (m) => this.onServer(m);
      const r = await invoke<Started>("meeting_start", { title, systemAudio: true, profile: who.profile || null, context: who.context || null, contextPaths: who.paths?.length ? who.paths : null, events });
      this.state.system = r.system;
      this.state.local = r.local;
      this.state.lang = r.language || "auto";
      this.state.langDetected = false;
      if (r.local_error) this.state.msgs.push({ role: "t", text: this.fmtLocal(r.local_error) });
      if (!r.system && r.system_error) {
        this.state.msgs.push({ role: "t", text: this.fmtSystem(classifySystemAudioError(r.system_error), r.system_error) });
      }
      this.ready = true;
      this.restoreMemory();
      this.onChange();
    } catch (e) {
      this.fail(e);
    }
  }

  /** Opens the chosen input (the saved one, or a real one when the default is a virtual device). */
  private async openMic(forced?: string): Promise<MediaStream> {
    const base = { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 };
    const open = (id?: string) => navigator.mediaDevices.getUserMedia({ audio: id ? { ...base, deviceId: { exact: id } } : base });
    let stream = await open(forced ?? undefined);
    if (!forced) {
      // labels are only readable after the permission, so the choice happens on the second look
      await this.refreshMics();
      const defId = stream.getAudioTracks()[0]?.getSettings().deviceId ?? null;
      const want = chooseMic(this.mics, savedMic(), defId);
      if (want && want !== defId) {
        try { const next = await open(want); stream.getTracks().forEach((t) => t.stop()); stream = next; } catch { /* keep the default */ }
      }
    }
    const tr = stream.getAudioTracks()[0];
    this.micId = tr?.getSettings().deviceId ?? "";
    this.state.micName = tr?.label ?? "";
    await this.refreshMics();
    return stream;
  }

  async refreshMics(): Promise<void> {
    try {
      const all = await navigator.mediaDevices.enumerateDevices();
      this.mics = all.filter((d) => d.kind === "audioinput" && d.deviceId).map((d) => ({ id: d.deviceId, label: d.label || d.deviceId }));
    } catch { this.mics = []; }
  }

  /** The user picked another input mid-meeting: swap the source, keep the same worklet, socket and transcript. */
  async switchMic(id: string): Promise<void> {
    if (!this.live || !this.ctx || !this.node || id === this.micId) return;
    try {
      const next = await this.openMic(id);
      this.source?.disconnect();
      this.stream?.getTracks().forEach((t) => t.stop());
      this.stream = next;
      this.source = this.ctx.createMediaStreamSource(next);
      this.source.connect(this.node);
      try { localStorage.setItem(MIC_KEY, id); } catch { /* private mode */ }
      this.watch.reset();
      this.state.micSilent = false;
    } catch (e) {
      const detail = e instanceof DOMException ? e.name : String((e as { message?: string })?.message ?? e);
      this.state.msgs.push({ role: "e", text: this.fmtErr(detail) });
    }
    this.onChange();
  }

  private tickMic(): void {
    if (!this.live) return;
    const t = this.watch.tick(this.peak);
    this.peak = 0;
    if (t === null) return;
    this.state.micSilent = t;
    this.onChange();
  }

  /** The user picked the meeting language (`auto` = detect). Saved for the next meetings too. */
  async setLanguage(code: string): Promise<void> {
    try {
      const saved = await invoke<string>("meeting_language", { lang: code });
      this.state.lang = saved;
      this.state.langDetected = false;
    } catch { /* an invalid code never reaches here (the box only offers real ones) */ }
    this.onChange();
  }

  toggleMute(): void {
    this.muted = !this.muted;
    this.onChange();
  }

  /** Adds something to the transcript by hand. */
  /** Real-time insights on/off (the server keeps the topic and the cards; off by default on every meeting). */
  setInsights(on: boolean): void { void invoke("meeting_ctl", { kind: "insights", enabled: on, id: "", label: "", prompt: "" }).catch(() => {}); }
  /** The user removed a card or a button: the assistant must not offer it (or similar) again. */
  dismiss(text: string): void { void invoke("meeting_ctl", { kind: "dismiss", enabled: false, id: "", label: text, prompt: "" }).catch(() => {}); }
  /** "Other insights, now": a round without waiting for a pause. */
  refresh(): void { void invoke("meeting_ctl", { kind: "refresh", enabled: false, id: "", label: "", prompt: "" }).catch(() => {}); }
  /** Use the reports of earlier meetings as reference material (remembered for the next meetings). */
  setMemory(on: boolean): void {
    this.state.memory = on;
    try { localStorage.setItem(MEMORY_KEY, on ? "1" : "0"); } catch { /* private mode */ }
    this.ctl("memory", { enabled: on });
    this.onChange();
  }
  /** Turns memory back on for a new meeting. Needs both `ready` and the started command: before that the frame is lost. */
  private restoreMemory(): void {
    if (this.ready && !this.state.memory && this.state.features.includes("memory") && savedMemory()) this.setMemory(true);
  }
  /** A question about a card; `title` is how the server knows it. */
  ask(id: string, title: string, question: string): void { this.ctl("ask", { id, label: title, prompt: question }); }
  /** Rewrite a draft following an instruction, or bring the previous version back. */
  refine(id: string, instruction: string): void { this.ctl("refine", { id, prompt: instruction }); }
  undoRefine(id: string): void { this.ctl("undo", { id }); }
  private ctl(kind: string, a: { enabled?: boolean; id?: string; label?: string; prompt?: string }): void {
    void invoke("meeting_ctl", { kind, enabled: false, id: "", label: "", prompt: "", ...a }).catch(() => {});
  }
  /** A draft for the assistant to write into the meeting folder while the user keeps listening. */
  cancel(id: string): void { void invoke("meeting_ctl", { kind: "cancel", enabled: false, id, label: "", prompt: "" }).catch(() => {}); }
  runAction(id: string, label: string, prompt: string): void { void invoke("meeting_ctl", { kind: "action", enabled: false, id, label, prompt }).catch(() => {}); }

  note(kind: "text" | "capture" | "mark", text: string, label = ""): void {
    if (!this.live) return;
    void invoke("meeting_note", { kind, text, label }).catch(() => {});
  }

  /** The user's stop: the server drains and files the transcript, then answers `end`. */
  async stop(): Promise<void> {
    if (!this.active) return;
    this.state.phase = "saving";
    this.stopCapture();
    this.onChange();
    await invoke("meeting_stop").catch(() => {});
  }

  private onServer(m: MeetingEvent): void {
    // a chip the user clicked finished: show the draft right away (the chip stays as a shortcut to reopen it)
    const wasPending = m.type === "artifact" && !!m.path && this.state.insights.arts.some((x) => x.id === m.id && x.state === "pending");
    applyMeetingEvent(this.state, m, this.fmtErr, this.fmtSaved, this.lab);
    if (m.type === "ready") this.restoreMemory();
    // a finished rewrite (or undo) reloads the draft's window
    if (wasPending || (m.type === "refined" && m.path)) void invoke("artifact_open", { path: m.path }).catch(() => {});
    if (m.type === "end" || m.type === "closed") this.teardown();
    this.onChange();
  }

  private fail(e: unknown): void {
    const detail = e instanceof DOMException ? e.name : String((e as { message?: string })?.message ?? e);
    this.state.msgs.push({ role: "e", text: this.fmtErr(detail) });
    void invoke("meeting_stop").catch(() => {});
    this.teardown();
  }

  private stopCapture(): void {
    this.ready = false;
    window.clearInterval(this.tickTimer);
    this.watch.reset();
    this.state.micSilent = false;
    this.source?.disconnect();
    this.source = null;
    this.node?.port.close();
    this.node?.disconnect();
    this.stream?.getTracks().forEach((t) => t.stop());
    void this.ctx?.close().catch(() => {});
    this.node = null; this.stream = null; this.ctx = null;
  }

  private teardown(): void {
    this.stopCapture();
    this.state.phase = "idle";
    this.state.since = null;
    this.state.system = false;
    this.onChange();
  }
}
