# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Parse and serialize plan markdown files.

Same ``<!-- nx:key=value -->`` marker convention as ``vault_kanban``, but the
markers trail the heading / checkbox line. Parsing is tolerant of hand edits:
unmarked steps get an id, a missing gate defaults to ``user``, and prose between
items is preserved.
"""

from __future__ import annotations

import re
from typing import Any

import yaml

from ..vault_kanban.parser import _slug  # noqa: F401  (re-exported)
from .models import (
    DEFAULT_GATE,
    EXIT_PREFIX,
    GATES,
    MARK_STEP,
    PLAN_STATUSES,
    STEP_MARK,
    Phase,
    Plan,
    Step,
)

_NX = re.compile(r"\s*<!--\s*nx:(.*?)-->\s*$", re.S)
_KV = re.compile(r"([a-z][a-z0-9_-]*)=(\S+)", re.I)
_H2 = re.compile(r"^##\s+(.*?)\s*$")
_PHASE_H = re.compile(r"^Phase\s+(\d+)\s*[:.\-]?\s*(.*)$", re.I)
_STEP = re.compile(r"^- \[([ xX!\-])\]\s?(.*)$")
_KNOWN_FM = ("id", "title", "status", "session_id", "current_phase", "created",
              "approved_phase", "approved_by")


def _split_marker(line: str) -> tuple[str, dict[str, str]]:
    m = _NX.search(line)
    if not m:
        return line.rstrip(), {}
    return line[: m.start()].rstrip(), {k.lower(): v for k, v in _KV.findall(m.group(1))}


def _split_frontmatter(content: str) -> tuple[dict[str, Any], str]:
    if content.startswith("---"):
        m = re.match(r"^---\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|$)", content, re.S)
        if m:
            try:
                fm = yaml.safe_load(m.group(1)) or {}
            except yaml.YAMLError:
                fm = {}
            if isinstance(fm, dict):
                return fm, content[m.end():]
    return {}, content


def _sections(body: str) -> tuple[list[str], list[tuple[str, list[str]]]]:
    """Split into (preamble lines, [(heading, lines)]) on level-2 headings,
    ignoring ``##`` inside fenced code blocks."""
    pre: list[str] = []
    secs: list[tuple[str, list[str]]] = []
    fence = False
    for line in body.splitlines():
        if line.lstrip().startswith("```"):
            fence = not fence
        m = None if fence else _H2.match(line)
        if m:
            secs.append((line, []))
        elif secs:
            secs[-1][1].append(line)
        else:
            pre.append(line)
    return pre, secs


def _trim(lines: list[str]) -> list[str]:
    lines = list(lines)
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return lines


def _parse_phase(heading: str, lines: list[str], fallback_number: int) -> Phase:
    text, meta = _split_marker(_H2.match(heading).group(1))  # type: ignore[union-attr]
    hm = _PHASE_H.match(text)
    num = fallback_number
    name = text
    if hm:
        num, name = int(hm.group(1)), hm.group(2).strip()
    if "phase" in meta and meta["phase"].isdigit():
        num = int(meta["phase"])
    gate = meta.get("gate", DEFAULT_GATE).lower()
    if gate not in GATES:
        gate = DEFAULT_GATE
    phase = Phase(number=num, name=name, gate=gate)

    used: set[str] = set()
    pending: list[Step] = []  # unmarked steps; ids assigned after explicit ones
    for line in _trim(lines):
        sm = _STEP.match(line)
        if not sm:
            phase.body.append(line)
            continue
        stext, smeta = _split_marker(sm.group(2))
        step = Step(
            id=smeta.get("step", ""),
            text=stext,
            status=MARK_STEP[sm.group(1).lower()],
        )
        if step.id:
            used.add(step.id)
        else:
            pending.append(step)
        phase.body.append(step)
    n = 0
    for step in pending:
        while f"{num}.{n + 1}" in used:
            n += 1
        n += 1
        step.id = f"{num}.{n}"
        used.add(step.id)
    return phase


def parse(content: str) -> Plan:
    fm, body = _split_frontmatter(content)
    pre, secs = _sections(body)
    plan = Plan(
        id=str(fm.get("id", "") or ""),
        title=str(fm.get("title", "") or ""),
        status=str(fm.get("status", "draft") or "draft"),
        session_id=str(fm.get("session_id", "") or ""),
        created=str(fm.get("created", "") or ""),
    )
    if plan.status not in PLAN_STATUSES:
        plan.status = "draft"
    try:
        plan.current_phase = int(fm.get("current_phase", 1))
    except (TypeError, ValueError):
        plan.current_phase = 1
    try:
        plan.approved_phase = int(fm.get("approved_phase", 0) or 0)
    except (TypeError, ValueError):
        plan.approved_phase = 0
    plan.approved_by = str(fm.get("approved_by", "") or "")
    plan.extra_frontmatter = {k: v for k, v in fm.items() if k not in _KNOWN_FM}

    ctx = list(pre)
    for heading, lines in secs:
        title = _H2.match(heading).group(1)  # type: ignore[union-attr]
        low = _split_marker(title)[0].lower()
        if low == "context":
            ctx = lines
        elif low == "log":
            plan.log = _trim(lines)
        elif _PHASE_H.match(_split_marker(title)[0]) or "phase" in _split_marker(title)[1]:
            plan.phases.append(_parse_phase(heading, lines, len(plan.phases) + 1))
        else:
            plan.extra_sections.append("\n".join([heading, *_trim(lines)]))
    plan.context = "\n".join(_trim(ctx))
    if not plan.title:
        m = re.search(r"^#\s+(.+)$", body, re.M)
        plan.title = m.group(1).strip() if m else plan.id
    return plan


def serialize(plan: Plan) -> str:
    fm: dict[str, Any] = {
        "id": plan.id,
        "title": plan.title,
        "status": plan.status,
        "session_id": plan.session_id,
        "current_phase": plan.current_phase,
        "created": plan.created,
        **({"approved_phase": plan.approved_phase, "approved_by": plan.approved_by}
           if plan.approved_phase else {}),
        **plan.extra_frontmatter,
    }
    out = ["---", yaml.safe_dump(fm, sort_keys=False, allow_unicode=True, width=10_000).rstrip(), "---"]
    out += ["## Context", plan.context, ""]
    for p in plan.phases:
        out.append(f"## Phase {p.number}: {p.name}  <!-- nx:phase={p.number} gate={p.gate} -->")
        for item in p.body:
            if isinstance(item, Step):
                out.append(f"- [{STEP_MARK[item.status]}] {item.text}  <!-- nx:step={item.id} -->")
            else:
                out.append(item)
        if not any(isinstance(b, str) and b.startswith(EXIT_PREFIX) for b in p.body):
            out.append(EXIT_PREFIX)
        out.append("")
    for sec in plan.extra_sections:
        out += [sec, ""]
    out += ["## Log", *plan.log]
    return "\n".join(out).rstrip("\n") + "\n"
