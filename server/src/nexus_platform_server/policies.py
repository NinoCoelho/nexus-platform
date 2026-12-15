"""Policies de roteamento (NAIE fase 2) — módulo puro, sem LLM e sem I/O.

- classify_turn: sinais determinísticos do turno → (domínio, tier).
- Presets de pesos economy/balanced/performance sobre
  {quality, cost, latency, reliability}; `local` é filtro duro (não peso).
- rank: filtros duros ANTES do score; cada candidato volta com score,
  componentes e motivo de descarte.

Latência e confiabilidade ainda não têm dado: entram como constantes neutras
(NEUTRAL_LATENCY/NEUTRAL_RELIABILITY), iguais para todos, só para o contrato
de pesos já estar no lugar. As fases 3/4 (audit/observabilidade) passam a
alimentá-las com medições reais.

Os sinais de complexidade (constantes e regex) moram aqui e o llm_proxy os
reutiliza em route_is_complex, cujo comportamento legado não muda."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable, NamedTuple

from .config import ModelEntry
from .cost_estimator import TurnEstimate, estimate_cost

# --- sinais (compartilhados com o roteador legado do llm_proxy) -------------------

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
    r"\b(?:function|função|funcao|bug|compile|compilar|refactor|traceback|"
    r"stack ?trace|exception|regex|segfault)\b",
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
        elif isinstance(content, list):  # multipart: junte os trechos textuais
            for piece in content:
                if isinstance(piece, dict) and isinstance(piece.get("text"), str):
                    parts.append(piece["text"])
    return "\n".join(parts)


def without_system(messages: Any) -> Any:
    """Tira as mensagens system/developer: o prompt do agente é longo e igual em
    todo turno, então não diz nada sobre a dificuldade do pedido."""
    if not isinstance(messages, list):
        return messages
    return [
        m for m in messages
        if not (isinstance(m, dict) and m.get("role") in ("system", "developer"))
    ]


def only_last_user(messages: Any) -> Any:
    """Só a ÚLTIMA fala do usuário (sem system/developer, sem histórico, sem
    ferramentas). A dificuldade do pedido é a do que o usuário acabou de pedir:
    somar o histórico mandava um "olá" ao modelo caro numa conversa pesada. A
    continuidade ("sim", "continue") fica por conta da afinidade de sessão, que
    nunca desce de tier. Sem fala de usuário, devolve as mensagens sem system."""
    if not isinstance(messages, list):
        return messages
    for m in reversed(messages):
        if isinstance(m, dict) and m.get("role") == "user":
            return [m]
    return without_system(messages)


def has_code(text: str) -> bool:
    return bool("```" in text or CODE_DECL_RE.search(text) or CODE_PATH_RE.search(text))


def _last_user_text(messages: Any) -> str:
    if isinstance(messages, list):
        for msg in reversed(messages):
            if isinstance(msg, dict) and msg.get("role") == "user":
                return message_texts([msg])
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
    """Domínio e tier do turno, deterministico e sem LLM.

    Domínio: olha a ÚLTIMA fala do usuário (cai no texto todo sem ela);
    coding > reasoning > writing > general. Tier: pontuação por sinais —
    qualquer sinal do roteador legado (código, análise, prompt longo) já vale
    "complex", então o que o legado manda ao modelo complexo nunca cai abaixo
    disso; histórico longo, passos múltiplos, stack trace e resultados de
    ferramenta empurram para "advanced"."""
    # O prompt de sistema do agente (milhares de caracteres, igual em todo turno)
    # não diz nada sobre a dificuldade do pedido — fora do sinal. Sem isto, todo
    # turno de agente caía em "advanced" e ia para o modelo mais caro.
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

NEUTRAL_LATENCY = 0.5  # sem medição ainda (fase 3/4 alimenta)
NEUTRAL_RELIABILITY = 0.5  # idem
NEUTRAL_QUALITY = 0.5  # qualidade desconhecida é neutra, nunca 0

# pesos somam 1; `local` ranqueia com os pesos de balanced entre os locais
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
    """Normaliza (minúsculas, alias local_only → local)."""
    lowered = name.strip().lower()
    return POLICY_ALIASES.get(lowered, lowered)


def policy_for_tier(tier: str) -> str:
    """Tier de complexidade → policy do `auto`."""
    return TIER_POLICY.get(tier, "balanced")


class Candidate(NamedTuple):
    """Modelo do catálogo + o que o ModelEntry não carrega: implantação
    efetiva (local/cloud/private) e se está habilitado."""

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
    """Todos os candidatos com score/componentes/motivo de descarte.

    Sobreviventes primeiro (score desc, nome asc — desempate determinístico),
    depois os descartados por nome. Filtros duros antes do score: habilitado +
    routing_enabled, gate de grupo (`allowed`), local (policy local mantém SÓ
    deployment local), visão quando há imagem, nível de raciocínio pedido
    (modelo sem reasoning_levels cai) e janela de contexto ≥ input estimado.
    Custo vem do estimador e é normalizado (min-max) entre os sobreviventes;
    custos iguais não discriminam (componente 1.0). Na policy local, sem
    sobrevivente devolve lista VAZIA (fail-closed: o chamador responde 503,
    nunca degrada para cloud). Policy desconhecida → ValueError."""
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
        # raciocínio só é cobrado de quem raciocina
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

    # round evita que ruído de ponto flutuante quebre o desempate por nome
    # Empate (sem preço/qualidade cadastrados todos pontuam igual): vale o modelo
    # padrão do catálogo — a preferência já declarada do admin — e só depois o nome.
    # Antes o desempate era só por nome, e "GLM" vencia "GLM-Flash" por ordem alfabética.
    survivors.sort(key=lambda s: (-round(s.score, 9), not s.entry.default, s.entry.name))
    dropped.sort(key=lambda s: s.entry.name)
    return [*survivors, *dropped]


def survivors(ranking: list[Scored]) -> list[Scored]:
    """Só os candidatos que passaram nos filtros duros, em ordem de escolha."""
    return [s for s in ranking if s.discarded is None]
