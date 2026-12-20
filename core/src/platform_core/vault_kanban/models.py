# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Dataclasses for kanban entities and the is_kanban_file predicate."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import yaml

KANBAN_PLUGIN_KEY = "kanban-plugin"

CARD_STATUSES = {"running", "done", "failed"}
CARD_PRIORITIES = {"low", "med", "high", "urgent"}
# Why a card ended in "failed" (``Card.error``). "cancelled" is a deliberate
# stop and is never auto-retried; the rest are resumable.
CARD_ERRORS = {"iteration_limit", "exception", "incomplete", "cancelled"}


@dataclass
class Card:
    id: str
    title: str
    body: str = ""
    session_id: str | None = None
    status: str | None = None  # None | "running" | "done" | "failed"
    checked: bool = False  # GFM task checkbox state — independent of run-status
    # Metadata — all optional. Persisted as nx:<key>=value comments inside the
    # card body so hand-edited markdown round-trips cleanly.
    due: str | None = None        # ISO date "YYYY-MM-DD"
    priority: str | None = None   # one of CARD_PRIORITIES
    labels: list[str] = field(default_factory=list)
    assignees: list[str] = field(default_factory=list)
    # Auto-retry bookkeeping: how many "continue" retries were spent on the
    # current run, and why the last run failed (one of CARD_ERRORS).
    retries: int = 0
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"id": self.id, "title": self.title, "body": self.body}
        if self.session_id:
            out["session_id"] = self.session_id
        if self.status:
            out["status"] = self.status
        if self.checked:
            out["checked"] = True
        if self.due:
            out["due"] = self.due
        if self.priority:
            out["priority"] = self.priority
        if self.labels:
            out["labels"] = list(self.labels)
        if self.assignees:
            out["assignees"] = list(self.assignees)
        if self.retries:
            out["retries"] = self.retries
        if self.error:
            out["error"] = self.error
        return out


@dataclass
class Lane:
    id: str
    title: str
    cards: list[Card] = field(default_factory=list)
    prompt: str | None = None
    model: str | None = None
    bot: str | None = None  # @handle of the bot that executes this lane's runs
    webhook_token: str | None = None
    webhook_enabled: bool = False
    wip_limit: int | None = None
    color: str | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"id": self.id, "title": self.title, "cards": [c.to_dict() for c in self.cards]}
        if self.prompt is not None:
            out["prompt"] = self.prompt
        if self.model is not None:
            out["model"] = self.model
        if self.bot is not None:
            out["bot"] = self.bot
        if self.wip_limit is not None:
            out["wip_limit"] = self.wip_limit
        if self.color:
            out["color"] = self.color
        return out


@dataclass
class Board:
    title: str
    lanes: list[Lane] = field(default_factory=list)
    frontmatter: dict[str, Any] = field(default_factory=dict)
    board_prompt: str | None = None

    def _fm_int(self, key: str) -> int | None:
        try:
            v = int(self.frontmatter.get(key))
        except (TypeError, ValueError):
            return None
        return v if v >= 0 else None

    @property
    def card_max_retries(self) -> int | None:
        """Per-board override of ``agent.card_max_retries`` (frontmatter)."""
        return self._fm_int("card_max_retries")

    @property
    def card_max_iterations(self) -> int | None:
        """Per-board override of ``agent.card_max_iterations`` (frontmatter)."""
        v = self._fm_int("card_max_iterations")
        return v or None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "title": self.title,
            "lanes": [ln.to_dict() for ln in self.lanes],
        }
        if self.board_prompt is not None:
            out["board_prompt"] = self.board_prompt
        if self.card_max_retries is not None:
            out["card_max_retries"] = self.card_max_retries
        if self.card_max_iterations is not None:
            out["card_max_iterations"] = self.card_max_iterations
        return out


def is_kanban_file(content: str) -> bool:
    """Return True if the file's frontmatter declares it a kanban board."""
    if not content.startswith("---"):
        return False
    end = content.find("\n---", 3)
    if end == -1:
        return False
    try:
        fm = yaml.safe_load(content[3:end]) or {}
    except yaml.YAMLError:
        return False
    return isinstance(fm, dict) and KANBAN_PLUGIN_KEY in fm
