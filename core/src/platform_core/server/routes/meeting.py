# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""``/meeting/ws``: listen to a meeting and transcribe it live (satellite).

Protocol (one meeting per socket):

* client -> server, first frame, text JSON: ``{"type":"start","sample_rate":16000,"title":"","language":"auto|pt|en"}``.
* server -> client: ``{"type":"ready","meeting_id":"...","folder":"meetings/<id>","sample_rate":N}``.
* client -> server, binary: ONE channel byte (0 = microphone "me", 1 = system audio "others") followed by mono
  PCM16 little-endian audio. Text JSON ``{"type":"note","kind":"text|capture|mark","text":"...","label":"..."}`` adds
  something the user wrote or pointed at to the transcript; ``{"type":"stop"}`` ends the meeting.
  ``memory`` (``enabled``), ``ask`` (``id``, ``title``, ``prompt``), ``refine`` (``id``, ``prompt``) and ``undo``
  (``id``) exist when ``ready.features`` lists them; they answer with ``memory_state``, ``answer``/``ask_error`` and
  ``refine_pending``/``refined``/``refine_error``. Unknown frames and events are ignored by both sides.
* server -> client, text JSON: ``transcript`` (``channel``, ``speaker``, ``text``, ``at`` seconds), ``note``,
  ``error``, and a final ``end`` (``meeting_id``, ``folder``, ``lines``).

The transcript lands in the vault (``meetings/<id>/transcript.md``). Listen-only: the agent never speaks here.
Same transport security as ``/voice/ws`` (proxied -> refuse, loopback or bearer) and the same ``can_voice`` gate.
"""

from __future__ import annotations

import asyncio
import json
import logging
from contextlib import contextmanager
import re
from typing import Any

from fastapi import APIRouter, File, HTTPException, Request, Response, UploadFile, WebSocket
from pydantic import BaseModel
from starlette.websockets import WebSocketDisconnect

from ... import host_policy
from ...i18n import ACCOUNT_LANG_HEADER, account_language, remember_account_language
from ... import vault
from ...meeting import MeetingSession, TranscriptFile, new_meeting_id
from ...meeting import actions as meeting_actions
from ...meeting import drafts as meeting_drafts
from ...meeting import report as meeting_report
from ...meeting import store as meeting_store
from ...meeting.kb import KbRetriever
from ...meeting.memory import PastMeetings
from ...meeting.presets import ensure_presets
from ...meeting.profile import MeetingContext, build_context, list_profiles, vocabulary
from ...meeting.insights import CATALOG, InsightEngine, make_complete, slugify
from ...voice.audio import pcm_to_wav
from .voice import _ALLOWED_RATES, _MAX_FRAME_BYTES, _START_TIMEOUT_S, ws_authorized

log = logging.getLogger(__name__)
router = APIRouter()

_NOTE_KINDS = ("text", "capture", "mark")
_MAX_NOTE_CHARS = 4000
_CHANNEL_IDS = {0: "me", 1: "others"}
_LANG_CODE = re.compile(r"^[a-z]{2,3}$")


def _stt_for(language: str):
    """``auto`` lets Whisper detect (meetings are long utterances, detection is reliable); anything else pins it."""
    hint = [None if language == "auto" else language]  # a list: the user (or the satellite's detection) may pin it mid-meeting

    async def stt(pcm: bytes, rate: int) -> str:
        from ...multimodal import transcribe_bytes

        return await transcribe_bytes(pcm_to_wav(pcm, rate), "audio/wav", language=hint[0], realtime=True)

    def pin(code: "str | None") -> None:
        hint[0] = code

    stt.pin = pin  # type: ignore[attr-defined]
    return stt


def _start_language(start: dict) -> str:
    lang = start.get("language")
    if isinstance(lang, str) and lang in ("auto", "pt", "en", "es"):
        return lang
    return (account_language() or "").split("-")[0].lower() or "auto"


@router.websocket("/meeting/ws")
async def meeting_ws(ws: WebSocket) -> None:
    if not ws_authorized(ws):
        await ws.close(code=4401)
        return
    if not host_policy.feature_allowed("can_voice"):
        await ws.close(code=4403)
        return
    remember_account_language(ws.headers.get(ACCOUNT_LANG_HEADER))
    await ws.accept()
    try:
        start: Any = await asyncio.wait_for(ws.receive_json(), _START_TIMEOUT_S)
    except (asyncio.TimeoutError, WebSocketDisconnect, ValueError):
        await ws.close(code=4400)
        return
    if not isinstance(start, dict) or start.get("type") != "start":
        await ws.close(code=4400)
        return
    rate = start.get("sample_rate", 16000)
    if rate not in _ALLOWED_RATES:
        await ws.send_json({"type": "error", "text": f"unsupported sample_rate {rate}"})
        await ws.close(code=4400)
        return
    title = start.get("title") if isinstance(start.get("title"), str) else ""
    try:
        tf = TranscriptFile(new_meeting_id(), title)
    except Exception as exc:  # noqa: BLE001 — plan mode / shared-folder policy / disk
        log.warning("[meeting] cannot create the transcript: %s", exc)
        await ws.send_json({"type": "error", "text": "transcript_unavailable"})
        await ws.close(code=4403)
        return

    async def emit(ev: dict) -> None:
        try:
            await ws.send_json(ev)
        except Exception:  # noqa: BLE001 — peer gone; the loop below notices
            pass

    try:
        mctx = build_context(start)
    except Exception:  # noqa: BLE001 — a bad profile or context never keeps the meeting from starting
        log.warning("[meeting] profile/context ignored", exc_info=True)
        mctx = MeetingContext()
    engine = InsightEngine(make_complete(getattr(ws.app.state, "agent", None)), emit, _start_language(start)[:2], context=mctx, kb=KbRetriever(mctx))
    jobs: set[asyncio.Task] = set()
    drafts: list[tuple[str, str]] = []  # (label, vault path) of what the user asked for during the meeting
    meeting_report.ensure_template(_start_language(start))

    async def emit_and_feed(ev: dict) -> None:
        # the insight engine reads exactly what the transcript file got
        if ev.get("type") == "transcript":
            engine.feed(f"{ev.get('speaker')}: {ev.get('text')}")
        elif ev.get("type") == "note":
            engine.feed(f"(nota do usuário) {ev.get('text')}")
        await emit(ev)

    by_id: dict[str, asyncio.Task] = {}

    async def run_action(aid: str, label: str, prompt: str) -> None:
        await emit({"type": "artifact_pending", "id": aid, "label": label})
        try:
            body = await engine.draft(prompt)
            rel = f"{tf.folder}/artifacts/{slugify(label)}-{int(meeting.elapsed())}.md"
            vault.write_file(rel, f"---\ntype: meeting-artifact\nmeeting: {tf.meeting_id}\ntitle: {label}\n---\n\n# {label}\n\n{body}\n")
            drafts.append((label, rel))
            paths[aid] = rel
            await emit({"type": "artifact", "id": aid, "label": label, "path": rel})
        except asyncio.CancelledError:  # the user pressed cancel on the running button
            if label in engine.done:
                engine.done.remove(label)  # it may be suggested again
            await emit({"type": "artifact_cancelled", "id": aid, "label": label})
        except Exception as exc:  # noqa: BLE001 — a failed draft is a card, never a crash
            log.warning("[meeting] artifact failed: %s", exc)
            await emit({"type": "artifact_error", "id": aid, "label": label})
        finally:
            by_id.pop(aid, None)

    paths: dict[str, str] = {}  # draft id -> vault path, for refine/undo
    asks: set[asyncio.Task] = set()

    async def run_ask(aid: str, title: str, question: str) -> None:
        try:
            answer, sources = await engine.ask(title, question)
            await emit({"type": "answer", "id": aid, "text": answer, "sources": sources})
        except Exception as exc:  # noqa: BLE001 — a failed answer is a note on the card, never a crash
            log.warning("[meeting] ask failed: %s", exc)
            await emit({"type": "ask_error", "id": aid})

    async def run_refine(aid: str, rel: str, instruction: str) -> None:
        await emit({"type": "refine_pending", "id": aid})
        try:
            await meeting_drafts.refine(engine, rel, instruction)
            await emit({"type": "refined", "id": aid, "path": rel, "undo": True})
        except asyncio.CancelledError:  # nothing was written: the draft stays as it was
            await emit({"type": "refine_error", "id": aid, "cancelled": True})
        except Exception as exc:  # noqa: BLE001
            log.warning("[meeting] refine failed: %s", exc)
            await emit({"type": "refine_error", "id": aid})
        finally:
            by_id.pop(aid, None)

    client_stt = start.get("stt") == "client"
    stt_fn = _stt_for(_start_language(start))
    # Only a language the client actually sent: the account fallback is a guess, and a wrong one would drop speech.
    spoken = start.get("language")
    spoken = spoken if isinstance(spoken, str) and _LANG_CODE.match(spoken) else None
    meeting = MeetingSession(rate, stt_fn, tf, emit_and_feed, client_stt=client_stt, language=spoken)
    meeting.start()
    engine.start()
    await ws.send_json({"type": "ready", "meeting_id": tf.meeting_id, "folder": tf.folder, "sample_rate": rate, "stt": "client" if client_stt else "server", "profile": mctx.name, "vocab": vocabulary(mctx, title), "features": ["memory", "ask", "refine"]})
    try:
        while True:
            msg = await ws.receive()
            if msg["type"] == "websocket.disconnect":
                break
            data = msg.get("bytes")
            if data is not None:
                if 2 < len(data) <= _MAX_FRAME_BYTES and data[0] in _CHANNEL_IDS:
                    await meeting.push(_CHANNEL_IDS[data[0]], data[1:])
                continue
            text = msg.get("text")
            if not text:
                continue
            try:
                ctl = json.loads(text)
            except ValueError:
                continue
            kind = ctl.get("type") if isinstance(ctl, dict) else None
            if kind == "stop":
                break
            if kind == "note" and ctl.get("kind") in _NOTE_KINDS:
                body = ctl.get("text") if isinstance(ctl.get("text"), str) else ""
                label = ctl.get("label") if isinstance(ctl.get("label"), str) else ""
                await meeting.note(ctl["kind"], body[:_MAX_NOTE_CHARS], label[:120])
            elif kind == "utterance" and client_stt:
                try:
                    at = float(ctl.get("at") or 0)
                except (TypeError, ValueError):
                    continue
                await meeting.say(str(ctl.get("channel") or ""), ctl.get("text") if isinstance(ctl.get("text"), str) else "", at)
            elif kind == "language":
                code = ctl.get("lang")
                pin = getattr(stt_fn, "pin", None)
                if isinstance(code, str) and _LANG_CODE.match(code):
                    if pin:
                        pin(code)
                    engine.set_language(code)
                    meeting.language = code
                elif code == "auto":
                    meeting.language = None
                    if pin:
                        pin(None)
            elif kind == "insights":
                await engine.set_enabled(bool(ctl.get("enabled")))
            elif kind == "dismiss":
                engine.reject(str(ctl.get("text") or ""))
            elif kind == "refresh":
                engine.refresh()
            elif kind == "memory":
                on = bool(ctl.get("enabled"))
                if on != bool(engine.memory):
                    engine.memory = PastMeetings(tf.folder) if on else None
                await emit({"type": "memory_state", "enabled": on})
            elif kind == "ask":
                aid = str(ctl.get("id") or "")[:40]
                title_, question = str(ctl.get("title") or "")[:80], str(ctl.get("prompt") or "").strip()[:500]
                if question and len(asks) < 3:
                    t = asyncio.create_task(run_ask(aid, title_, question))
                    asks.add(t)
                    t.add_done_callback(asks.discard)
                else:
                    await emit({"type": "ask_error", "id": aid})
            elif kind in ("refine", "undo"):
                aid = str(ctl.get("id") or "")[:40]
                rel, instruction = paths.get(aid), str(ctl.get("prompt") or "").strip()[:800]
                if rel and aid not in by_id and kind == "refine" and instruction and len(jobs) < 4:
                    t = asyncio.create_task(run_refine(aid, rel, instruction))
                    by_id[aid] = t
                    jobs.add(t)
                    t.add_done_callback(jobs.discard)
                elif rel and aid not in by_id and kind == "undo":
                    try:
                        meeting_drafts.undo(rel)
                        await emit({"type": "refined", "id": aid, "path": rel, "undo": False})
                    except Exception as exc:  # noqa: BLE001 — nothing to undo
                        log.warning("[meeting] undo failed: %s", exc)
                        await emit({"type": "refine_error", "id": aid})
                else:
                    await emit({"type": "refine_error", "id": aid})
            elif kind == "cancel":
                job = by_id.get(str(ctl.get("id") or ""))
                if job:
                    job.cancel()
            elif kind == "action" and len(jobs) < 4:
                aid = str(ctl.get("id") or "")[:40]
                prompt = CATALOG.get(aid) or (ctl.get("prompt") if isinstance(ctl.get("prompt"), str) else "")
                label = str(ctl.get("label") or aid)[:60]
                if prompt and aid not in by_id:
                    engine.done.append(label)
                    t = asyncio.create_task(run_action(aid, label, prompt[:800]))
                    by_id[aid] = t
                    jobs.add(t)
                    t.add_done_callback(jobs.discard)
    except WebSocketDisconnect:
        pass
    except Exception:  # noqa: BLE001
        log.exception("[meeting] ws session failed")
    finally:
        # Even when the socket dropped: what was captured is filed, never lost.
        await engine.stop()
        for t in asks:  # nobody is left to read an answer
            t.cancel()
        await meeting.close()
        if jobs:  # drafts the user asked for still finish
            await asyncio.wait(jobs, timeout=90)
    note_rel = None
    action_items: list[dict] = []
    if tf.lines >= meeting_report.MIN_LINES:
        # the final report: the template is the user's meta prompt (meetings/report-template.md)
        await emit({"type": "report_pending"})
        try:
            note_rel = await asyncio.wait_for(
                meeting_report.generate(
                    engine._complete,
                    meeting_id=tf.meeting_id,
                    folder=tf.folder,
                    title=title,
                    topic=engine.topic.topic,
                    transcript=tf.body(),
                    lines=tf.lines,
                    elapsed=meeting.elapsed(),
                    artifacts=drafts,
                    context=mctx,
                ),
                timeout=meeting_report.BUDGET_S + 30,
            )
        except Exception as exc:  # noqa: BLE001 — the transcript is already safe; a failed report is a message, not a loss
            log.warning("[meeting] report failed: %s", exc)
        if note_rel:
            await emit({"type": "report", "path": note_rel})
            try:  # proposals only: nothing reaches a board or calendar without the user's choice
                text = vault.read_file(note_rel)["content"]
                action_items = await asyncio.wait_for(
                    meeting_actions.extract(engine._complete, text, tf.meeting_id[:10]), timeout=40)
            except Exception:  # noqa: BLE001
                action_items = []
        else:
            await emit({"type": "report_error"})
    try:
        await ws.send_json({
            "type": "end", "meeting_id": tf.meeting_id, "folder": tf.folder, "lines": tf.lines, "action_items": action_items,
            "files": {"transcript": tf.rel, "report": note_rel, "template": meeting_report.TEMPLATE_PATH, "drafts": [{"label": lab, "path": pth} for lab, pth in drafts]},
        })
        await ws.close()
    except Exception:  # noqa: BLE001
        pass


def _gate() -> None:
    if not host_policy.feature_allowed("can_voice"):
        raise HTTPException(status_code=403, detail="meeting disabled")


@router.get("/meetings/targets")
def meeting_targets() -> dict:
    """Boards (with lanes) and calendars an action item can be sent to."""
    _gate()
    return meeting_actions.targets()


@router.get("/meetings/profiles")
def meeting_profiles(lang: str = "") -> dict:
    """The meeting profiles in the vault (``meetings/_profiles/*.md``): who the user can be in a meeting."""
    _gate()
    lang = lang or account_language() or ""
    ensure_presets(lang)
    meeting_report.ensure_template(lang)  # the screen links to it before any meeting was recorded
    return {"profiles": list_profiles()}


class SendActions(BaseModel):
    meeting_id: str
    items: list[dict]
    board: str | None = None
    lane: str | None = None
    calendar: str | None = None


@router.post("/meetings/actions")
def meeting_send_actions(body: SendActions) -> dict:
    """Creates cards/events for the items in the destinations the user chose (nothing otherwise)."""
    _gate()
    if not ((body.board and body.lane) or body.calendar):
        raise HTTPException(status_code=422, detail="choose a board or a calendar")
    return meeting_actions.send(
        body.items, body.meeting_id, board=body.board, lane=body.lane, calendar=body.calendar)


# ── filed meetings ────────────────────────────────────────────────────────
# Declared after /meetings/targets and /meetings/profiles: ``{meeting_id}`` would capture them.


@contextmanager
def _meeting_errors():
    _gate()
    try:
        yield
    except meeting_store.MeetingNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (meeting_store.MeetingError, PermissionError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/meetings")
def meeting_list(q: str = "", tag: str = "") -> dict:
    with _meeting_errors():
        return meeting_store.list_meetings(q[:200], tag[:40])


@router.post("/meetings/import")
async def meeting_import(file: UploadFile = File(...)) -> dict:
    with _meeting_errors():
        return meeting_store.import_bundle(await file.read(meeting_store.MAX_UPLOAD + 1))


@router.get("/meetings/{meeting_id}")
def meeting_read(meeting_id: str) -> dict:
    with _meeting_errors():
        return meeting_store.read_meeting(meeting_id)


class MeetingPatch(BaseModel):
    title: str | None = None
    tags: list[str] | None = None


@router.patch("/meetings/{meeting_id}")
def meeting_update(meeting_id: str, body: MeetingPatch) -> dict:
    with _meeting_errors():
        return meeting_store.update_meeting(meeting_id, title=body.title, tags=body.tags)


@router.delete("/meetings/{meeting_id}")
def meeting_delete(meeting_id: str) -> dict:
    with _meeting_errors():
        meeting_store.delete_meeting(meeting_id)
        return {"ok": True}


@router.get("/meetings/{meeting_id}/export")
def meeting_export(meeting_id: str) -> Response:
    with _meeting_errors():
        data = meeting_store.export_bundle(meeting_id)
    return Response(
        data, media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="meeting-{meeting_id}.zip"'},
    )


class ReportRequest(BaseModel):
    instructions: str = ""


@router.post("/meetings/{meeting_id}/report")
async def meeting_regenerate(meeting_id: str, body: ReportRequest, request: Request) -> dict:
    with _meeting_errors():
        complete = make_complete(getattr(request.app.state, "agent", None))
        try:
            await asyncio.wait_for(meeting_report.regenerate(complete, meeting_id, body.instructions), timeout=meeting_report.BUDGET_S + 30)
        except meeting_store.MeetingError:
            raise
        except Exception as exc:  # noqa: BLE001 — model down or slow: the old report stays
            log.warning("[meeting] report regeneration failed: %s", exc)
            raise HTTPException(status_code=502, detail="the model could not write the report") from exc
        return meeting_store.read_meeting(meeting_id)


@router.post("/meetings/{meeting_id}/report/undo")
def meeting_undo_report(meeting_id: str) -> dict:
    with _meeting_errors():
        return meeting_store.undo_note(meeting_id)


@router.post("/meetings/{meeting_id}/actions/extract")
async def meeting_extract_actions(meeting_id: str, request: Request) -> dict:
    """Proposals only, like at the end of a meeting: nothing is sent anywhere."""
    with _meeting_errors():
        m = meeting_store.read_meeting(meeting_id)
        complete = make_complete(getattr(request.app.state, "agent", None))
        items = await meeting_actions.extract(complete, m["note"] or m["transcript"], meeting_id[:10])
        return {"items": items}
