// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Voice call state + PCM helpers (node:test, no dependencies). Requires Node >= 22.6 (type stripping).
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  Coalescer, applyVoiceEvent, audioArrived, classifyVoiceError, floatToPcm16, micGated, newVoice, pcm16ToFloat, playbackDrained,
} from "./src/voice.ts";

const fmt = (d) => `ERR(${d})`;
const ev = (s, e) => applyVoiceEvent(s, e, fmt);

test("a normal turn walks connecting → listening → thinking → speaking → listening", () => {
  const s = newVoice();
  s.phase = "connecting";
  ev(s, { type: "ready" });
  assert.equal(s.phase, "listening");
  ev(s, { type: "transcript", role: "user", text: " que horas são ", final: true });
  assert.equal(s.phase, "thinking");
  assert.deepEqual(s.msgs, [{ role: "u", text: "que horas são" }]);
  audioArrived(s);
  assert.equal(s.phase, "speaking");
  ev(s, { type: "transcript", role: "assistant", text: "Três horas.", final: true });
  assert.equal(s.phase, "speaking", "the audio is still playing");
  playbackDrained(s);
  assert.equal(s.phase, "listening");
  assert.deepEqual(s.msgs.map((m) => m.role), ["u", "a"]);
});

test("interim or empty transcripts are ignored", () => {
  const s = newVoice();
  s.phase = "listening";
  ev(s, { type: "transcript", role: "user", text: "ol", final: false });
  ev(s, { type: "transcript", role: "user", text: "   ", final: true });
  assert.equal(s.msgs.length, 0);
  assert.equal(s.phase, "listening");
});

test("barge-in returns to listening; audio after it speaks again", () => {
  const s = newVoice();
  s.phase = "speaking";
  ev(s, { type: "interrupt" });
  assert.equal(s.phase, "listening");
  audioArrived(s);
  assert.equal(s.phase, "speaking");
  playbackDrained(s);
  playbackDrained(s); // idempotent
  assert.equal(s.phase, "listening");
});

test("playbackDrained / audioArrived never move an idle call", () => {
  const s = newVoice();
  audioArrived(s);
  playbackDrained(s);
  assert.equal(s.phase, "idle");
});

test("server error and a refused call become messages; a clean close adds none", () => {
  const s = newVoice();
  s.phase = "listening";
  ev(s, { type: "error", text: "whisper down" });
  ev(s, { type: "closed", code: 4403, reason: "voice_disabled" });
  ev(s, { type: "closed", code: 1000, reason: "" });
  assert.deepEqual(s.msgs, [
    { role: "e", text: "ERR(whisper down)" },
    { role: "e", text: "ERR(voice_disabled)" },
  ]);
  ev(s, { type: "end" });
  assert.equal(s.phase, "idle");
});

test("failure text → what a person can act on", () => {
  const cases = {
    NotAllowedError: "mic",
    "HTTP 401": "unpaired",
    not_paired: "unpaired",
    "auth: Missing": "unpaired",
    voice_disabled: "disabled",
    too_many_calls: "busy",
    busy: "busy",
    worker_unavailable: "unavailable",
    timeout: "unavailable",
    "HTTP 503": "unavailable",
    "something odd": "other",
  };
  for (const [raw, kind] of Object.entries(cases)) assert.equal(classifyVoiceError(raw), kind, raw);
});

test("floatToPcm16: clamps, full scale and silence", () => {
  const out = floatToPcm16(new Float32Array([0, 1, -1, 2, -2, 0.5]));
  assert.deepEqual([...out], [0, 32767, -32768, 32767, -32768, 16384]);
});

test("pcm16ToFloat inverts floatToPcm16 within quantisation, and ignores a dangling byte", () => {
  const src = new Float32Array([0, 0.25, -0.5, 0.999]);
  const back = pcm16ToFloat(floatToPcm16(src).buffer);
  src.forEach((v, i) => assert.ok(Math.abs(back[i] - v) < 1e-3));
  assert.equal(pcm16ToFloat(new Uint8Array([1, 0, 2]).buffer).length, 1);
});

test("Coalescer merges small packets, keeps order, never loses a byte, stays sample-aligned", () => {
  const c = new Coalescer(8);
  const bytes = (...n) => new Uint8Array(n).buffer;
  assert.equal(c.push(bytes(1, 2)), null);
  assert.equal(c.pending, 2);
  assert.equal(c.push(bytes(3, 4, 5, 6)), null);
  const merged = c.push(bytes(7, 8));
  assert.deepEqual([...new Uint8Array(merged)], [1, 2, 3, 4, 5, 6, 7, 8]);
  assert.equal(c.pending, 0);
  c.push(bytes(9, 10, 11)); // odd total: the dangling byte is dropped from the output
  assert.deepEqual([...new Uint8Array(c.take())], [9, 10]);
  assert.equal(c.take(), null);
  c.push(bytes(1, 2));
  c.clear();
  assert.equal(c.pending, 0);
});

test("the worklet's PCM conversion matches floatToPcm16 (same constants)", () => {
  const src = readFileSync(new URL("./public/voice-worklet.js", import.meta.url), "utf8");
  assert.match(src, /v < 0 \? Math\.round\(v \* 0x8000\) : Math\.round\(v \* 0x7fff\)/);
  assert.match(src, /registerProcessor\("mic-capture"/);
  const call = readFileSync(new URL("./src/voice-call.ts", import.meta.url), "utf8");
  assert.match(call, /addModule\("\/voice-worklet\.js"\)/);
  assert.match(call, /new AudioWorkletNode\(this\.ctx, "mic-capture"\)/);
});

test("micGated: manual mute always gates; auto-mute only while the agent speaks", () => {
  assert.equal(micGated(false, false, "speaking"), false);
  assert.equal(micGated(true, false, "listening"), true);
  assert.equal(micGated(false, true, "speaking"), true);
  assert.equal(micGated(false, true, "listening"), false);
  assert.equal(micGated(false, true, "thinking"), false);
});
