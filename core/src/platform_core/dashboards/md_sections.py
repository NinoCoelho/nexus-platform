# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Markdown sections and slides for dashboard widgets (``note`` trecho, ``slides``).

One parser, fixed rules:

* A heading is ATX (``#``..``######`` + space/tab, up to 3 spaces of indent) outside fenced
  code. ``#tag`` (no space) is text; setext (``===``/``---``) is ignored; YAML frontmatter
  and CRLF are normalised away first.
* A section's body runs to the NEXT heading of ANY level: a parent never includes its
  children (``# 1 abc`` followed by ``## 1.1 def`` are two separate sections).
* Every GFM table, ```` ```chart ```` and ```` ```mermaid ```` fence is its own slide.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Any

MAX_SLIDES = 60
MAX_TOTAL_CHARS = 60_000

_HEADING = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*?))?[ \t]*$")
_HEADING_CLOSE = re.compile(r"(?:^|[ \t]+)#+$")
_FENCE_OPEN = re.compile(r"^ {0,3}(`{3,}|~{3,})[ \t]*([^\s`]*)")
_TABLE_DELIM = re.compile(r"^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$")


def _normalize(text: str) -> list[str]:
    text = text.replace("\r\n", "\n").replace("\r", "\n").lstrip("\ufeff")
    lines = text.split("\n")
    if lines and lines[0].strip() == "---":
        for i in range(1, len(lines)):
            if lines[i].strip() in ("---", "..."):
                return lines[i + 1:]
    return lines


def _fence_close(line: str, marker: str) -> bool:
    s = line.strip()
    return len(s) >= len(marker) and s == marker[0] * len(s)


@dataclass
class Section:
    level: int  # 0 = intro (text before the first heading)
    title: str
    path: tuple[str, ...]  # ancestor titles + own title
    ordinal: int  # 1-based occurrence among sections with the same path
    heading: str  # raw heading line ("" for the intro)
    body: list[str] = field(default_factory=list)  # lines up to the next heading (any level)
    index: int = 0  # position among all sections of the document

    @property
    def path_str(self) -> str:
        return " > ".join(self.path)

    @property
    def ref(self) -> str:
        return self.path_str if self.ordinal == 1 else f"{self.path_str}#{self.ordinal}"

    @property
    def body_text(self) -> str:
        return "\n".join(self.body).strip("\n")


def parse_sections(text: str) -> list[Section]:
    """Ordered sections; ``[0]`` is the intro (level 0) when there is text before the first heading."""
    sections: list[Section] = []
    stack: list[tuple[int, str]] = []
    seen: dict[tuple[str, ...], int] = {}
    cur = Section(0, "", (), 1, "")
    fence: str | None = None
    for line in _normalize(text):
        if fence is not None:
            if _fence_close(line, fence):
                fence = None
            cur.body.append(line)
            continue
        if (m := _FENCE_OPEN.match(line)) is not None:
            fence = m.group(1)
            cur.body.append(line)
            continue
        if (h := _HEADING.match(line)) is None:
            cur.body.append(line)
            continue
        level = len(h.group(1))
        title = _HEADING_CLOSE.sub("", (h.group(2) or "").strip()).strip() or "(sem título)"
        if cur.level or any(ln.strip() for ln in cur.body):
            sections.append(cur)
        while stack and stack[-1][0] >= level:
            stack.pop()
        path = (*(t for _, t in stack), title)
        stack.append((level, title))
        seen[path] = seen.get(path, 0) + 1
        cur = Section(level, title, path, seen[path], line.strip())
    if cur.level or any(ln.strip() for ln in cur.body):
        sections.append(cur)
    for i, s in enumerate(sections):
        s.index = i
    return sections


def outline(text: str) -> list[dict[str, Any]]:
    return [
        {"level": s.level, "title": s.title, "ref": s.ref, "ordinal": s.ordinal, "words": len(s.body_text.split())}
        for s in parse_sections(text) if s.level
    ]


def find_section(text: str, ref: str, include_children: bool = True) -> tuple[str, str] | None:
    """``(canonical ref, markdown)`` of a section (heading line included), or None.

    ``ref`` = full path (``"A > B"``), or a bare title; ``#n`` picks the n-th duplicate.
    Path matches win over bare-title matches. ``include_children`` adds every descendant
    (up to the next heading of level <= the section's).
    """
    ref = (ref or "").strip()
    secs = [s for s in parse_sections(text) if s.level]

    def pick(key: str, n: int) -> Section | None:
        hits = [s for s in secs if s.path_str == key] or [s for s in secs if s.title == key]
        return hits[n - 1] if 0 < n <= len(hits) else None

    sec = pick(ref, 1)
    if sec is None and (m := re.match(r"^(.*)#(\d+)$", ref)) and m.group(1).strip():
        sec = pick(m.group(1).strip(), int(m.group(2)))
    if sec is None:
        return None
    parts = [sec.heading, *sec.body]
    if include_children:
        for nxt in secs:
            if nxt.index <= sec.index:
                continue
            if nxt.level <= sec.level:
                break
            parts += [nxt.heading, *nxt.body]
    return sec.ref, "\n".join(parts).strip("\n")


@dataclass
class Block:
    kind: str  # text | table | chart | diagram
    text: str
    rows: int = 0  # table data rows
    blocks: list[dict[str, Any]] | None = None  # merged slide: [{title, kind, markdown, paragraphs}]
    base: float = 0.0  # merged slide: sum of its blocks' durations


def _cells(line: str) -> int:
    return len(line.strip().strip("|").split("|"))


def split_blocks(body: str) -> list[Block]:
    """Text runs plus one block per table / chart fence / mermaid fence."""
    lines = body.split("\n")
    out: list[Block] = []
    text: list[str] = []

    def flush() -> None:
        if any(ln.strip() for ln in text):
            out.append(Block("text", "\n".join(text).strip("\n")))
        text.clear()

    i = 0
    while i < len(lines):
        line = lines[i]
        if (m := _FENCE_OPEN.match(line)) is not None:
            marker, lang = m.group(1), m.group(2).lower()
            j = i + 1
            while j < len(lines) and not _fence_close(lines[j], marker):
                j += 1
            end = min(j + 1, len(lines))  # unclosed fence runs to the end
            chunk = lines[i:end]
            if lang in ("chart", "mermaid"):
                flush()
                out.append(Block("chart" if lang == "chart" else "diagram", "\n".join(chunk)))
            else:
                text.extend(chunk)
            i = end
            continue
        if (
            "|" in line and i + 1 < len(lines) and "|" in lines[i + 1]
            and _TABLE_DELIM.match(lines[i + 1]) and _cells(line) == _cells(lines[i + 1])
        ):
            j = i + 2
            while j < len(lines) and lines[j].strip() and not _FENCE_OPEN.match(lines[j]):
                j += 1
            flush()
            out.append(Block("table", "\n".join(lines[i:j]), rows=j - i - 2))
            i = j
            continue
        text.append(line)
        i += 1
    flush()
    return out


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def base_duration(block: Block) -> float:
    if block.base:
        return _clamp(block.base, 8, 60)
    if block.kind == "text":
        return _clamp(3 + len(block.text.split()) / 5, 5, 40)
    if block.kind == "table":
        return _clamp(6 + block.rows * 0.4, 6, 30)
    return 8.0


def _duration(block: Block, interval: Any, speed: float) -> int:
    if interval == "manual":
        return 0
    if isinstance(interval, int) and not isinstance(interval, bool):
        return interval
    return max(1, round(base_duration(block) / speed))


def _slide_id(sec: Section, part: int) -> str:
    if not sec.level:
        return f"intro-{part}"
    return "s" + hashlib.sha1(f"{sec.path_str}|{sec.ordinal}|{part}".encode()).hexdigest()[:10]


_FROM_TABLE = re.compile(r"""^\s*["']?(?:from|source)["']?\s*:\s*["']?table["']?\s*,?\s*$""", re.I | re.M)
_LIST_ITEM = re.compile(r"^ {0,3}(?:[-*+]|\d{1,9}[.)])\s")
GROUPINGS = ("auto", "per_heading")
DEFAULT_TARGET_WORDS = 120
MERGE_MIN_RUN = 3  # consecutive slides (auto) that become slides of blocks
MERGE_MAX_BLOCKS = 2  # blocks per merged slide; longer runs are split evenly


def _words(s: str) -> int:
    return len(s.split())


def _chunks(md: str) -> list[str]:
    """Atomic pieces for splitting: paragraphs, whole lists (also loose ones), whole fences."""
    out: list[list[str]] = []
    cur: list[str] = []
    fence: str | None = None
    for ln in md.split("\n"):
        if fence is not None:
            cur.append(ln)
            if _fence_close(ln, fence):
                fence = None
            continue
        if (m := _FENCE_OPEN.match(ln)) is not None:
            fence = m.group(1)
        elif not ln.strip():
            if cur:
                out.append(cur)
                cur = []
            continue
        cur.append(ln)
    if cur:
        out.append(cur)
    merged: list[str] = []
    for c in out:
        txt = "\n".join(c)
        if merged and _LIST_ITEM.match(merged[-1]) and (_LIST_ITEM.match(c[0]) or c[0][:1] in (" ", "\t")):
            merged[-1] += "\n\n" + txt
        else:
            merged.append(txt)
    return merged


def _split_text(md: str, target: int) -> list[str]:
    """Pack atomic chunks into balanced parts of about ``target`` words (a huge chunk stays whole)."""
    chunks = _chunks(md)
    total = sum(_words(c) for c in chunks)
    n = max(1, -(-total // target))
    limit = -(-total // n)
    parts: list[str] = []
    cur: list[str] = []
    cw = 0
    for c in chunks:
        w = _words(c)
        if cur and cw + w > limit:
            parts.append("\n\n".join(cur))
            cur, cw = [], 0
        cur.append(c)
        cw += w
    if cur:
        parts.append("\n\n".join(cur))
    return parts


@dataclass
class _Piece:
    sec: Section
    block: Block


def _merge_runs(raws: list[tuple[Section, Block]], fallback_title: str) -> list[tuple[Section, Block]]:
    """3+ consecutive slides of ANY kind (text, table, chart, diagram) become slides of up to
    ``MERGE_MAX_BLOCKS`` blocks (a run of 4 gives 2+2). Each block keeps its section title and
    kind; its weight is the paragraph count, so the web sizes it by how much it says. Text
    parts of ONE big section stay apart (they only exist because it was too long)."""
    out: list[tuple[Section, Block]] = []
    i = 0
    while i < len(raws):
        j = i + 1
        while j < len(raws) and raws[j][1].text and not (
            raws[j][0] is raws[j - 1][0] and raws[j][1].kind == raws[j - 1][1].kind == "text"
        ):
            j += 1
        n = j - i
        if n < MERGE_MIN_RUN or not raws[i][1].text:
            out.append(raws[i])
            i += 1
            continue
        k = -(-n // MERGE_MAX_BLOCKS)
        sizes = [n // k + (1 if x < n % k else 0) for x in range(k)]
        pos = i
        for size in sizes:
            chunk = raws[pos:pos + size]
            pos += size
            if len(chunk) == 1:  # leftover of an odd run: a plain slide, no blocks
                out.append(chunk[0])
                continue
            blocks = [
                {
                    "title": sec.title or fallback_title, "kind": b.kind, "markdown": b.text,
                    "paragraphs": max(1, len(_chunks(b.text))),
                }
                for sec, b in chunk
            ]
            md = "\n\n".join(
                b.text if x == 0 else f"### {sec.title or fallback_title}\n\n{b.text}"
                for x, (sec, b) in enumerate(chunk)
            )
            out.append((chunk[0][0], Block("text", md, blocks=blocks, base=sum(base_duration(b) for _, b in chunk))))
        i = j
    return out


def build_slides(
    text: str,
    *,
    max_level: int = 6,
    include_intro: bool = True,
    interval: Any = "auto",
    speed: float = 1.0,
    fallback_title: str = "",
    skip_empty: bool = True,
    grouping: str = "auto",
    target_words: int = DEFAULT_TARGET_WORDS,
) -> tuple[list[dict[str, Any]], bool]:
    """``(slides, truncated)``; caps: ``MAX_SLIDES`` slides and ``MAX_TOTAL_CHARS`` of markdown.

    ``grouping="per_heading"``: one slide per heading body (strict). ``"auto"``: consecutive
    TEXT slides are packed together while the sum stays <= ``target_words`` (never across a
    table/chart/diagram, a level-1 heading or a heading shallower than the group's first one);
    the group takes the first title and the others become ``### Title`` in the body; a text
    section above ``max(2*target_words, 200)`` words is split at paragraph/list/fence limits.
    A ``from: table`` chart slide carries a copy of the table right above it.
    """
    raw = parse_sections(text)
    has_headings = any(s.level for s in raw)
    kept: list[Section] = []
    for s in raw:
        if s.level > max_level and kept:  # too deep: stays as text of the previous slide section
            kept[-1].body += [s.heading, *s.body]
        elif s.level > max_level:  # no previous section: becomes intro text
            kept.append(Section(0, "", (), 1, "", [s.heading, *s.body]))
        else:
            kept.append(s)
    auto = grouping == "auto"
    max_words = max(2 * target_words, 200)
    pieces: list[_Piece] = []
    for sec in kept:
        if not sec.level and not include_intro and has_headings:
            continue
        blocks = split_blocks(sec.body_text)
        if not blocks:
            if skip_empty and not auto:
                continue
            blocks = [Block("text", "")]
        for k, b in enumerate(blocks):
            prev = blocks[k - 1] if k else None
            if b.kind == "chart" and prev is not None and prev.kind == "table" and _FROM_TABLE.search(b.text):
                b = Block("chart", prev.text + "\n\n" + b.text)  # the table feeding `from: table`
            pieces.append(_Piece(sec, b))
    raws: list[tuple[Section, Block]] = []
    group: list[_Piece] = []

    def flush() -> None:
        if not group:
            return
        first = group[0].sec
        md = "\n\n".join(
            p.block.text if i == 0 else f"### {p.sec.title}" + (f"\n\n{p.block.text}" if p.block.text else "")
            for i, p in enumerate(group) if i or p.block.text
        )
        group.clear()
        if md or not skip_empty:
            raws.append((first, Block("text", md)))

    for pc in pieces:
        b = pc.block
        if not auto or b.kind != "text":
            flush()
            raws.append((pc.sec, b))
            continue
        if _words(b.text) > max_words:
            flush()
            raws += [(pc.sec, Block("text", t)) for t in _split_text(b.text, target_words)]
            continue
        if group:
            first = group[0].sec
            size = sum(_words(p.block.text) + _words(p.sec.title) for p in group)
            if (
                pc.sec.level >= 2 and pc.sec.level >= first.level
                and size + _words(b.text) + _words(pc.sec.title) <= target_words
            ):
                group.append(pc)
                continue
            flush()
        group.append(pc)
    flush()
    if auto:
        raws = _merge_runs(raws, fallback_title)

    owned: dict[int, int] = {}
    for sec, _ in raws:
        owned[id(sec)] = owned.get(id(sec), 0) + 1
    seen: dict[int, int] = {}
    slides: list[dict[str, Any]] = []
    total = 0
    truncated = False
    for sec, b in raws:
        n = seen[id(sec)] = seen.get(id(sec), 0) + 1
        md, room = b.text, MAX_TOTAL_CHARS - total
        if len(slides) >= MAX_SLIDES or (len(md) > room and slides):
            truncated = True
            break
        if len(md) > room:
            md, truncated = md[:room], True
        slides.append({
            "id": _slide_id(sec, n), "title": sec.title or fallback_title, "level": sec.level,
            "part": n, "parts": owned[id(sec)], "kind": b.kind, "markdown": md,
            "duration": _duration(b, interval, speed),
            **({"blocks": b.blocks} if b.blocks else {}),
        })
        total += len(md)
    return slides, truncated
