# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Routing policies (NAIE phase 2) — pure module, no LLM and no I/O.

- classify_turn: deterministic signals of the turn → (domain, tier).
- Weight presets economy/balanced/performance over
  {quality, cost, latency, reliability}; `local` is a hard filter (not a weight).
- rank: hard filters BEFORE the score; each candidate comes back with score,
  components and discard reason.

Latency and reliability have no data yet: they enter as neutral constants
(NEUTRAL_LATENCY/NEUTRAL_RELIABILITY), equal for all, only so the weights
contract is already in place. Phases 3/4 (audit/observability) will
feed them with real measurements.

The complexity signals (constants and regex) live here and llm_proxy
reuses them in route_is_complex, whose legacy behavior does not change."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable, NamedTuple

from platform_core.turn_note import split as split_note

from .config import ModelEntry
from .cost_estimator import TurnEstimate, estimate_cost

# --- signals (shared with llm_proxy's legacy router) -------------------

COMPLEX_HINTS = (
    "analise",
    "análise",
    "compare",
    "por que",
    "design",
    "refator",
    "arquitetura",
    "trade-off",
    "revise",
)
CODE_DECL_RE = re.compile(r"\b(?:def|class)\s+[A-Za-z_]\w*")
CODE_PATH_RE = re.compile(
    r"\b[\w.-]+/[\w.-]+\.(?:py|ts|tsx|js|jsx|go|rs|java|rb|php|c|cpp|h|sql)\b"
)
LONG_PROMPT_CHARS = 2000
_MEDIUM_PROMPT_CHARS = 600

_STACK_TRACE_RE = re.compile(
    r"Traceback \(most recent call last\)|^\s+at\s+[\w.$<>]+\(.*:\d+(?::\d+)?\)"
    r"|\bat\s+[\w.$]+\([\w.]+\.java:\d+\)|\bpanic:|\bException in thread",
    re.MULTILINE,
)
_CODE_WORDS_RE = re.compile(
    r"\b(?:function|função|funcao|función|bug|compile|compilar|refactor|traceback|"
    r"stack ?trace|exception|regex|segfault|script|python|javascript|typescript|"
    r"sql|algoritmo|algorithm|endpoint)\b",
    re.IGNORECASE,
)
_REASONING_RE = re.compile(
    r"\b(?:analy[sz]e|analise|análise|prove|demonstre|compare|why|por que|porquê|"
    r"step[- ]by[- ]step|passo a passo|calcule|calculate|equação|equation|"
    r"theorem|teorema|derivada|integral|deduce|deduza)\b"
    r"|\d\s*[-+*/^=]\s*\d",
    re.IGNORECASE,
)
_WRITING_RE = re.compile(
    r"\b(?:write|escreva|rewrite|reescreva|summari[sz]e|resuma|resumo|translate|"
    r"traduza|e-?mail|redija|draft)\b",
    re.IGNORECASE,
)
_MULTISTEP_RE = re.compile(
    r"passo a passo|step[- ]by[- ]step|\bfirst\b[^\n]*\bthen\b"
    r"|\bprimeiro\b[^\n]*\bdepois\b",
    re.IGNORECASE,
)
_NUMBERED_ITEM_RE = re.compile(r"^\s*\d+[.)]\s+\S", re.MULTILINE)

DOMAINS = ("coding", "reasoning", "writing", "general")
TIERS = ("simple", "medium", "complex", "advanced")


class TurnSignal(NamedTuple):
    domain: str
    tier: str


def message_texts(messages: Any) -> str:
    if not isinstance(messages, list):
        return ""
    parts: list[str] = []
    for msg in messages:
        if not isinstance(msg, dict):
            continue
        content = msg.get("content")
        if isinstance(content, str):
            parts.append(content)
        elif isinstance(content, list):  # multipart: join the text parts
            for piece in content:
                if isinstance(piece, dict) and isinstance(piece.get("text"), str):
                    parts.append(piece["text"])
    return "\n".join(parts)


def without_system(messages: Any) -> Any:
    """Drops system/developer messages: the agent prompt is long and identical in
    every turn, so it says nothing about the difficulty of the request."""
    if not isinstance(messages, list):
        return messages
    return [
        m for m in messages
        if not (isinstance(m, dict) and m.get("role") in ("system", "developer"))
    ]


def has_code(text: str) -> bool:
    return bool("```" in text or CODE_DECL_RE.search(text) or CODE_PATH_RE.search(text))


def _last_user_text(messages: Any) -> str:
    if isinstance(messages, list):
        for msg in reversed(messages):
            if isinstance(msg, dict) and msg.get("role") == "user":
                return split_note(message_texts([msg]).rstrip())[0]
    return ""


def _count_tool_results(messages: Any) -> int:
    n = 0
    if not isinstance(messages, list):
        return 0
    for msg in messages:
        if not isinstance(msg, dict):
            continue
        if msg.get("role") == "tool":
            n += 1
        content = msg.get("content")
        if isinstance(content, list):
            n += sum(
                1 for p in content if isinstance(p, dict) and p.get("type") == "tool_result"
            )
    return n


def _classify_domain(text: str) -> str:
    if has_code(text) or _STACK_TRACE_RE.search(text) or _CODE_WORDS_RE.search(text):
        return "coding"
    if _REASONING_RE.search(text):
        return "reasoning"
    if _WRITING_RE.search(text):
        return "writing"
    return "general"


def classify_turn(messages: Any) -> TurnSignal:
    """Domain and tier of the turn, deterministic and LLM-free.

    Domain: looks at the user's LAST message (falls back to the whole text without it);
    coding > reasoning > writing > general. Tier: score by signals —
    any signal from the legacy router (code, analysis, long prompt) already counts as
    "complex", so what the legacy sends to the complex model never falls below
    that; long history, multiple steps, stack trace and tool results
    push to "advanced"."""
    # The agent's system prompt (thousands of characters, identical in every turn)
    # says nothing about the difficulty of the request — out of the signal. Without this, every
    # agent turn fell into "advanced" and went to the most expensive model.
    messages = without_system(messages)
    text = message_texts(messages)
    if not text:
        return TurnSignal("general", "simple")
    domain = _classify_domain(_last_user_text(messages) or text)

    score = 0
    if len(text) > LONG_PROMPT_CHARS:
        score += 2
    elif len(text) > _MEDIUM_PROMPT_CHARS:
        score += 1
    if has_code(text):
        score += 2
    if _STACK_TRACE_RE.search(text):
        score += 1
    lowered = text.lower()
    if any(hint in lowered for hint in COMPLEX_HINTS):
        score += 2
    if _MULTISTEP_RE.search(text) or len(_NUMBERED_ITEM_RE.findall(text)) >= 3:
        score += 1
    if isinstance(messages, list) and len(messages) >= 8:
        score += 1
    tools = _count_tool_results(messages)
    if tools >= 5:
        score += 2
    elif tools >= 1:
        score += 1

    if score <= 0:
        tier = "simple"
    elif score == 1:
        tier = "medium"
    elif score <= 4:
        tier = "complex"
    else:
        tier = "advanced"
    return TurnSignal(domain, tier)


# --- policies --------------------------------------------------------------------

NEUTRAL_LATENCY = 0.5  # no measurement yet (phase 3/4 feeds it)
NEUTRAL_RELIABILITY = 0.5  # idem
NEUTRAL_QUALITY = 0.5  # unknown quality is neutral, never 0

# weights sum to 1; `local` ranks with balanced's weights among the local ones
POLICY_WEIGHTS: dict[str, dict[str, float]] = {
    "economy": {"quality": 0.20, "cost": 0.60, "latency": 0.10, "reliability": 0.10},
    "balanced": {"quality": 0.40, "cost": 0.35, "latency": 0.125, "reliability": 0.125},
    "performance": {"quality": 0.70, "cost": 0.10, "latency": 0.10, "reliability": 0.10},
}
POLICY_WEIGHTS["local"] = POLICY_WEIGHTS["balanced"]

POLICY_ALIASES = {"local_only": "local"}
TIER_POLICY = {
    "simple": "economy",
    "medium": "balanced",
    "complex": "performance",
    "advanced": "performance",
}


def normalize_policy(name: str) -> str:
    """Normalizes (lowercase, alias local_only → local)."""
    lowered = name.strip().lower()
    return POLICY_ALIASES.get(lowered, lowered)


def policy_for_tier(tier: str) -> str:
    """Complexity tier → `auto` policy."""
    return TIER_POLICY.get(tier, "balanced")


class Candidate(NamedTuple):
    """Catalog model + what ModelEntry does not carry: effective
    deployment (local/cloud/private) and whether it is enabled."""

    entry: ModelEntry
    deployment: str
    enabled: bool = True


@dataclass
class Scored:
    entry: ModelEntry
    score: float = 0.0
    components: dict[str, float] = field(default_factory=dict)
    discarded: str | None = None
    est_cost: float | None = None


def _quality(entry: ModelEntry, domain: str) -> float:
    if domain in entry.quality:
        return float(entry.quality[domain])
    if entry.quality:
        vals = list(entry.quality.values())
        return float(sum(vals) / len(vals))
    return NEUTRAL_QUALITY


_LEVELS_ASKED = ("low", "medium", "high", "max")


def _discard_reason(
    cand: Candidate,
    policy: str,
    est: TurnEstimate,
    allowed: Callable[[str], bool] | None,
    needs_vision: bool,
    reasoning: str | None,
) -> str | None:
    entry = cand.entry
    if not cand.enabled:
        return "disabled"
    if not entry.routing_enabled:
        return "routing_disabled"
    if allowed is not None and not allowed(entry.name):
        return "group_not_allowed"
    if policy == "local" and cand.deployment != "local":
        return "not_local"
    if needs_vision and not entry.vision:
        return "no_vision"
    if reasoning in _LEVELS_ASKED and not entry.reasoning_levels:
        return "no_reasoning"
    if entry.context_window and est.input_tokens > entry.context_window:
        return "context_too_small"
    return None


def rank(
    candidates: list[Candidate],
    policy: str,
    signal: TurnSignal,
    est: TurnEstimate,
    *,
    allowed: Callable[[str], bool] | None = None,
    needs_vision: bool = False,
    reasoning: str | None = None,
) -> list[Scored]:
    """All candidates with score/components/discard reason.

    Survivors first (score desc, name asc — deterministic tie-break),
    then the discarded by name. Hard filters before the score: enabled +
    routing_enabled, group gate (`allowed`), local (local policy keeps ONLY
    local deployment), vision when there is an image, requested reasoning level
    (a model without reasoning_levels drops) and context window ≥ estimated input.
    Cost comes from the estimator and is normalized (min-max) among the survivors;
    equal costs do not discriminate (component 1.0). On local policy, with no
    survivor it returns an EMPTY list (fail-closed: the caller answers 503,
    never degrades to cloud). Unknown policy → ValueError."""
    policy = normalize_policy(policy)
    weights = POLICY_WEIGHTS.get(policy)
    if weights is None:
        raise ValueError(f"unknown policy: {policy!r}")

    survivors: list[Scored] = []
    dropped: list[Scored] = []
    for cand in candidates:
        reason = _discard_reason(cand, policy, est, allowed, needs_vision, reasoning)
        if reason is not None:
            dropped.append(Scored(cand.entry, discarded=reason))
            continue
        # reasoning is only charged for those that reason
        rtokens = est.reasoning_tokens if cand.entry.reasoning_levels else 0
        survivors.append(
            Scored(
                cand.entry,
                est_cost=estimate_cost(
                    cand.entry, est.input_tokens, est.output_tokens, rtokens
                ),
            )
        )

    if policy == "local" and not survivors:
        return []

    costs = [s.est_cost or 0.0 for s in survivors]
    lo, hi = (min(costs), max(costs)) if costs else (0.0, 0.0)
    for s, cost in zip(survivors, costs):
        cost_component = 1.0 if hi == lo else 1.0 - (cost - lo) / (hi - lo)
        s.components = {
            "quality": _quality(s.entry, signal.domain),
            "cost": cost_component,
            "latency": NEUTRAL_LATENCY,
            "reliability": NEUTRAL_RELIABILITY,
        }
        s.score = sum(weights[k] * v for k, v in s.components.items())

    # round keeps floating-point noise from breaking the name tie-break
    # Tie (with no price/quality registered everyone scores equal): the catalog's default
    # model wins — the admin's already-declared preference — and only then the name.
    # Before, the tie-break was by name only, and "GLM" beat "GLM-Flash" by alphabetical order.
    survivors.sort(key=lambda s: (-round(s.score, 9), not s.entry.default, s.entry.name))
    dropped.sort(key=lambda s: s.entry.name)
    return [*survivors, *dropped]


def survivors(ranking: list[Scored]) -> list[Scored]:
    """Only the candidates that passed the hard filters, in order of choice."""
    return [s for s in ranking if s.discarded is None]
