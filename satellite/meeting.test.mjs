import test from "node:test";
import assert from "node:assert/strict";
import { applyMeetingEvent, classifyMeetingError, classifySystemAudioError, elapsedLabel, meetingContext, newMeeting } from "./src/meeting.ts";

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

test("elapsed label", () => {
  assert.equal(elapsedLabel(0, 65_000), "01:05");
  assert.equal(elapsedLabel(0, 3_725_000), "1:02:05");
  assert.equal(elapsedLabel(10_000, 0), "00:00");
});

test("the agent gets the transcript path and only what is new since its last message", () => {
  const s = newMeeting();
  s.folder = "meetings/2026-12-21-1430";
  ev(s, { type: "transcript", speaker: "Você", text: "vamos falar do ETL" });
  ev(s, { type: "transcript", speaker: "Outros", text: "o prazo é sexta" });
  const first = meetingContext(s);
  assert.match(first, /meetings\/2026-12-21-1430\/transcript\.md/);
  assert.match(first, /Você: vamos falar do ETL\nOutros: o prazo é sexta$/);
  assert.match(meetingContext(s), /No new transcript lines/);
  ev(s, { type: "transcript", speaker: "Outros", text: "e o orçamento?" });
  const third = meetingContext(s);
  assert.match(third, /Outros: e o orçamento\?$/);
  assert.doesNotMatch(third, /ETL/);
});

test("a long stretch of transcript is cut to its tail", () => {
  const s = newMeeting();
  s.folder = "m";
  for (let i = 0; i < 200; i++) ev(s, { type: "transcript", speaker: "Outros", text: `frase número ${i} com algum texto para encher` });
  const c = meetingContext(s, 500);
  assert.ok(c.length < 1000);
  assert.match(c, /frase número 199/);
  assert.match(c, /…/);
});

test("insights: off by default, cards stack newest first and the contextual actions are replaced", () => {
  const s = newMeeting();
  assert.equal(s.insights.on, false);
  ev(s, { type: "insights_state", enabled: true });
  ev(s, { type: "topic", topic: "Migração do ERP", locked: false });
  ev(s, { type: "insights", items: [{ kind: "acronym", title: "SLA", body: "a" }], actions: [{ label: "Fluxo", prompt: "p" }] });
  ev(s, { type: "insights", items: [{ kind: "risk", title: "Prazo", body: "b" }] });
  assert.equal(s.insights.on, true);
  assert.equal(s.insights.topic, "Migração do ERP");
  assert.deepEqual(s.insights.cards.map((c) => c.title), ["Prazo", "SLA"]);
  assert.equal(s.insights.actions.length, 1); // no "actions" key keeps the screen as it is
  ev(s, { type: "insights", items: [], actions: [{ label: "Outra", prompt: "q" }] });
  assert.equal(s.insights.actions[0].label, "Outra");
  ev(s, { type: "insights", items: [], actions: [] }); // the model says nothing fits now: the buttons go away
  assert.equal(s.insights.actions.length, 0);
});

test("insights: a draft goes pending → ready (with its path) or error", () => {
  const s = newMeeting();
  ev(s, { type: "artifact_pending", id: "architecture", label: "Arquitetura" });
  ev(s, { type: "artifact", id: "architecture", label: "Arquitetura", path: "meetings/m/artifacts/a.md" });
  ev(s, { type: "artifact_pending", id: "risks", label: "Riscos" });
  ev(s, { type: "artifact_error", id: "risks", label: "Riscos" });
  assert.deepEqual(s.insights.arts.map((a) => a.state).sort(), ["error", "ready"]);
  assert.equal(s.insights.arts.find((a) => a.state === "ready").path, "meetings/m/artifacts/a.md");
});

test("note window markdown: escapes HTML, keeps tables, code and mermaid blocks, splits frontmatter", async () => {
  const { renderMarkdown, splitFrontmatter } = await import("./src/note-md.ts");
  const { meta, body } = splitFrontmatter("---\ntype: meeting-artifact\ntitle: Glossário\n---\n\n# Oi <script>alert(1)</script>\n");
  assert.equal(meta.title, "Glossário");
  const html = renderMarkdown(body + "\n| A | B |\n|---|---|\n| **x** | y |\n\n```mermaid\ngraph TD;A-->B\n```\n\n- um\n- dois\n[link](http://x)");
  assert.doesNotMatch(html, /<script/);
  assert.match(html, /&lt;script&gt;/);
  assert.match(html, /<table>.*<strong>x<\/strong>/s);
  assert.match(html, /<pre class="mermaid">graph TD;A--&gt;B<\/pre>/);
  assert.match(html, /<ul>\s*<li>um<\/li>\s*<li>dois<\/li>/);
  assert.doesNotMatch(html, /href=/); // a note never navigates the window
});

test("action items found in the report become a card, nothing is pre-sent", () => {
  const s = newMeeting();
  ev(s, { type: "end", meeting_id: "2026-12-21-1430", folder: "meetings/2026-12-21-1430", lines: 5,
    action_items: [{ title: "Enviar proposta", owner: "Ana", due: "2026-12-24", context: "" }, { title: "" }] });
  const card = s.msgs.at(-1);
  assert.equal(card.todo.state, "idle");
  assert.equal(card.todo.items.length, 1);
  assert.equal(card.todo.items[0].on, true);
  assert.equal(card.todo.board, "");
  ev(s, { type: "end", meeting_id: "x", folder: "meetings/x", lines: 5, action_items: [] });
  assert.equal(s.msgs.at(-1).todo, undefined);
});

test("two drafts finishing out of order each fill their own button; a cancelled one disappears", () => {
  const s = newMeeting();
  ev(s, { type: "artifact_pending", id: "a1", label: "Glossário" });
  ev(s, { type: "artifact_pending", id: "a2", label: "Fluxo" });
  ev(s, { type: "artifact_pending", id: "a2", label: "Fluxo" }); // the client already added it: no duplicate
  ev(s, { type: "artifact", id: "a1", label: "Glossário", path: "meetings/m/artifacts/glossario-9.md" });
  ev(s, { type: "artifact", id: "a2", label: "Fluxo", path: "meetings/m/artifacts/fluxo-5.md" });
  const by = Object.fromEntries(s.insights.arts.map((a) => [a.label, a.path]));
  assert.equal(s.insights.arts.length, 2);
  assert.equal(by["Glossário"], "meetings/m/artifacts/glossario-9.md");
  assert.equal(by["Fluxo"], "meetings/m/artifacts/fluxo-5.md");
  ev(s, { type: "artifact_pending", id: "a3", label: "Riscos" });
  ev(s, { type: "artifact_cancelled", id: "a3", label: "Riscos" });
  assert.equal(s.insights.arts.some((a) => a.id === "a3"), false);
});

import { SilenceWatch, SILENT_SECS, chooseMic, isVirtualMic, pcmPeak } from "./src/meeting.ts";

test("silence watch warns once after a quiet stretch and recovers; a short gap never warns", () => {
  const w = new SilenceWatch();
  for (let i = 0; i < SILENT_SECS - 1; i++) assert.equal(w.tick(0), null);
  assert.equal(w.tick(3), true);
  assert.equal(w.tick(0), null, "no repeated warning");
  assert.equal(w.tick(500), false);
  assert.equal(w.tick(500), null);
  for (let i = 0; i < SILENT_SECS - 1; i++) w.tick(0);
  assert.equal(w.tick(900), null);
});

test("pcmPeak reads the loudest PCM16 sample", () => {
  assert.equal(pcmPeak(new Int16Array([0, -1200, 300]).buffer), 1200);
  assert.equal(pcmPeak(new ArrayBuffer(0)), 0);
});

test("the microphone choice avoids virtual devices and respects the saved one", () => {
  const mics = [{ id: "default", label: "BlackHole 2ch" }, { id: "a", label: "BlackHole 2ch" }, { id: "b", label: "MacBook Pro Microphone" }];
  assert.ok(isVirtualMic("Zoom Audio Device") && !isVirtualMic("MacBook Pro Microphone"));
  assert.equal(chooseMic(mics, null, "a"), "b", "default is virtual → a real one");
  assert.equal(chooseMic(mics, "a", "a"), "a", "saved wins while plugged in");
  assert.equal(chooseMic(mics, "gone", "a"), "b", "saved but unplugged");
  assert.equal(chooseMic([{ id: "default", label: "Studio Mic" }, { id: "b", label: "X" }], null, "default"), undefined, "good default is left alone");
  assert.equal(chooseMic([{ id: "default", label: "BlackHole" }], null, "default"), undefined, "nothing better exists");
});

test("the detected language reaches the state; starting a meeting resets it", () => {
  const s = newMeeting();
  assert.deepEqual([s.lang, s.langDetected], ["auto", false]);
  ev(s, { type: "language", lang: "pt", detected: true });
  assert.deepEqual([s.lang, s.langDetected], ["pt", true]);
  ev(s, { type: "language", lang: "" });
  assert.equal(s.lang, "pt", "an empty code is ignored");
  assert.deepEqual([newMeeting().lang, newMeeting().langDetected], ["auto", false]);
});

test("cards keep their quote and sources; an older server sends neither and offers no extras", () => {
  const s = newMeeting();
  ev(s, { type: "ready", folder: "meetings/m" });
  assert.deepEqual(s.features, []);
  ev(s, { type: "insights", items: [{ kind: "term", title: "A", body: "b" }] });
  assert.equal(s.insights.cards[0].evidence, undefined);
  ev(s, { type: "ready", folder: "meetings/m", features: ["ask", "memory", "refine"] });
  ev(s, { type: "insights", items: [{ kind: "term", title: "B", body: "b", evidence: "said it", sources: ["kb/a.md"] }] });
  assert.deepEqual([s.insights.cards[0].evidence, s.insights.cards[0].sources], ["said it", ["kb/a.md"]]);
  ev(s, { type: "memory_state", enabled: true });
  assert.equal(s.memory, true);
  ev(s, { type: "something_new" }); // unknown events are ignored
});

test("an answer lands on its card; a failure keeps the question to try again", () => {
  const s = newMeeting();
  ev(s, { type: "insights", items: [{ kind: "term", title: "A", body: "b" }] });
  const c = s.insights.cards[0];
  Object.assign(c, { asking: true, pending: true, q: "why?" });
  ev(s, { type: "ask_error", id: String(c.id) });
  assert.deepEqual([c.pending, c.failed, c.q], [false, true, "why?"]);
  ev(s, { type: "answer", id: String(c.id), text: "because", sources: ["kb/a.md"] });
  assert.deepEqual([c.answer, c.failed, c.asking, c.answerSources], ["because", false, false, ["kb/a.md"]]);
  ev(s, { type: "answer", id: "999", text: "nobody" });
});

test("refining a draft keeps it openable and offers one undo", () => {
  const s = newMeeting();
  ev(s, { type: "artifact_pending", id: "a1", label: "Flow" });
  ev(s, { type: "artifact", id: "a1", path: "meetings/m/artifacts/flow-1.md" });
  const a = s.insights.arts[0];
  ev(s, { type: "refine_pending", id: "a1" });
  assert.equal(a.refining, true);
  ev(s, { type: "refined", id: "a1", path: a.path, undo: true });
  assert.deepEqual([a.refining, a.undo, a.state], [false, true, "ready"]);
  ev(s, { type: "refine_error", id: "a1" });
  assert.deepEqual([a.failed, a.state], [true, "ready"]);
  ev(s, { type: "refine_error", id: "a1", cancelled: true });
  assert.equal(a.failed, false);
  ev(s, { type: "refined", id: "a1", path: a.path, undo: false });
  assert.equal(a.undo, false);
});
