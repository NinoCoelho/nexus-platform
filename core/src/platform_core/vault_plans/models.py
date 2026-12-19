# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Dataclasses for vault plan files (``plans/<date>-<slug>.md``)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

PLAN_STATUSES = ("draft", "approved", "executing", "done", "abandoned")
ACTIVE_STATUSES = ("draft", "approved", "executing")
GATES = ("auto", "user")
DEFAULT_GATE = "user"  # the safe choice when a hand edit drops the marker

# Step state <-> checkbox character.
STEP_STATUSES = ("open", "done", "skipped", "failed")
STEP_MARK = {"open": " ", "done": "x", "skipped": "-", "failed": "!"}
MARK_STEP = {v: k for k, v in STEP_MARK.items()}


@dataclass
class Step:
    id: str  # "<phase>.<n>"
    text: str
    status: str = "open"

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "text": self.text, "status": self.status}


@dataclass
class Phase:
    number: int
    name: str
    gate: str = DEFAULT_GATE
    # Ordered body: Step objects interleaved with raw prose/blank lines so hand
    # edits (notes between items) survive a round trip.
    body: list[Step | str] = field(default_factory=list)

    @property
    def steps(self) -> list[Step]:
        return [b for b in self.body if isinstance(b, Step)]

    @property
    def exit_check(self) -> str:
        for b in self.body:
            if isinstance(b, str) and b.startswith(EXIT_PREFIX):
                return b[len(EXIT_PREFIX):].strip()
        return ""

    @exit_check.setter
    def exit_check(self, value: str) -> None:
        line = f"{EXIT_PREFIX} {value}".rstrip()
        for i, b in enumerate(self.body):
            if isinstance(b, str) and b.startswith(EXIT_PREFIX):
                self.body[i] = line
                return
        self.body.append(line)

    def to_dict(self) -> dict[str, Any]:
        return {
            "number": self.number,
            "name": self.name,
            "gate": self.gate,
            "exit_check": self.exit_check,
            "steps": [s.to_dict() for s in self.steps],
        }


EXIT_PREFIX = "**Exit check:**"


@dataclass
class Plan:
    id: str
    title: str
    status: str = "draft"
    session_id: str = ""
    current_phase: int = 1
    created: str = ""
    # Phase the user has approved entering (gate=user) and the ask_user request
    # id that carried the approval (single-use).
    approved_phase: int = 0
    approved_by: str = ""
    context: str = ""
    phases: list[Phase] = field(default_factory=list)
    log: list[str] = field(default_factory=list)
    # Unknown frontmatter keys and unknown ``## `` sections, kept verbatim.
    extra_frontmatter: dict[str, Any] = field(default_factory=dict)
    extra_sections: list[str] = field(default_factory=list)

    def phase(self, number: int) -> Phase | None:
        return next((p for p in self.phases if p.number == number), None)

    def find_step(self, step_id: str) -> tuple[Phase, Step] | None:
        for p in self.phases:
            for s in p.steps:
                if s.id == step_id:
                    return p, s
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "status": self.status,
            "session_id": self.session_id,
            "current_phase": self.current_phase,
            "approved_phase": self.approved_phase,
            "created": self.created,
            "context": self.context,
            "phases": [p.to_dict() for p in self.phases],
            "log": list(self.log),
        }
