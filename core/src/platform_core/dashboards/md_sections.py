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
    if block.kind == "text":
        return _clamp(5 + len(block.text.split()) / 3.3, 8, 60)
    if block.kind == "table":
        return _clamp(8 + block.rows * 0.6, 10, 45)
    return 12.0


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


def build_slides(
    text: str,
    *,
    max_level: int = 6,
    include_intro: bool = True,
    interval: Any = "auto",
    speed: float = 1.0,
    fallback_title: str = "",
    skip_empty: bool = True,
) -> tuple[list[dict[str, Any]], bool]:
    """``(slides, truncated)``; caps: ``MAX_SLIDES`` slides and ``MAX_TOTAL_CHARS`` of markdown."""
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
    slides: list[dict[str, Any]] = []
    total = 0
    truncated = False
    for sec in kept:
        if not sec.level and not include_intro and has_headings:
            continue
        blocks = split_blocks(sec.body_text)
        if not blocks:
            if skip_empty:
                continue
            blocks = [Block("text", "")]
        for n, b in enumerate(blocks, 1):
            md, room = b.text, MAX_TOTAL_CHARS - total
            if len(slides) >= MAX_SLIDES or (len(md) > room and slides):
                truncated = True
                break
            if len(md) > room:
                md, truncated = md[:room], True
            slides.append({
                "id": _slide_id(sec, n), "title": sec.title or fallback_title, "level": sec.level,
                "part": n, "parts": len(blocks), "kind": b.kind, "markdown": md,
                "duration": _duration(b, interval, speed),
            })
            total += len(md)
        if truncated:
            break
    return slides, truncated
