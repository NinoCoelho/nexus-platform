# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""The AI rungs of the meeting report, sized for any model window (ported from Nexus Meeting Notes).

``direct`` (whole meeting in one call) -> ``rolling`` (the transcript read part by part, the model only returning
operations on a structured note) -> ``sections`` (facts per part, then one call per template section). ``climb`` returns
None when none of them works; the caller then writes the report without a model (``coverage.extractive``).
"""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass
from typing import Awaitable, Callable

from .coverage import coverage, lines
from .insights import parse_json

log = logging.getLogger(__name__)
Complete = Callable[[str, str, bool], Awaitable[str]]

MIN_COVERAGE = 0.35  # a rolling note carrying less than this share of the salient terms is not accepted
_MAX_DIRECT = 60000
_CHARS_PER_TOKEN = 3.3  # no tokenizer: conservative for Portuguese/English prose
_SMALL_WINDOW = 16384  # below this, every call takes the short-reply (``fast``) path
_MIN_WINDOW = 2048
_FULL_OUT, _FAST_OUT = 6000, 1500  # what ``make_complete`` asks for
_OVERFLOW_MARKS = (
    "context limit", "context length", "context size", "context window", "context overflow", "context_length_exceeded",
    "prompt is too long", "too many tokens", "maximum context", "exceeds the available context",
)

_EXTRACT = (
    "Extract the facts of this part of a meeting transcript for a later report. Keep every decision, action item "
    "(who/what/when), problem, risk, open question, number, name and technical term; drop small talk. Short plain "
    "bullets, only what is in the text, same language as the text."
)
_SECTION = (
    "You write ONE section of a meeting report from the FACTS below (extracted from the meeting). Follow the section's "
    "template: it is the user's instruction for that section's content and tone. Use ONLY the FACTS; never invent names, "
    "dates or numbers. Action items are only commitments stated by participants; next steps never repeat them. Output "
    "only that section in markdown, starting with its heading."
)
_OPS = (
    "You keep structured notes of a meeting, reading its transcript one fragment at a time. You get the CURRENT NOTE "
    "STATE (items with ids, grouped by section), optional CONTEXT (end of the previous fragment, already processed) and "
    "the NEW FRAGMENT. Return ONLY the operations that bring the note up to date, as one JSON object:\n"
    '{"ops": [{"op": "add", "section": "<section name>", "text": "...", "who": "...", "due": "..."}, '
    '{"op": "update", "id": "n3", "text": "corrected wording"}, {"op": "merge", "id": "n3", "text": "combined wording", '
    '"ids": ["n7"]}]}\n'
    "Rules: use only what is said in the NEW FRAGMENT; never invent names, dates, numbers or commitments; \"who\" and "
    '"due" only when stated. Do not repeat what the state already holds (use update or merge). Action items only for a '
    "commitment made or assigned by participants, never advice read out by a presenter or video. Items are short, "
    "self-contained, in the language of the transcript. Section names must be exactly one of the sections below. If "
    'nothing is new, reply {"ops": []}.'
)


class ContextOverflow(RuntimeError):
    def __init__(self, message: str, limit: int = 0) -> None:
        super().__init__(message)
        self.limit = limit


def overflow(message: str) -> "ContextOverflow | None":
    """Recognises the context overflow wording of MLX, OpenAI, Anthropic, llama.cpp and LM Studio."""
    low = message.lower()
    if not any(mark in low for mark in _OVERFLOW_MARKS):
        return None
    m = re.search(r"(?:limit of|length is|length of(?: only)?|context size \(|window of|window is|> )\s*(\d[\d,]*)", low)
    limit = int(m[1].replace(",", "")) if m else 0
    return ContextOverflow(message, limit if limit >= 512 else 0)


def model_window() -> int:
    """The smallest window among the models that write the report (the default one and the fast one)."""
    try:
        from ..agent.loop._builder import _model_context_window
        from ..config_file import load_effective

        cfg = load_effective()
        default = cfg.agent.default_model or ""
        ids = {default, cfg.tts.ack_model or default}
        return min(_model_context_window(lambda: cfg, i) for i in ids)
    except Exception:  # noqa: BLE001 — unknown setup: assume the core fallback, an overflow corrects it
        log.info("[meeting] model window unknown", exc_info=True)
        return 32000


class Run:
    """One report: the model call, the window it must fit and the time it may take."""

    def __init__(self, complete: Complete, window: int, seconds: float) -> None:
        self.complete = complete
        self.window = max(window, _MIN_WINDOW)
        self._deadline = asyncio.get_running_loop().time() + seconds

    async def ask(self, system: str, user: str, fast: bool = False) -> str:
        left = self._deadline - asyncio.get_running_loop().time()
        if left <= 0:
            raise TimeoutError("the report ran out of time")
        try:
            call = self.complete(system, user, fast or self.window < _SMALL_WINDOW)
            return (await asyncio.wait_for(call, left)).strip()
        except Exception as exc:
            too_big = overflow(str(exc))
            if too_big:
                raise too_big from exc
            raise

    def room(self, system: str, fast: bool = False) -> int:
        """Characters of user prompt that fit next to ``system`` and the reply (10% margin)."""
        out = _FAST_OUT if fast or self.window < _SMALL_WINDOW else _FULL_OUT
        usable = (self.window - min(out, self.window // 2)) * 0.9
        return max(int(usable * _CHARS_PER_TOKEN) - len(system) - 300, 1500)

    def shrink(self, limit: int) -> bool:
        smaller = max(limit if 0 < limit < self.window else self.window // 2, _MIN_WINDOW)
        if smaller >= self.window:
            return False
        self.window = smaller
        return True


@dataclass
class Prep:
    header: str  # meeting name, topic, duration, drafts
    template: str
    system: str  # the direct call's system prompt
    extra: str = ""  # profile brief and the user's instructions, for the other prompts


def split(text: str, size: int) -> list[str]:
    """Parts of at most ``size`` characters, cut between lines (a longer line is cut anywhere)."""
    parts, cur = [], ""
    for line in text.splitlines(keepends=True):
        if cur and len(cur) + len(line) > size:
            parts.append(cur)
            cur = ""
        cur += line
        while len(cur) > size:
            parts.append(cur[:size])
            cur = cur[size:]
    return [p for p in (*parts, cur) if p.strip()]


def invalid(report: str, template: str, transcript: str) -> str:
    """Why this is not a usable report ("" when it is). Thresholds are lenient for short meetings."""
    text = report.strip()
    if not text:
        return "empty report"
    if len(text) < min(len(transcript) // 50, 400):
        return "report too short"
    if "Follow the TEMPLATE below exactly" in text or "Output only the report in markdown" in text:
        return "the model echoed its instructions"
    rows = [r.strip() for r in text.splitlines() if r.strip()]
    wanted = sum(r.startswith("## ") for r in template.splitlines())
    if len(transcript) > 4000 and wanted >= 2 and sum(r.startswith("#") for r in rows) * 2 < wanted:
        return "the report ignores the template"
    run = 1
    for a, b in zip(rows, rows[1:], strict=False):
        run = run + 1 if a == b and len(a) >= 6 else 1
        if run >= 8:
            return "the model got stuck in a loop"
    said = [r for r in rows if len(r) >= 12]  # "—" and table rules repeat legitimately
    if len(said) >= 12 and len(set(said)) < len(said) * 0.4:
        return "the model got stuck in a loop"
    return ""


def _sections(template: str) -> list[str]:
    parts = [p.strip() for p in re.split(r"(?m)^(?=## )", template)]
    return [p for p in parts if p.startswith("## ")] or [template.strip()]


def _heading(section: str) -> str:
    first = section.split("\n", 1)[0]
    return first if first.startswith("## ") else ""


async def _write_sections(
    run: Run, p: Prep, facts: str, fallback: "Callable[[int], str] | None" = None, skip: "set[int] | None" = None
) -> str:
    """One call per template section. A failed one becomes ``fallback(i)``; over half failing (without it) raises."""
    out, failed = [], 0
    sections = _sections(p.template)
    for i, section in enumerate(sections):
        if fallback and i in (skip or set()):
            out.append(fallback(i))
            continue
        try:
            user = f"{p.header}\n\nSECTION TEMPLATE:\n{section}\n\nFACTS:\n{facts}"
            text = await run.ask(_SECTION + p.extra, user)
        except ContextOverflow:
            raise
        except Exception:  # noqa: BLE001
            log.warning("[meeting] report section failed", exc_info=True)
            text = ""
        if text:
            head = _heading(section)
            out.append(f"{head}\n{text}" if head and not text.startswith("#") else text)
            continue
        failed += 1
        out.append(fallback(i) if fallback else f"{_heading(section)}\n_(esta seção não pôde ser gerada)_".strip())
    if not fallback and failed * 2 > len(sections):
        raise RuntimeError(f"{failed} of {len(sections)} sections could not be written")
    return "\n\n".join(out)


# ---- rolling: the note is a structured state that the model only patches --------------------------------------------


def _wordset(text: str) -> set[str]:
    return {w for w in re.findall(r"\w+", text.lower()) if len(w) >= 3}


def _similar(a: str, b: str, threshold: float) -> bool:
    x, y = _wordset(a), _wordset(b)
    if not x or not y or re.findall(r"\d+", a) != re.findall(r"\d+", b):  # "3 servers" is not "30 servers"
        return False
    return len(x & y) / len(x | y) >= threshold


class State:
    def __init__(self, names: list[str]) -> None:
        self.names = names
        self.items: list[dict] = []
        self._next = 1

    def _section(self, name: object) -> "str | None":
        wanted = str(name or "").strip().lstrip("#").strip().lower()
        if not wanted:
            return None
        exact = [n for n in self.names if n.lower() == wanted]
        near = [n for n in self.names if wanted in n.lower() or n.lower() in wanted]
        return (exact or near or [None])[0]

    def apply(self, ops: list, at: str, part: int) -> None:
        """Applies what makes sense; unknown sections and empty texts are skipped."""
        for op in ops:
            if not isinstance(op, dict):
                continue
            text = str(op.get("text") or "").strip()
            if not text:
                continue
            who, due = (str(op.get(k) or "").strip().strip("-—") for k in ("who", "due"))
            target = next((i for i in self.items if i["id"] == str(op.get("id"))), None)
            kind = str(op.get("op") or "add").lower()
            if target and kind in ("update", "merge"):
                if kind == "merge" and isinstance(op.get("ids"), list):
                    gone = {str(x) for x in op["ids"]} - {target["id"]}
                    self.items = [i for i in self.items if i["id"] not in gone]
                target.update(text=text, who=who or target["who"], due=due or target["due"])
                target["parts"].add(part)
                continue
            section = self._section(op.get("section"))
            if not section:
                continue
            same = next((i for i in self.items if i["section"] == section and _similar(i["text"], text, 0.8)), None)
            if same:
                same.update(who=same["who"] or who, due=same["due"] or due)
                same["parts"].add(part)
                continue
            self.items.append(
                {"id": f"n{self._next}", "section": section, "text": text, "who": who, "due": due, "at": at, "parts": {part}}
            )
            self._next += 1

    @staticmethod
    def line(item: dict) -> str:
        meta = "; ".join(f"{k}: {item[k]}" for k in ("who", "due") if item[k])
        return item["text"] + (f" ({meta})" if meta else "")

    def of(self, section: str) -> list[dict]:
        return [i for i in self.items if i["section"] == section]

    def render(self, ids: bool) -> str:
        out = []
        for name in self.names:
            rows = [f"- {i['id']}: {self.line(i)}" if ids else f"- {self.line(i)} [{i['at']}]" for i in self.of(name)]
            out.append("\n".join([f"[{name}]", *(rows or ["(empty)"])]))
        return "\n".join(out)

    def compact(self, cap: int) -> None:
        """Keeps the state under ``cap`` characters without a model: merge similar, clip, then drop the oldest."""
        for threshold in (0.6, 0.45):
            if len(self.render(True)) <= cap:
                return
            kept: list[dict] = []
            for item in self.items:
                twin = next(
                    (k for k in kept if k["section"] == item["section"] and _similar(k["text"], item["text"], threshold)), None
                )
                if twin:
                    twin["parts"] |= item["parts"]
                else:
                    kept.append(item)
            self.items = kept
        for item in self.items:
            item["text"] = item["text"][:160]
        while self.items and len(self.render(True)) > cap:
            biggest = max(self.names, key=lambda n: sum(len(i["text"]) for i in self.of(n)))
            self.items.remove(self.of(biggest)[0])


def _ops(raw: str) -> "list | None":
    data = parse_json(raw)
    ops = data.get("ops") if "ops" in data else ([data] if "op" in data else None)
    return ops if isinstance(ops, list) else None


def _clock(chunk: str) -> str:
    found = lines(chunk)
    return f"{found[0][0] // 60:02d}:{found[0][0] % 60:02d}" if found else "00:00"


async def _rolling(run: Run, p: Prep, transcript: str) -> tuple[str, float]:
    sections = _sections(p.template)
    names = [_heading(s).lstrip("#").strip() or "Notes" for s in sections]
    system = f"{_OPS}\n\nSECTIONS:\n" + "\n".join(f"- {n}" for n in names)
    system += f"\n\nTemplate guidance (what each section is for):\n{p.template}{p.extra}"
    room = run.room(system, fast=True)
    size, cap = min(12000, max(2000, room * 3 // 10)), max(1500, room * 4 // 10)
    chunks = split(transcript, size)
    state = State(names)
    previous, failed, in_a_row = "", 0, 0

    async def read(i: int, context: str, missed: bool = False) -> bool:
        user = f"{p.header}\n\nCURRENT NOTE STATE:\n{state.render(True)}\n"
        if context:
            user += f"CONTEXT (already processed, do not add it again):\n{context}\n"
        user += f"NEW FRAGMENT (part {i + 1}/{len(chunks)}):\n{chunks[i]}\n"
        if missed:
            user += "\nThe note has NO item from this fragment yet, although people spoke: add what matters.\n"
        user += "\nReply with the JSON object only."
        ops = _ops(await run.ask(system, user, True))
        if ops is None:
            ops = _ops(await run.ask(system, user + "\nYour previous reply was not valid JSON.", True))
        if ops is None:
            return False
        state.apply(ops, _clock(chunks[i]), i)
        state.compact(cap)
        return True

    for i, chunk in enumerate(chunks):
        try:
            ok = await read(i, previous)
        except ContextOverflow:
            raise
        except Exception:  # noqa: BLE001
            log.warning("[meeting] report part %d failed", i + 1, exc_info=True)
            ok = False
        previous = "".join(chunk.splitlines(keepends=True)[-3:])[-size * 15 // 100 :]
        failed += not ok
        in_a_row = 0 if ok else in_a_row + 1
        if in_a_row >= 3:
            raise RuntimeError("the model failed on 3 parts in a row")
    if failed * 2 > len(chunks) or not state.items:
        raise RuntimeError(f"{failed} of {len(chunks)} parts could not be read")
    # a part with real speech and nothing in the note gets one more look
    seen = {part for item in state.items for part in item["parts"]}
    for i, chunk in enumerate(chunks):
        if i not in seen and len(lines(chunk)) >= 20:
            try:
                await read(i, "", missed=True)
            except Exception:  # noqa: BLE001 — a bonus pass: what was read stays
                log.info("[meeting] missed-part pass failed", exc_info=True)

    def plain(i: int) -> str:
        rows = [f"- {State.line(item)} [{item['at']}]" for item in state.of(names[i])]
        return "\n".join(filter(None, [_heading(sections[i]), *(rows or ["—"])]))

    commitments = ("action", "ação", "ações", "tarefa", "next step", "próximos passos")
    empty = {i for i, n in enumerate(names) if not state.of(n) and any(k in n.lower() for k in commitments)}
    facts = f"NOTE STATE of the whole meeting, by section, with the time each item was said:\n{state.render(False)}"
    report = await _write_sections(run, p, facts, plain, empty)
    return report, coverage(chunks, report)


# ---- direct and sections ----------------------------------------------------------------------------------------------


async def condense(run: Run, text: str, target: int, instructions: str = "") -> str:
    """Summarizes part by part until ``text`` fits ``target`` characters (its tail if the model does not shrink it)."""
    system = _EXTRACT + instructions
    size = min(30000, max(2000, run.room(system, fast=True)))
    for _ in range(4):
        if len(text) <= target:
            return text
        shorter = "\n".join([await run.ask(system, part, True) for part in split(text, size)])
        if not shorter.strip() or len(shorter) >= len(text):
            break
        text = shorter
    return text[-target:]


async def _direct(run: Run, p: Prep, transcript: str) -> str:
    return await run.ask(p.system, f"{p.header}\n\nTRANSCRIPT AND NOTES:\n{transcript}")


async def _by_sections(run: Run, p: Prep, transcript: str) -> str:
    system = _EXTRACT + p.extra
    size = min(12000, max(2000, run.room(system, fast=True)))
    facts = []
    for i, part in enumerate(split(transcript, size)):
        text = await run.ask(system, part, True)
        if not text:
            raise RuntimeError("the model returned no facts for a part of the meeting")
        facts.append(f"### Part {i + 1}\n{text}")
    longest = max(len(s) for s in _sections(p.template))
    target = max(1500, run.room(_SECTION + p.extra) - longest)
    return await _write_sections(run, p, await condense(run, "\n\n".join(facts), target, p.extra))


async def climb(run: Run, p: Prep, transcript: str) -> "str | None":
    """The best report the model can write, or None."""
    direct_room = run.room(p.system)
    if run.window < 64000:
        direct_room //= 2  # small models lose the middle of a long prompt: read it in parts
    rungs = ["direct" if len(transcript) <= min(_MAX_DIRECT, direct_room) else "rolling", "sections"]
    spare = None  # a well-formed rolling note that only fell short on coverage beats no AI at all
    for name in rungs:
        while True:
            try:
                score = 1.0
                if name == "direct":
                    report = await _direct(run, p, transcript)
                elif name == "rolling":
                    report, score = await _rolling(run, p, transcript)
                else:
                    report = await _by_sections(run, p, transcript)
                why = invalid(report, p.template, transcript)
                if not why and score >= MIN_COVERAGE:
                    return report
                if not why:
                    spare, why = report, f"covers only {score:.0%} of the transcript"
                log.warning("[meeting] report rung %s rejected: %s", name, why)
            except ContextOverflow as exc:
                log.warning("[meeting] report rung %s overflowed a %d token window", name, run.window)
                if run.shrink(exc.limit):
                    name = "rolling" if name == "direct" else name
                    continue
            except Exception:  # noqa: BLE001 — the next rung
                log.warning("[meeting] report rung %s failed", name, exc_info=True)
            break
    return spare
