# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Adaptive taxonomy: derive IS_A suggestions from what extraction actually produced.

Bottom-up and *suggestion-only*: nothing here writes to the ontology. The
extractor may emit entity types that are not in ``entity_types.csv`` (they
are just labels on rows in the entity graph). Those "orphan" types are the
signal that the schema drifted from the corpus. For each orphan we propose
(a) adding it to the ontology and (b) a parent among the existing types, so
the hierarchy grows from the data instead of being designed up front.

Deterministic on purpose (no LLM / embedder): lexical evidence from the type
name against existing type names and prototype phrases. That keeps the
suggestion fast, free and testable; the user reviews and accepts each one.
"""

from __future__ import annotations

import re
from typing import Any

from ..ontology_store import OntologySnapshot

_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_WORD_RE = re.compile(r"[a-z0-9]+")
MIN_PARENT_SCORE = 0.34
MAX_SUGGESTIONS = 30


def normalize_type_name(raw: str) -> str:
    """Coerce an extractor label to the ontology's snake_case, or ``""``."""
    name = re.sub(r"[^a-z0-9]+", "_", (raw or "").strip().lower()).strip("_")
    return name if _NAME_RE.match(name) else ""


def _words(text: str) -> set[str]:
    return set(_WORD_RE.findall(text.lower()))


def _stem(w: str) -> str:
    return w[:-1] if len(w) > 3 and w.endswith("s") else w


def score_parent(orphan: str, candidate: Any) -> float:
    """How strongly ``candidate`` (an EntityType) looks like a parent of ``orphan``."""
    toks = [_stem(t) for t in orphan.split("_") if t]
    if not toks:
        return 0.0
    cand = _stem(candidate.type.replace("_", ""))
    if cand == "".join(toks):
        return 0.0  # same label modulo plural/underscores — not a child
    head = toks[-1]  # head noun of "software_project" is "project"
    if _stem(candidate.type) == head:
        return 1.0
    if _stem(candidate.type) in toks:
        return 0.7
    proto = _words(" ".join([candidate.type.replace("_", " "), candidate.prototypes_en,
                             candidate.prototypes_pt, candidate.description]))
    proto = {_stem(w) for w in proto}
    hits = sum(1 for t in toks if t in proto)
    return hits / len(toks) * 0.6


def suggest(snapshot: OntologySnapshot, counts: dict[str, int]) -> list[dict[str, Any]]:
    """Proposals for entity types present in the graph but absent from the ontology.

    Each: ``{type, label, count, parent, score, reason}``. Sorted by how many
    entities carry the type. ``parent`` is ``""`` when no candidate clears
    ``MIN_PARENT_SCORE`` (the type is proposed as a new root).
    """
    known = set(snapshot.type_names())
    merged: dict[str, dict[str, Any]] = {}
    for label, n in counts.items():
        name = normalize_type_name(label)
        if not name or name in known or n <= 0:
            continue
        slot = merged.setdefault(name, {"label": label, "count": 0})
        slot["count"] += n

    out: list[dict[str, Any]] = []
    for name, info in merged.items():
        best, best_score = "", 0.0
        for cand in snapshot.entity_types:
            sc = score_parent(name, cand)
            if sc > best_score:
                best, best_score = cand.type, sc
        parent = best if best_score >= MIN_PARENT_SCORE else ""
        out.append({
            "type": name,
            "label": info["label"],
            "count": info["count"],
            "parent": parent,
            "score": round(best_score, 2) if parent else 0.0,
            "reason": (
                f"{info['count']} entities carry this type; it looks like a kind of '{parent}'"
                if parent else
                f"{info['count']} entities carry this type; no close existing type — proposed as a new root"
            ),
        })
    out.sort(key=lambda p: (-p["count"], p["type"]))
    return out[:MAX_SUGGESTIONS]


def build_tree(snapshot: OntologySnapshot, counts: dict[str, int]) -> list[dict[str, Any]]:
    """Forest of ontology types with own + subtree entity counts."""
    kids: dict[str, list[str]] = {}
    names = set(snapshot.type_names())
    roots: list[str] = []
    for t in snapshot.entity_types:
        if t.parent and t.parent in names and t.parent != t.type:
            kids.setdefault(t.parent, []).append(t.type)
        else:
            roots.append(t.type)
    by_name = {t.type: t for t in snapshot.entity_types}

    def node(name: str, seen: frozenset[str]) -> dict[str, Any]:
        children = [node(c, seen | {name}) for c in kids.get(name, []) if c not in seen]
        own = counts.get(name, 0)
        return {
            "type": name,
            "description": by_name[name].description,
            "count": own,
            "total": own + sum(c["total"] for c in children),
            "children": children,
        }

    return [node(r, frozenset()) for r in roots]
