import test from "node:test";
import assert from "node:assert/strict";
import { applyMeetingEvent, classifyMeetingError, classifySystemAudioError, elapsedLabel, enterTarget, newMeeting } from "./src/meeting.ts";

const fmtErr = (d) => `ERR:${d}`;
const fmtSaved = (p, n) => `saved ${p} (${n})`;
const ev = (s, e) => applyMeetingEvent(s, e, fmtErr, fmtSaved);

test("a meeting goes live, collects sentences from both sides and files the transcript at the end", () => {
  const s = newMeeting();
  s.phase = "connecting";
  ev(s, { type: "ready", folder: "meetings/2026-12-21-1430" });
  assert.equal(s.phase, "live");
  assert.ok(s.since);
  ev(s, { type: "transcript", speaker: "Você", text: " bom dia " });
  ev(s, { type: "transcript", speaker: "Outros", text: "bom dia" });
  ev(s, { type: "transcript", speaker: "Outros", text: "   " });
  assert.deepEqual(s.msgs.map((m) => [m.who, m.text]), [["Você", "bom dia"], ["Outros", "bom dia"]]);
  ev(s, { type: "end", folder: "meetings/2026-12-21-1430", lines: 2 });
  assert.equal(s.phase, "idle");
  assert.equal(s.since, null);
  assert.equal(s.msgs.at(-1).text, "saved meetings/2026-12-21-1430/transcript.md (2)");
});

test("a failed sentence stays quiet, a real error is shown", () => {
  const s = newMeeting();
  ev(s, { type: "error", text: "stt" });
  assert.equal(s.msgs.length, 0);
  ev(s, { type: "error", text: "transcript_unavailable" });
  assert.equal(s.msgs[0].role, "e");
  ev(s, { type: "closed", code: 4403, reason: "voice_disabled" });
  assert.match(s.msgs[1].text, /voice_disabled/);
  ev(s, { type: "closed", code: 1000 });
  assert.equal(s.msgs.length, 2);
});

test("error classification", () => {
  assert.equal(classifyMeetingError("NotAllowedError"), "mic");
  assert.equal(classifyMeetingError("HTTP 401"), "unpaired");
  assert.equal(classifyMeetingError("voice_disabled"), "disabled");
  assert.equal(classifyMeetingError("meeting_running"), "running");
  assert.equal(classifyMeetingError("worker_unavailable"), "unavailable");
  assert.equal(classifyMeetingError("???"), "other");
  assert.equal(classifySystemAudioError("screen_recording_permission_missing"), "screen");
  assert.equal(classifySystemAudioError("system_audio_unsupported"), "other");
});

test("elapsed label and what Enter does in a meeting", () => {
  assert.equal(elapsedLabel(0, 65_000), "01:05");
  assert.equal(elapsedLabel(0, 3_725_000), "1:02:05");
  assert.equal(elapsedLabel(10_000, 0), "00:00");
  assert.equal(enterTarget(true, false), "meeting");
  assert.equal(enterTarget(true, true), "agent");
  assert.equal(enterTarget(false, false), "agent");
});
