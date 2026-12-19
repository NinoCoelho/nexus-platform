# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""/internal/llm — proxy LLM do gateway (invariantes nº 2 e nº 11).

Workers NUNCA veem chaves: chamam este proxy com o token efêmero de
instância; o gateway injeta a chave do upstream (v2.1 §7.5: api_key_enc do
provedor decifrada em memória > env name legado > sem Authorization para
provedor local sem key), envia o upstream_model do cadastro e mede e
reconcilia a quota. Estouro = 402 quota_exceeded — NUNCA 429.

Resolução de modelo (política DB × platform.toml — decisiva, única):
- Tabela `models` VAZIA ⇒ espelha [[models]] do platform.toml (comportamento
  pré-DB; cobre bancos criados antes do catálogo no DB).
- DB POPULADO ⇒ o DB é a fonte da verdade; o toml é IGNORADO — inclusive um
  nome que só existe no toml resolve como unknown_model (404). O seed do
  boot (routes_models.seed_models_from_config) materializa o toml na tabela,
  então em produção o DB nasce populado.

Roteador por complexidade: com router_config.complex_enabled, pedidos SEM
model explícito (ou com "auto") passam por heurística local determinística
sobre as mensagens (route_is_complex — sem chamada LLM) e vão para
complex_model ou default_model. Model explícito real nunca é re-roteado.

Estratégias (fase 5, plano §7.2) — o model do pedido pode ser "strategy:<id>":
- automatic: a heurística de complexidade de sempre (router_config); também
  cobre "auto" e model ausente. Rótulo no usage: "automatic". Sem roteador
  complex ligado (e com catálogo no DB), o turno é classificado
  (classifier.py — heurístico por padrão, ONNX opcional; fallback sempre
  policies.classify_turn) e o tier escolhe a policy: simple→economy,
  medium→balanced, complex/advanced→performance; sem elegível, cai no legado.
- economy/balanced/performance: modelo (+ fallback) fixos da linha em
  model_strategies — escolha do admin, SEM heurística. SEM modelo fixado (NAIE
  fase 2) a policy ranqueia o catálogo (policies.rank): o vencedor é o modelo e
  o próximo elegível, o fallback; nenhum elegível ⇒ 503 strategy_unconfigured.
  "strategy:local_only" é alias de "strategy:local".
- local: modelo e fallback têm que pertencer a provedor com local=1 (sem
  linha, o ranking só considera modelos locais); sem
  config válida ⇒ 503 strategy_unconfigured — NUNCA re-roteia para cloud
  (restrição de privacidade, não preferência). O fallback do fluxo normal
  (router_config) não se aplica: o dela também é local, ou não há retry.
- nome real explícito: verdade estrita de sempre (404 desconhecido);
  rótulo de estratégia vazio.
Config quebrada (modelo da estratégia apagado/desabilitado, provedor
deixou de ser local) ⇒ 503 strategy_unconfigured — visível de propósito,
nunca degrada silenciosamente para o default. "strategy:<desconhecido>" é
404 unknown_model. O gate de grupo (flags_json.models) vale para modelo e
fallback resolvidos por QUALQUER caminho.

Escada de tentativas (NAIE 3.2, escalation.plan_attempts): primário → UM retry
no mesmo modelo → fallback → escalation (só na escolha automática: melhor candidato
`performance` ainda não tentado, um nível de raciocínio acima). Só avança em falha de transporte,
5xx ou 429 — outro 4xx volta ao cliente. Teto em [routing] max_total_attempts
(padrão 4); na estratégia local toda tentativa é local (fail-closed). A MESMA
reserva de quota serve a todas — o reconcile usa os preços de quem atendeu.
Streaming: só há nova tentativa enquanto nada chegou ao cliente (send inicial /
status); depois do primeiro chunk não há retry — erro no meio do stream libera
a reserva como antes. Resposta: X-Nexus-Attempts e X-Nexus-Route-Source.

Audit (NAIE 4): uma linha em routing_decisions por pedido que chegou à escada
(gravada no FIM — desfecho, tentativas, latência e custo real do settle; em
streaming, depois do stream; client_abort se o cliente desistiu). Só metadados
de roteamento. Falha ao gravar vira warning. Respostas de sucesso trazem
X-Nexus-Model e X-Nexus-Upstream-Model. [routing] shadow = true: onde as
policies preenchem lacunas (auto sem router_config; estratégia sem modelo
fixado, exceto local) serve a seleção LEGADA e só registra o que a policy
escolheria (shadow_model/shadow_policy); sem legado utilizável, vale a policy.

Afinidade de sessão (NAIE 3.1): com X-Nexus-Session-Id, a escolha AUTOMÁTICA
(auto/ausente/policy sem modelo fixado) é guardada em session_routing_state e
reaproveitada (loop de ferramentas sempre; mensagem nova só sobe de tier).
"""

from __future__ import annotations

import json
import logging
import os
import time
from types import SimpleNamespace
from typing import Any, AsyncIterator, NamedTuple

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from .capabilities import plan_flags
from .config import ModelEntry
from .cost_estimator import (
    IMAGE_PART_TYPES,
    IMAGE_TOKENS,
    TurnEstimate,
    estimate_cost,
    estimate_input_tokens,
    estimate_output_tokens,
    is_image_part,
    reasoning_allowance,
)
from .db import USAGE_SESSION, USAGE_STRATEGY, USAGE_UPSTREAM
from .escalation import PRIMARY, DEFAULT_MAX_TOTAL, Attempt, plan_attempts, retriable_failure
from .model_caps import REASONING_LEVELS, deployment_effective, load_levels, load_quality
from .classifier import (
    ClassifierResult,
    HEURISTIC_VERSION,
    effective_classifier_cfg,
    get_runtime,
    select_text,
)
from .policies import (
    COMPLEX_HINTS,
    CODE_DECL_RE,
    CODE_PATH_RE,
    LONG_PROMPT_CHARS,
    TIERS,
    Candidate,
    TurnSignal,
    message_texts,
    without_system,
    normalize_policy,
    policy_for_tier,
    rank,
    survivors,
)
from .reasoning import Resolution, parse_reasoning, resolve_reasoning
from .quota import QuotaDecision
from .security import decrypt_secret

_log = logging.getLogger(__name__)

router = APIRouter(prefix="/internal/llm")

_DROP_REQ_HEADERS = {"authorization", "host", "content-length", "connection", "cookie"}

# Modelo cujo nome significa "deixa o gateway escolher" — reservado ao
# roteador; o CRUD de /admin/models o rejeita.
AUTO_MODEL = "auto"

# Resposta: nível de raciocínio EFETIVO da tentativa vencedora (NAIE)
REASONING_HEADER = "X-Nexus-Reasoning-Effective"
# Resposta: custo estimado (USD, 6 casas) do modelo que atendeu — informativo
COST_HEADER = "X-Nexus-Cost-Estimate"
# Resposta: origem da escolha do modelo — affinity|classified|pinned|explicit
ROUTE_SOURCE_HEADER = "X-Nexus-Route-Source"
# Resposta: quantas tentativas upstream o pedido consumiu (escada 3.2)
ATTEMPTS_HEADER = "X-Nexus-Attempts"
# Respostas: modelo LÓGICO que atendeu e o id real no provedor (audit NAIE 4)
MODEL_HEADER = "X-Nexus-Model"
UPSTREAM_MODEL_HEADER = "X-Nexus-Upstream-Model"
# Classificação do turno (amigável na UI; nunca expõe o modelo).
TIER_HEADER = "X-Nexus-Tier"
DOMAIN_HEADER = "X-Nexus-Domain"
# Audit trail: tetos do candidates_json (só metadados, tamanho limitado)
_CAND_TOP = 5
_CAND_DROPPED = 10
_CAND_MAX_CHARS = 4000
# Afinidade de sessão: falhas consecutivas do modelo guardado que o descartam
AFFINITY_FAIL_RESET = 2

# Estratégias (fase 5): o model viaja como "strategy:<id>" e o gateway
# resolve. "automatic" é o roteador de sempre (router_config); as explícitas
# têm linha própria em model_strategies.
STRATEGY_PREFIX = "strategy:"
AUTOMATIC_STRATEGY = "automatic"
EXPLICIT_STRATEGIES = ("economy", "balanced", "performance", "local")

# Heurística do roteador: os sinais (código, análise, prompt longo) moram em
# policies.py e são compartilhados com o classificador de tier.
_COMPLEX_HINTS = COMPLEX_HINTS
_CODE_DECL_RE = CODE_DECL_RE
_CODE_PATH_RE = CODE_PATH_RE
_LONG_PROMPT_CHARS = LONG_PROMPT_CHARS


def _err(status: int, message: str, code: str, **extra: Any) -> JSONResponse:
    return JSONResponse(
        {"error": {"message": message, "type": code, "code": code, **extra}},
        status_code=status,
    )


def _instance_handle(request: Request):
    """Autentica o token efêmero de instância. Header X-User-Id sozinho NÃO
    autentica nada — o metering não pode ser atribuído ao usuário errado.
    Retorna (handle, erro) — erro é JSONResponse pronta ou None."""
    auth = request.headers.get("authorization", "")
    token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    supervisor = request.app.state.platform.supervisor
    handle = supervisor.get_by_token(token) if token else None
    if handle is None:
        return None, _err(401, "invalid or missing worker instance token", "unauthorized")
    return handle, None


# --- catálogo: resolução DB → toml ------------------------------------------


def _entry_from_row(platform: Any, row: dict[str, Any]) -> ModelEntry | None:
    """Linha do DB → ModelEntry. Com provider_id, base_url/api_key_env vêm
    do provedor (vencem os próprios da linha, que ficam como fallback de
    configuração legada); provedor ausente ou desabilitado ⇒ None — o modelo
    não resolve (404 no proxy), nunca sai com configuração incompleta."""
    base_url = row["base_url"]
    api_key_env = row["api_key_env"]
    provider_id = row.get("provider_id")
    if provider_id:
        provider = platform.store.get_provider(str(provider_id))
        if provider is None or not provider["enabled"]:
            return None
        base_url = provider["base_url"]
        api_key_env = provider["api_key_env"]
    return ModelEntry(
        name=str(row["name"]),
        base_url=str(base_url or ""),
        api_key_env=str(api_key_env or ""),
        upstream_model=str(row["upstream_model"] or row["name"]),
        input_price_per_mtok=float(row["input_price"] or 0),
        output_price_per_mtok=float(row["output_price"] or 0),
        default=bool(row["is_default"]),
        provider_id=str(provider_id or ""),
        vision=bool(row.get("vision")),
        context_window=int(row.get("context_window") or 0),
        reasoning_levels=tuple(load_levels(row.get("reasoning_levels"))),
        quality=load_quality(row.get("quality")),
        deployment=str(row.get("deployment") or ""),
        routing_enabled=bool(row.get("routing_enabled", 1)),
        allow_fallback=bool(row.get("allow_fallback", 1)),
        cached_input_price_per_mtok=(
            float(row["cached_input_price"])
            if row.get("cached_input_price") is not None
            else None
        ),
    )


def _toml_catalog(config: Any) -> list[dict[str, Any]]:
    """Espelho row-like do [[models]] do toml (DB vazio)."""
    return [
        {
            "name": e.name,
            "base_url": e.base_url,
            "api_key_env": e.api_key_env,
            "upstream_model": e.upstream_model,
            "input_price": e.input_price_per_mtok,
            "output_price": e.output_price_per_mtok,
            "is_default": e.default,
            "enabled": True,
            "reasoning_levels": list(e.reasoning_levels),
            "quality": dict(e.quality),
            "deployment": e.deployment,
            "routing_enabled": 1 if e.routing_enabled else 0,
            "allow_fallback": 1 if e.allow_fallback else 0,
            "cached_input_price": e.cached_input_price_per_mtok,
        }
        for e in config.models.values()
    ]


def model_catalog(platform: Any) -> list[dict[str, Any]]:
    """Mesma política de resolve_model, em forma de lista: DB populado ⇒
    linhas do DB; vazio ⇒ espelho do toml. Consumida pelo seletor do usuário
    (/api/models) para nunca divergir do que o proxy de fato resolve."""
    rows = platform.store.list_models()
    if rows:
        return rows
    return _toml_catalog(platform.config)


def resolve_model(platform: Any, name: Any) -> ModelEntry | None:
    """Nome → ModelEntry. None/""/AUTO resolve para o default habilitado.
    DB populado é a verdade (toml ignorado) e STRICT: nome desconhecido ou
    desabilitado → None (404 no proxy) — nunca re-roteia silenciosamente um
    pedido explícito para o default (o worker percebe o rename). Já o
    espelho toml preserva a SEMÂNTICA LEGADA de config.model (unknown →
    default), então deployments não-semeados não mudam de comportamento."""
    rows = platform.store.list_models()
    if not rows:  # DB vazio ⇒ espelha o toml (config.model já trata default)
        return platform.config.model(name if isinstance(name, str) else None)
    enabled = [r for r in rows if r["enabled"]]
    if not isinstance(name, str) or not name or name == AUTO_MODEL:
        for row in enabled:
            if row["is_default"]:
                return _entry_from_row(platform, row)
        return None
    for row in enabled:
        if row["name"] == name:
            return _entry_from_row(platform, row)
    return None


def model_allowed(plan: dict[str, Any] | None, model_name: str) -> bool:
    """Gate do grupo: flags_json {"models": [...]} restringe o catálogo —
    lista ausente/vazia = todos permitidos. Função compartilhada pelo proxy
    (403 antes da quota) e pelo seletor do usuário (/api/models)."""
    allowed = plan_flags(plan).get("models")
    if isinstance(allowed, list) and allowed:
        return model_name in [str(m) for m in allowed]
    return True


# --- roteador por complexidade -----------------------------------------------


def _message_texts(messages: Any) -> str:
    # Regras fixas do roteador legado sobre a MESMA janela do classificador
    # (select_text: fala corrente + contexto curto em continuações). O prompt de
    # sistema do agente (> 2000 chars, igual em todo turno) e o histórico faziam
    # TODO turno virar "complexo" e ir ao modelo caro.
    return select_text(without_system(messages), 1_000_000)


def route_is_complex(messages: Any) -> bool:
    """Heurística determinística, sem LLM: código (fence, decl, path),
    pedido de análise ou prompt longo (> ~2000 chars) ⇒ modelo complexo."""
    text = _message_texts(messages)
    if not text:
        return False
    if len(text) > _LONG_PROMPT_CHARS:
        return True
    if "```" in text or _CODE_DECL_RE.search(text) or _CODE_PATH_RE.search(text):
        return True
    lowered = text.lower()
    return any(hint in lowered for hint in _COMPLEX_HINTS)


def _route_model_name(platform: Any, requested: Any, messages: Any) -> Any:
    """Nome alvo antes da resolução: explícito real passa direto; ausente/
    auto com roteador ligado escolhe complex×default pelo classificador."""
    name = requested if isinstance(requested, str) and requested else None
    if name is not None and name != AUTO_MODEL:
        return name
    cfg = platform.store.get_router_config()
    if cfg and cfg["complex_enabled"]:
        # Quem decide "complexo?" é o classificador configurado ([routing.
        # classifier]: heurística por padrão, ou o modelo). Os dois modelos
        # continuam sendo os do admin.
        complex_turn = _classify(platform, messages).tier in ("complex", "advanced")
        target = cfg["complex_model"] if complex_turn else cfg["default_model"]
        if target:
            return target
    return name  # None/auto → resolve para o default


# --- estratégias (fase 5) ------------------------------------------------------


def _strategy_name(requested: Any) -> str | None:
    """"strategy:x" → "x" (normalizado; local_only é alias de local); None
    quando o pedido não é estratégia."""
    if isinstance(requested, str) and requested.startswith(STRATEGY_PREFIX):
        return normalize_policy(requested[len(STRATEGY_PREFIX) :])
    return None


def _model_is_local(platform: Any, model_name: str) -> bool:
    """deployment_effective == 'local' com provedor HABILITADO? Sem provedor
    (linha legada) nunca é local — a restrição é opt-in pelo cadastro.
    'private' conta como NÃO local (fail-closed)."""
    for row in platform.store.list_models():
        if row["name"] == model_name:
            provider_id = row.get("provider_id")
            if not provider_id:
                return False
            provider = platform.store.get_provider(str(provider_id))
            return bool(
                provider
                and provider["enabled"]
                and deployment_effective(row.get("deployment"), bool(provider["local"]))
                == "local"
            )
    return False


def _strategy_unconfigured(sname: str, reason: str) -> JSONResponse:
    """Config quebrada é visível (503), nunca degrada silenciosamente — e na
    estratégia local isso é restrição de privacidade, não preferência."""
    return _err(
        503,
        f"strategy '{sname}' is not usable: {reason}",
        "strategy_unconfigured",
        detail={"strategy": sname},
    )


class _Resolved(NamedTuple):
    """Resultado da resolução do turno: modelo, fallback elegível, rótulo de
    estratégia para o usage e erro pronto (exatamente um de entry/erro)."""

    entry: ModelEntry | None
    fallback: ModelEntry | None
    strategy: str
    error: JSONResponse | None
    # Origem da decisão (header X-Nexus-Route-Source): "classified" = escolha
    # automática (auto/ausente/policy sem modelo fixado — o único caso com
    # afinidade de sessão); "pinned" = estratégia com modelo fixado;
    # "explicit" = nome lógico. "affinity" é aplicado depois, pelo proxy.
    source: str = "classified"
    # Audit (NAIE 4): ranking que decidiu (ou, no shadow, que SERIA a decisão),
    # policy efetiva e o vencedor "sombra" — nunca afetam a execução.
    ranking: list[Any] | None = None
    policy: str = ""
    shadow_model: str = ""
    shadow_policy: str = ""


class _TurnReq(NamedTuple):
    """Dados do pedido que o ranking de policies usa além das mensagens."""

    reasoning: str | None = None  # nível pedido (header/inference), já normalizado
    max_tokens: Any = None
    # [routing] shadow: as policies que preenchem lacunas só ranqueiam e
    # registram; quem serve é a seleção legada.
    shadow: bool = False


def _row_deployment(store: Any, row: dict[str, Any]) -> str:
    """Implantação efetiva da linha: sem provedor habilitado nunca é local
    (mesma regra fail-closed de _model_is_local)."""
    provider_id = row.get("provider_id")
    provider = store.get_provider(str(provider_id)) if provider_id else None
    if provider is not None and provider["enabled"]:
        return deployment_effective(row.get("deployment"), bool(provider["local"]))
    return "private" if row.get("deployment") == "private" else "cloud"


def _candidates(platform: Any) -> list[Candidate]:
    """Catálogo do DB habilitado, resolvível (provedor ativo) → candidatos do
    ranking. DB vazio ⇒ sem candidatos (o espelho toml segue o caminho legado)."""
    out: list[Candidate] = []
    for row in platform.store.list_models():
        if not row["enabled"]:
            continue
        entry = _entry_from_row(platform, row)
        if entry is not None:
            out.append(Candidate(entry, _row_deployment(platform.store, row)))
    return out


def _classify(platform: Any, messages: Any) -> ClassifierResult:
    """Classifica o turno com o classificador configurado ([routing.classifier]).
    Nunca levanta: ONNX com falha/timeout já devolve o heurístico."""
    return get_runtime(effective_classifier_cfg(platform)).classify(without_system(messages))


def _classifier_version(platform: Any) -> str:
    """Versão do classificador CONFIGURADO (estável entre fallbacks pontuais)."""
    return get_runtime(effective_classifier_cfg(platform)).version


def _classifier_audit(platform: Any, res: ClassifierResult, messages: Any) -> dict[str, Any]:
    """Colunas do audit trail: classificador usado, score/tier desta classificação
    e, no modo sombra, a opinião do ONNX (resolvida só na hora de gravar, para
    dar tempo da thread de fundo terminar)."""
    out: dict[str, Any] = {
        "classifier": res.label,
        "classifier_score": res.score,
        "classifier_tier": res.tier,
    }
    shadow = get_runtime(effective_classifier_cfg(platform)).shadow_result(messages)
    if shadow is not None:
        out["classifier_shadow_tier"], out["classifier_shadow_score"] = shadow
    return out


def _policy_ranking(
    platform: Any,
    plan: Any,
    policy: str,
    messages: Any,
    turn: _TurnReq,
    signal: TurnSignal | None = None,
    needs_vision: bool | None = None,
) -> list[Any]:
    """Ranking do turno sob a policy, com gate de grupo e filtros duros."""
    sig = signal or _classify(platform, messages).signal
    est = TurnEstimate(
        estimate_input_tokens(messages),
        estimate_output_tokens(sig.tier, turn.max_tokens),
        reasoning_allowance(turn.reasoning),
    )
    return rank(
        _candidates(platform),
        policy,
        sig,
        est,
        allowed=lambda name: model_allowed(plan, name),
        needs_vision=_has_image(messages) if needs_vision is None else needs_vision,
        reasoning=turn.reasoning,
    )


def policy_preview(store: Any, sname: str, plan: Any = None) -> list[Any]:
    """Candidatos elegíveis (em ordem de escolha) da policy para um turno
    neutro general/medium — alimenta o modo "policy" do admin/seletor."""
    est = TurnEstimate(1000, estimate_output_tokens("medium"), 0)
    return survivors(
        rank(
            _candidates(SimpleNamespace(store=store)),
            normalize_policy(sname),
            TurnSignal("general", "medium"),
            est,
            allowed=lambda name: model_allowed(plan, name),
        )
    )


def _resolve_unpinned_strategy(
    platform: Any, plan: Any, sname: str, messages: Any, turn: _TurnReq
) -> _Resolved:
    """economy/balanced/performance/local SEM modelo fixado: ranking pela
    policy; vence o primeiro e o próximo (allow_fallback) é o fallback. Sem
    elegível ⇒ 503 strategy_unconfigured — na local, fail-closed (nunca cloud)."""
    ranking = _policy_ranking(platform, plan, sname, messages, turn)
    ok = survivors(ranking)
    if not ok:
        if _has_image(messages) and survivors(
            _policy_ranking(platform, plan, sname, messages, turn, needs_vision=False)
        ):
            return _Resolved(None, None, "", _vision_unavailable())
        reason = (
            "no local model is available"
            if sname == "local"
            else "no eligible model for this policy"
        )
        return _Resolved(None, None, "", _strategy_unconfigured(sname, reason))
    fb = next((s.entry for s in ok[1:] if s.entry.allow_fallback), None)
    policy_pick = _Resolved(ok[0].entry, fb, sname, None, "classified", ranking, sname)
    if turn.shadow and sname != "local":  # local é fail-closed: nunca vira legado
        legacy = _resolve_legacy(platform, plan, AUTO_MODEL, messages)
        if legacy.error is not None:
            return policy_pick if _no_legacy_model(legacy) else legacy
        return legacy._replace(
            strategy=sname,
            ranking=ranking,
            shadow_model=ok[0].entry.name,
            shadow_policy=sname,
        )
    return policy_pick


def _resolve_explicit_strategy(
    platform: Any,
    plan: Any,
    sname: str,
    messages: Any = None,
    turn: _TurnReq = _TurnReq(),
) -> _Resolved:
    """economy/balanced/performance/local: modelo (+ fallback) da linha em
    model_strategies — escolha do admin, sem heurística. Sem modelo fixado na
    linha, a policy ranqueia o catálogo (_resolve_unpinned_strategy).
    Fallback elegível nas mesmas falhas do fluxo normal (transporte/5xx
    pré-primeiro-chunk), gated pelo grupo e, na local, também local."""
    store = platform.store
    row = store.get_strategy(sname)
    target = str(row["model"]) if row and row["model"] else None
    if not target:
        return _resolve_unpinned_strategy(platform, plan, sname, messages, turn)
    entry = resolve_model(platform, target)
    if entry is None:
        # configurada mas o modelo saiu/desabilitou — 503, não degrada
        return _Resolved(
            None,
            None,
            "",
            _strategy_unconfigured(sname, f"model '{target}' is missing or disabled"),
        )
    if not entry.routing_enabled:
        return _Resolved(
            None,
            None,
            "",
            _strategy_unconfigured(sname, f"model '{target}' is excluded from routing"),
        )
    if not model_allowed(plan, entry.name):
        return _Resolved(
            None,
            None,
            "",
            _err(
                403,
                f"model not allowed for this group: {entry.name}",
                "model_not_allowed",
                detail={"model": entry.name, "strategy": sname},
            ),
        )
    if sname == "local" and not _model_is_local(platform, target):
        return _Resolved(
            None,
            None,
            "",
            _strategy_unconfigured(sname, f"model '{target}' is not on a local provider"),
        )
    fb_entry = None
    fb_name = str(row["fallback"]) if row and row["fallback"] else None
    if fb_name and fb_name != target:
        candidate = resolve_model(platform, fb_name)
        if (
            candidate is not None
            and candidate.allow_fallback
            and model_allowed(plan, candidate.name)
            and (sname != "local" or _model_is_local(platform, fb_name))
        ):
            fb_entry = candidate
    return _Resolved(entry, fb_entry, sname, None, "pinned", policy=sname)


_IMAGE_PART_TYPES = IMAGE_PART_TYPES
_IMAGE_TOKENS = IMAGE_TOKENS  # custo fixo estimado por imagem (não mede o base64)
_is_image_part = is_image_part


def _has_image(messages: Any) -> bool:
    if not isinstance(messages, list):
        return False
    for msg in messages:
        content = msg.get("content") if isinstance(msg, dict) else None
        if isinstance(content, list) and any(_is_image_part(p) for p in content):
            return True
    return False


def _vision_unavailable(detail: str = "") -> JSONResponse:
    return _err(
        422,
        "no model with image support is available for this request"
        + (f" ({detail})" if detail else ""),
        "vision_unavailable",
    )


def _pick_vision_model(platform: Any, plan: Any, sname: str) -> ModelEntry | None:
    """Outro modelo habilitado, permitido ao grupo e com visão: o default do
    roteador se tiver visão, senão o primeiro por nome. Na estratégia local o
    substituto também precisa ser local (restrição de privacidade)."""
    cands: list[ModelEntry] = []
    for row in platform.store.list_models():  # já ordenado por nome
        if not row["enabled"] or not row.get("vision"):
            continue
        entry = _entry_from_row(platform, row)
        if entry is None or not entry.routing_enabled or not model_allowed(plan, entry.name):
            continue
        if sname == "local" and not _model_is_local(platform, entry.name):
            continue
        cands.append(entry)
    cfg = platform.store.get_router_config()
    preferred = cfg.get("default_model") if cfg else None
    for entry in cands:
        if entry.name == preferred:
            return entry
    return cands[0] if cands else None


def _resolve_for_turn(
    platform: Any,
    plan: Any,
    requested: Any,
    messages: Any,
    turn: _TurnReq = _TurnReq(),
) -> _Resolved:
    """Resolução + filtro duro de visão: pedido com imagem só roda em modelo
    (e fallback) com vision=1."""
    resolved = _resolve_base(platform, plan, requested, messages, turn)
    if resolved.error is not None or not _has_image(messages):
        return resolved
    entry, fb = resolved.entry, resolved.fallback
    assert entry is not None
    if fb is not None and not fb.vision:
        fb = None  # fallback has no vision support nunca atende pedido com imagem
    if not entry.vision:
        explicit = (
            isinstance(requested, str)
            and bool(requested)
            and requested != AUTO_MODEL
            and _strategy_name(requested) is None
        )
        if explicit:
            return _Resolved(
                None, None, "", _vision_unavailable(f"model '{entry.name}' has no vision support")
            )
        entry = _pick_vision_model(platform, plan, resolved.strategy)
        if entry is None:
            return _Resolved(None, None, "", _vision_unavailable())
        if fb is not None and fb.name == entry.name:
            fb = None
        # o ranking não decidiu esta troca de modelo: sai do audit
        return resolved._replace(entry=entry, fallback=fb, ranking=None)
    return resolved._replace(fallback=fb)


def _routable_alternative(platform: Any, plan: Any) -> ModelEntry | None:
    """Substituto da escolha automática quando o alvo tem routing_enabled=0:
    default do roteador, default do catálogo, depois qualquer habilitado —
    sempre roteável e permitido ao grupo."""
    cfg = platform.store.get_router_config() or {}
    names: list[Any] = [cfg.get("default_model"), cfg.get("complex_model")]
    names += [r["name"] for r in platform.store.list_models() if r["is_default"]]
    names += [r["name"] for r in platform.store.list_models()]
    for name in names:
        if not name:
            continue
        cand = resolve_model(platform, name)
        if cand is not None and cand.routing_enabled and model_allowed(plan, cand.name):
            return cand
    return None


def _legacy_router_active(cfg: Any) -> bool:
    """O admin configurou o roteador (modelo default e/ou complex×default)?
    Intenção explícita do admin vence: as policies só preenchem a lacuna de
    quem NÃO configurou o router_config."""
    return bool(
        cfg
        and (
            cfg["default_model"]
            or (cfg["complex_enabled"] and cfg["complex_model"])
        )
    )


def _resolve_auto_by_tier(
    platform: Any, plan: Any, messages: Any, turn: _TurnReq
) -> _Resolved | None:
    """auto/automatic sem roteador legado: classifica o turno, mapeia tier →
    policy e ranqueia o catálogo. None = nenhum elegível (o chamador segue o
    caminho legado, fail-open). O fallback do router_config (intenção do admin)
    vence o segundo colocado do ranking."""
    signal = _classify(platform, messages).signal
    ranking = _policy_ranking(
        platform, plan, policy_for_tier(signal.tier), messages, turn, signal
    )
    ok = survivors(ranking)
    if not ok:
        return None
    entry = ok[0].entry
    cfg = platform.store.get_router_config()
    fb_name = cfg.get("fallback_model") if cfg else None
    fb = resolve_model(platform, fb_name) if fb_name else None
    if not (
        fb is not None
        and fb.name != entry.name
        and fb.allow_fallback
        and model_allowed(plan, fb.name)
    ):
        fb = next((s.entry for s in ok[1:] if s.entry.allow_fallback), None)
    return _Resolved(
        entry, fb, AUTOMATIC_STRATEGY, None, "classified", ranking, policy_for_tier(signal.tier)
    )


def _resolve_base(
    platform: Any,
    plan: Any,
    requested: Any,
    messages: Any,
    turn: _TurnReq = _TurnReq(),
) -> _Resolved:
    """Pedido do worker → (modelo, fallback elegível, rótulo de estratégia)
    ou erro pronto. Ver semântica completa no docstring do módulo."""
    sname = _strategy_name(requested)
    if sname is not None:
        if sname == AUTOMATIC_STRATEGY:
            requested = AUTO_MODEL  # mesma heurística do "auto"
        elif sname in EXPLICIT_STRATEGIES:
            return _resolve_explicit_strategy(platform, plan, sname, messages, turn)
        else:
            return _Resolved(
                None,
                None,
                "",
                _err(404, f"unknown model: {requested!r}", "unknown_model"),
            )
    policy_pick: _Resolved | None = None
    if not (isinstance(requested, str) and requested and requested != AUTO_MODEL):
        # Escolha automática: o roteador complex×default do admin vence; sem
        # ele (e com catálogo no DB) as policies preenchem a lacuna por tier.
        if not _legacy_router_active(platform.store.get_router_config()):
            policy_pick = _resolve_auto_by_tier(platform, plan, messages, turn)
            if policy_pick is not None and not turn.shadow:
                return policy_pick
    legacy = _resolve_legacy(platform, plan, requested, messages)
    if policy_pick is None:
        return legacy
    # Shadow: o legado serve; a policy só é registrada (shadow_*). Legado sem
    # modelo nenhum (roteador vazio + sem default) = nada a comparar → policy.
    if legacy.error is not None:
        return policy_pick if _no_legacy_model(legacy) else legacy
    return legacy._replace(
        ranking=policy_pick.ranking,
        shadow_model=policy_pick.entry.name if policy_pick.entry else "",
        shadow_policy=policy_pick.policy,
    )


def _no_legacy_model(resolved: _Resolved) -> bool:
    """O legado não tinha modelo nenhum (roteador vazio + sem default)?"""
    err = resolved.error
    return err is not None and err.status_code in (404, 503)


def _resolve_legacy(
    platform: Any, plan: Any, requested: Any, messages: Any
) -> _Resolved:
    """Seleção anterior às policies: roteador complex×default (router_config)
    ou default do catálogo; nome explícito passa direto."""
    name = _route_model_name(platform, requested, messages)
    entry = resolve_model(platform, name)
    if entry is None:
        return _Resolved(
            None, None, "", _err(404, f"unknown model: {name!r}", "unknown_model")
        )
    # Escolha AUTOMÁTICA (auto/ausente/strategy:automatic) nunca cai em modelo
    # com routing_enabled=0 — esse só é alcançável pelo nome lógico explícito.
    explicit_name = (
        isinstance(requested, str) and bool(requested) and requested != AUTO_MODEL
    )
    if not explicit_name and not entry.routing_enabled:
        alt = _routable_alternative(platform, plan)
        if alt is None:
            return _Resolved(
                None,
                None,
                "",
                _err(
                    503,
                    "no model available for automatic routing",
                    "no_routable_model",
                ),
            )
        entry = alt
    # Gate de modelo por grupo: flags_json {"models": [...]} restringe o
    # catálogo — lista ausente/vazia = todos permitidos. Checa ANTES da
    # quota: um modelo negado nunca reserva nem consome.
    if not model_allowed(plan, entry.name):
        return _Resolved(
            None,
            None,
            "",
            _err(
                403,
                f"model not allowed for this group: {entry.name}",
                "model_not_allowed",
                detail={"model": entry.name},
            ),
        )
    # Fallback do roteador (caminho automático/direto): candidato resolvido
    # e permitido para o grupo — um modelo negado nunca executa, nem via
    # retry. Comparação por NOME (o mesmo modelo resolvido de novo não é um
    # fallback real). Estratégias explícitas trazem o fallback DA LINHA.
    fb_entry = None
    cfg = platform.store.get_router_config()
    fb_name = cfg.get("fallback_model") if cfg else None
    candidate = resolve_model(platform, fb_name) if fb_name else None
    if (
        candidate is not None
        and candidate.name != entry.name
        and candidate.allow_fallback
        and model_allowed(plan, candidate.name)
    ):
        fb_entry = candidate
    # Rótulo do usage: "automatic" quando o nome veio do roteador (auto/
    # ausente/strategy:automatic); nome real explícito é escolha direta ("").
    explicit = isinstance(requested, str) and bool(requested) and requested != AUTO_MODEL
    return _Resolved(
        entry,
        fb_entry,
        "" if explicit else AUTOMATIC_STRATEGY,
        None,
        "explicit" if explicit else "classified",
    )


# --- afinidade de sessão (NAIE 3.1) -------------------------------------------


class _AffinityCtx(NamedTuple):
    """O que gravar em session_routing_state depois do desfecho do turno."""

    key: str
    tier: str
    domain: str
    policy: str
    fail_count: int  # contagem ANTERIOR ao turno
    classifier_version: str = ""  # NAIE 5 / RT-026: quem classificou o tier guardado
    reason: str = ""  # por que reaproveitou: tool_loop | same_or_lower_tier ("" = reclassificou)


def _requested_key(requested: Any) -> str:
    """Pedido normalizado = chave da afinidade: "auto" (ausente/auto),
    "strategy:<x>" ou o nome lógico."""
    sname = _strategy_name(requested)
    if sname is not None:
        return f"{STRATEGY_PREFIX}{sname}"
    if isinstance(requested, str) and requested.strip() and requested.strip() != AUTO_MODEL:
        return requested.strip()
    return AUTO_MODEL


def _last_role(messages: Any) -> str | None:
    if isinstance(messages, list):
        for msg in reversed(messages):
            if isinstance(msg, dict):
                role = msg.get("role")
                return role if isinstance(role, str) else None
    return None


def _tier_index(tier: str) -> int:
    return TIERS.index(tier) if tier in TIERS else -1


def _entry_eligible(
    platform: Any,
    plan: Any,
    entry: ModelEntry,
    messages: Any,
    turn: _TurnReq,
    local_only: bool,
) -> bool:
    """Mesmos filtros duros do ranking, aplicados a um modelo já conhecido
    (habilitado/resolvível é checado por quem resolveu o nome)."""
    if not entry.routing_enabled or not model_allowed(plan, entry.name):
        return False
    if _has_image(messages) and not entry.vision:
        return False
    if turn.reasoning in REASONING_LEVELS and not entry.reasoning_levels:
        return False
    if entry.context_window and estimate_input_tokens(messages) > entry.context_window:
        return False
    return not local_only or _model_is_local(platform, entry.name)


def _stored_resolved(
    platform: Any,
    plan: Any,
    state: dict[str, Any],
    messages: Any,
    turn: _TurnReq,
    fresh: _Resolved,
) -> _Resolved | None:
    """Modelo (+ fallback) guardados da sessão, se ainda elegíveis; None = o
    modelo saiu do ar/foi restringido (a afinidade se desfaz)."""
    local_only = fresh.strategy == "local"
    name = str(state["selected_model"])
    entry = resolve_model(platform, name)
    # espelho toml resolve nome desconhecido para o default — não é o mesmo modelo
    if entry is None or entry.name != name:
        return None
    if not _entry_eligible(platform, plan, entry, messages, turn, local_only):
        return None
    fb: ModelEntry | None = None
    fb_name = state.get("fallback_model")
    if fb_name and fb_name != entry.name:
        cand = resolve_model(platform, str(fb_name))
        if (
            cand is not None
            and cand.name == fb_name
            and cand.allow_fallback
            and _entry_eligible(platform, plan, cand, messages, turn, local_only)
        ):
            fb = cand
    if fb is None and fresh.fallback is not None and fresh.fallback.name != entry.name:
        fb = fresh.fallback  # já passou nos filtros da resolução do turno
    return _Resolved(entry, fb, fresh.strategy, None, "affinity")


def _apply_affinity(
    platform: Any,
    plan: Any,
    user_id: str,
    session_id: str,
    key: str,
    messages: Any,
    turn: _TurnReq,
    fresh: _Resolved,
) -> tuple[_Resolved, _AffinityCtx]:
    """Escolha automática dentro de uma sessão: reaproveita o modelo guardado
    (estabilidade + cache de prompt do provedor). Dentro de um loop de
    ferramentas (última mensagem não é do usuário) SEMPRE reaproveita; numa
    mensagem nova só troca se o tier SUBIU (catraca — nunca rebaixa na
    conversa). Linha descartada: 2 falhas seguidas ou modelo inelegível."""
    store = platform.store
    signal = _classify(platform, messages).signal
    cls_version = _classifier_version(platform)
    state = store.get_session_routing(user_id, session_id, key)
    had_row = state is not None
    stored: _Resolved | None = None
    if state is not None and int(state["fail_count"]) >= AFFINITY_FAIL_RESET:
        state = None  # falha repetida: reclassifica do zero
    # RT-026: tier guardado por outro classificador/limiar não vale. Linha
    # legada ('') veio do heurístico, então equivale a heuristic-1.
    if state is not None and (state.get("classifier_version") or HEURISTIC_VERSION) != cls_version:
        state = None
    if state is not None:
        stored = _stored_resolved(platform, plan, state, messages, turn, fresh)
        if stored is None:
            state = None  # modelo guardado não é mais elegível
    if state is None:
        if had_row:
            store.clear_session_routing(user_id, session_id, key)
    else:
        assert stored is not None
        in_tool_loop = _last_role(messages) not in (None, "user")
        if in_tool_loop or _tier_index(signal.tier) <= _tier_index(str(state["tier"])):
            # Modelo e tier ficam (catraca), mas o DOMÍNIO é o do pedido atual: a dica
            # ("código", "texto"…) e a auditoria descrevem esta mensagem, não a primeira
            # da conversa. Em loop de ferramentas o último item é resultado de tool,
            # então vale o domínio guardado.
            ctx = _AffinityCtx(
                key,
                str(state["tier"]),
                str(state["domain"]) if in_tool_loop else signal.domain,
                str(state["effective_policy"]),
                int(state["fail_count"]),
                cls_version,
                "tool_loop" if in_tool_loop else "same_or_lower_tier",
            )
            return stored, ctx
    policy = (
        policy_for_tier(signal.tier) if fresh.strategy == AUTOMATIC_STRATEGY else fresh.strategy
    )
    return fresh, _AffinityCtx(key, signal.tier, signal.domain, policy, 0, cls_version)


def _record_affinity(
    store: Any,
    user_id: str,
    session_id: str,
    ctx: _AffinityCtx,
    resolved: _Resolved,
    effective_reasoning: str,
    outcome: str,
) -> None:
    """Grava o estado após o turno. outcome: "clean" (o primário atendeu de
    primeira → zera), "degraded" (atendeu outra tentativa, ou todas falharam
    → +1) ou "neutral" (erro 4xx do cliente — não diz nada do modelo)."""
    entry = resolved.entry
    assert entry is not None
    fail = {"clean": 0, "degraded": ctx.fail_count + 1}.get(outcome, ctx.fail_count)
    store.upsert_session_routing(
        user_id,
        session_id,
        ctx.key,
        selected_model=entry.name,
        fallback_model=resolved.fallback.name if resolved.fallback else None,
        tier=ctx.tier,
        domain=ctx.domain,
        effective_policy=ctx.policy,
        effective_reasoning=effective_reasoning,
        fail_count=fail,
        classifier_version=ctx.classifier_version,
    )


def _escalation_pool(
    platform: Any, plan: Any, messages: Any, turn: _TurnReq, local_only: bool
) -> list[ModelEntry]:
    """Candidatos da escalation: ranking `performance` (na estratégia local,
    o ranking `local` — só modelos locais). Falha ao ranquear = sem escalation
    (nunca derruba o pedido; na local isso também é fail-closed)."""
    try:
        ranking = _policy_ranking(
            platform, plan, "local" if local_only else "performance", messages, turn
        )
    except Exception:
        _log.warning("escalation ranking failed", exc_info=True)
        return []
    return [s.entry for s in survivors(ranking)]


# --- proxy -------------------------------------------------------------------


def _estimate(request_body: dict[str, Any], entry: ModelEntry) -> tuple[int, int, float]:
    """(est_input_tokens, est_output_tokens, est_usd) — reserva conservadora."""
    est_in = estimate_input_tokens(request_body.get("messages", []))
    est_out = int(request_body.get("max_tokens") or 4096)
    est_usd = (
        est_in / 1e6 * entry.input_price_per_mtok
        + est_out / 1e6 * entry.output_price_per_mtok
    )
    return est_in, est_out, est_usd


def _actual_cost(entry: ModelEntry, input_tokens: int, output_tokens: int) -> float:
    return (
        input_tokens / 1e6 * entry.input_price_per_mtok
        + output_tokens / 1e6 * entry.output_price_per_mtok
    )


def _upstream_headers(entry: ModelEntry, auth: str | None) -> dict[str, str]:
    # auth = chave resolvida (upstream_auth_token): decifrada do provedor,
    # do env legado, ou None — provedor local sem key NÃO envia Authorization.
    return {"Authorization": f"Bearer {auth}"} if auth else {}


def _provider_auth(platform: Any, provider: dict[str, Any]) -> str | None:
    """Auth de um provedor avulso (v2.1): api_key_enc decifrada > api_key_env
    (env var legada) > None. O plaintext existe só na memória do request —
    nunca em disco, log ou erro. Ciphertext ilegível (secret rotacionado) ⇒
    None: o upstream responde 401 visível em vez de erro criptográfico."""
    enc = str(provider.get("api_key_enc") or "")
    if enc:
        try:
            return decrypt_secret(platform.auth._secret, enc)
        except Exception:
            # Só o id vai ao log — nunca chave/ciphertext. Sem isso, secret
            # rotacionado aparece apenas como "chave inválida" (401 upstream).
            _log.warning(
                "provider %s: stored api key could not be decrypted"
                " (gateway secret rotated?) — sending no Authorization",
                provider.get("id"),
            )
            return None
    env_name = str(provider.get("api_key_env") or "")
    return os.environ.get(env_name) if env_name else None


def upstream_auth_token(platform: Any, entry: ModelEntry) -> str | None:
    """Chave do upstream para o modelo resolvido, na ordem v2.1 (§7.5):
    api_key_enc do provedor (decifrada) > api_key_env (env var, legado S1)
    > None (sem Authorization — provedor local sem key). Linha com provedor
    usa APENAS a auth do provedor (ele vence na resolução, como base_url);
    linha legada sem provedor usa o próprio api_key_env — como sempre. O
    plaintext existe só na memória do request — nunca em disco/log/erro."""
    if entry.provider_id:  # carimbado por _entry_from_row na resolução
        provider = platform.store.get_provider(entry.provider_id)
        if provider is not None:
            return _provider_auth(platform, provider)
        # provedor apagado entre a resolução e o envio — cai no env do entry
    # linha legada sem provedor ou espelho toml: env do próprio entry
    env_name = entry.api_key_env
    return os.environ.get(env_name) if env_name else None


@router.post("/v1/chat/completions")
async def chat_completions(request: Request) -> Response:
    started = time.monotonic()
    platform = request.app.state.platform
    handle, auth_error = _instance_handle(request)
    if auth_error is not None:
        return auth_error
    user_id = handle.user_id
    try:
        body = await request.json()
    except Exception:
        return _err(400, "invalid JSON body", "invalid_request_error")

    if not isinstance(body, dict):
        return _err(400, "invalid JSON body", "invalid_request_error")
    # NAIE: nível de raciocínio pedido — header vence o corpo. `inference` é
    # SEMPRE removido do corpo (nunca vaza ao upstream), mesmo ignorado.
    body = dict(body)
    inference = body.pop("inference", None)
    reasoning_req = parse_reasoning(request.headers.get("x-nexus-reasoning"))
    if reasoning_req is None and isinstance(inference, dict):
        reasoning_req = parse_reasoning(inference.get("reasoning"))

    user = platform.store.get_user(user_id)
    plan = platform.store.get_plan(user["plan_id"]) if user else None

    messages = body.get("messages", [])
    turn = _TurnReq(
        reasoning_req,
        body.get("max_tokens"),
        getattr(platform.config, "shadow", False) is True,
    )
    resolved = _resolve_for_turn(platform, plan, body.get("model"), messages, turn)
    if resolved.error is not None:
        return resolved.error
    entry = resolved.entry
    # Sessão de chat que originou o pedido (header setado pelo cliente LLM
    # do core) — limitado em tamanho; ausente ⇒ "" ⇒ usage sem sessão.
    session_id = (request.headers.get("x-nexus-session-id") or "").strip()[:128]
    # Afinidade de sessão (3.1): só na escolha automática e com sessão conhecida.
    affinity: _AffinityCtx | None = None
    # Audit (NAIE 4): o que decidiu/seria decidido, ANTES da afinidade trocar o
    # _Resolved (a afinidade reaproveita o modelo e não roda ranking).
    ranking, policy_label = resolved.ranking, resolved.policy
    shadow_model, shadow_policy = resolved.shadow_model, resolved.shadow_policy
    if session_id and resolved.source == "classified":
        resolved, affinity = _apply_affinity(
            platform,
            plan,
            user_id,
            session_id,
            _requested_key(body.get("model")),
            messages,
            turn,
            resolved,
        )
    route_source = resolved.source
    entry = resolved.entry
    assert entry is not None
    strategy = resolved.strategy
    if route_source == "affinity":
        assert affinity is not None
        policy_label = affinity.policy
        ranking = ranking if shadow_model else None

    est_in, est_out, est_usd = _estimate(body, entry)
    decision: QuotaDecision = platform.quota.check_and_reserve(user_id, plan, est_usd)
    if not decision.allowed:
        return _err(
            402,
            f"quota exceeded ({decision.gate} gate) — resets left: {decision.resets_left}",
            "quota_exceeded",
            detail={"gate": decision.gate, "resets_left": decision.resets_left},
        )

    fb_entry = resolved.fallback

    # Custo real do settle (o MESMO que o usage_event recebe) — o audit o lê
    settled: dict[str, float] = {}

    def _reconcile(used: ModelEntry, input_tokens: int, output_tokens: int) -> None:
        # A reserva é a est do pedido ORIGINAL (mesma reserva, sem double-
        # booking); o custo real usa os preços de quem atendeu. O rótulo de
        # estratégia é o do pedido (o fallback não muda a estratégia) — vai
        # via USAGE_STRATEGY porque o QuotaEngine não sabe de estratégias.
        token = USAGE_STRATEGY.set(strategy)
        # Quem atendeu DE FATO (fallback incluso): upstream_model + provedor.
        # O `model` continua o nome lógico (tracking estável); isto é o
        # rastro "pedido × efetivo" que semeia o audit do NAIE (§0.1).
        up_token = USAGE_UPSTREAM.set((used.upstream_model, used.provider_id))
        sess_token = USAGE_SESSION.set(session_id)
        settled["cost"] = _actual_cost(used, input_tokens, output_tokens)
        try:
            platform.quota.reconcile(
                user_id,
                est_usd,
                settled["cost"],
                model=used.name,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
            )
        finally:
            USAGE_SESSION.reset(sess_token)
            USAGE_UPSTREAM.reset(up_token)
            USAGE_STRATEGY.reset(token)

    def _release() -> None:
        platform.quota.release(user_id, est_usd)

    client: httpx.AsyncClient = platform.upstream_client
    cls_result = _classify(platform, messages)
    signal = cls_result.signal
    tier = signal.tier

    def _est_cost(used: ModelEntry, res: Resolution) -> float:
        # Estimativa informativa do modelo que atendeu (fallback incluso). Sem
        # enforcement aqui — ver cost_estimator.
        return (
            estimate_cost(
                used,
                est_in,
                estimate_output_tokens(tier, body.get("max_tokens")),
                reasoning_allowance(res.effective),
            )
            or 0.0
        )

    def _cost_headers(used: ModelEntry, res: Resolution) -> dict[str, str]:
        return {
            COST_HEADER: f"{_est_cost(used, res):.6f}",
            MODEL_HEADER: used.name,
            UPSTREAM_MODEL_HEADER: used.upstream_model,
        }

    # Escada de tentativas (3.2): primário → retry no mesmo modelo → fallback →
    # escalation. A escalation só existe na escolha AUTOMÁTICA: modelo por nome
    # e estratégia com modelo fixado são escolhas explícitas — trocar de modelo
    # por conta própria quebraria o pin (retry e fallback configurado seguem).
    # O pool só é ranqueado se houver orçamento.
    local_only = strategy == "local"
    max_total = int(getattr(platform.config, "max_total_attempts", DEFAULT_MAX_TOTAL))
    attempts = plan_attempts(
        entry,
        fb_entry,
        _escalation_pool(platform, plan, messages, turn, local_only)
        # shadow: o legado serve — escalation (derivada das policies) fica de fora
        if max_total >= 3 and route_source in ("classified", "affinity") and not shadow_policy
        else [],
        reasoning_req,
        max_total,
        local_only=local_only,
        is_local=lambda e: _model_is_local(platform, e.name),
    )
    if not attempts:  # só ocorre com primário não-local na estratégia local
        _release()
        return _strategy_unconfigured(strategy, "no local model is available")

    def _outcome(att: Attempt, kind: str, status: int | None) -> str:
        # para a afinidade: ver _record_affinity
        if kind == "ok":
            return "clean" if att.kind == PRIMARY else "degraded"
        return "degraded" if retriable_failure(status) else "neutral"

    def _meta(n: int) -> dict[str, str]:
        return {
            ATTEMPTS_HEADER: str(n),
            ROUTE_SOURCE_HEADER: route_source,
            TIER_HEADER: str(affinity.tier if affinity else tier),
            DOMAIN_HEADER: str(affinity.domain if affinity else signal.domain),
        }

    primary_name = entry.name

    def _record(
        status: str, http_status: int | None, used: ModelEntry, res: Resolution, n: int
    ) -> None:
        # Audit trail (NAIE 4): só metadados de roteamento — nunca conteúdo.
        # Nunca derruba nem atrasa o pedido: falha vira warning.
        try:
            platform.store.insert_routing_decision(
                user_id=user_id,
                session_id=session_id or None,
                requested=_requested_key(body.get("model")),
                route_source=route_source,
                strategy=strategy,
                domain=affinity.domain if affinity else signal.domain,
                tier=affinity.tier if affinity else tier,
                policy=policy_label,
                reasoning_requested=reasoning_req or "",
                reasoning_effective=res.effective,
                model=used.name,
                upstream_model=used.upstream_model,
                provider_id=used.provider_id or "",
                fallback_model=fb_entry.name if fb_entry else None,
                attempts=n,
                fallback_used=int(used.name != primary_name),
                candidates_json=_candidates_json(ranking) if ranking else None,
                cost_estimate_usd=_est_cost(used, res),
                cost_actual_usd=settled.get("cost") if status != "error" else None,
                latency_ms=int((time.monotonic() - started) * 1000),
                status=status,
                http_status=http_status,
                shadow_model=shadow_model or None,
                shadow_policy=shadow_policy or None,
                affinity_reason=(
                    affinity.reason if affinity is not None and route_source == "affinity" else None
                ),
                **_classifier_audit(platform, cls_result, messages),
            )
        except Exception:
            _log.warning("routing decision write failed", exc_info=True)

    def _remember(outcome: str, effective: str) -> None:
        if affinity is not None:
            try:
                _record_affinity(
                    platform.store, user_id, session_id, affinity, resolved, effective, outcome
                )
            except Exception:  # afinidade é otimização — nunca derruba o pedido
                _log.warning("session affinity write failed", exc_info=True)

    # Raciocínio resolvido POR TENTATIVA (cada modelo declara níveis próprios;
    # a escalation sobe um nível); `res` guarda a do vencedor para o header.
    def _res_for(att: Attempt) -> Resolution:
        return _attempt_reasoning(
            platform, body, att.entry, att.reasoning_override or reasoning_req
        )

    attempted = 0
    if not body.get("stream"):
        for att in attempts:
            attempted += 1
            entry = att.entry
            res = _res_for(att)
            kind, payload = await _post_once(client, platform, body, entry, res)
            status = payload.status_code if kind == "http" else None
            if kind == "ok" or not retriable_failure(status):
                break
        _remember(_outcome(att, kind, status), res.effective)
        if kind == "transport":
            _release()
            _record("error", 502, entry, res, attempted)
            failure = _err(502, "upstream provider unreachable", "upstream_error")
            failure.headers.update(_meta(attempted))
            return failure
        if kind == "http":
            _release()
            _record("error", status, entry, res, attempted)
            return Response(
                content=payload.content,
                status_code=payload.status_code,
                media_type=payload.headers.get("content-type", "application/json"),
                headers=_meta(attempted),
            )
        data = payload
        usage = data.get("usage") or {}
        in_tok = int(usage.get("prompt_tokens") or est_in)
        out_tok = int(usage.get("completion_tokens") or est_out)
        _reconcile(entry, in_tok, out_tok)
        _record("ok", 200, entry, res, attempted)
        return JSONResponse(
            data,
            status_code=200,
            headers={
                REASONING_HEADER: res.effective,
                **_cost_headers(entry, res),
                **_meta(attempted),
            },
        )

    # --- streaming -----------------------------------------------------
    # O retry só vale enquanto a falha é detectada antes do primeiro chunk
    # chegar ao cliente (send inicial ou status não-200). Depois do 200 o
    # stream segue — erro no meio libera a reserva, sem duplicar chunks.
    for att in attempts:
        attempted += 1
        entry = att.entry
        res = _res_for(att)
        kind, payload = await _open_once(client, platform, body, entry, res)
        status = payload.status_code if kind == "http" else None
        if kind == "ok" or not retriable_failure(status) or att is attempts[-1]:
            break
        if kind == "http":
            await _drain(payload)  # devolve a conexão ao pool antes de retentar
    _remember(_outcome(att, kind, status), res.effective)
    if kind == "transport":
        _release()
        _record("error", 502, entry, res, attempted)
        failure = _err(502, "upstream provider unreachable", "upstream_error")
        failure.headers.update(_meta(attempted))
        return failure
    if kind == "http":
        content = await payload.aread()
        await payload.aclose()
        _release()
        _record("error", status, entry, res, attempted)
        return Response(
            content=content,
            status_code=payload.status_code,
            media_type=payload.headers.get("content-type", "application/json"),
            headers=_meta(attempted),
        )

    async def metered_stream(upstream: httpx.Response) -> AsyncIterator[bytes]:
        buf = b""
        usage: dict[str, Any] | None = None
        completed = False
        upstream_failed = False
        try:
            async for chunk in upstream.aiter_bytes():
                buf += chunk
                if len(buf) > 1_000_000:
                    buf = buf[-262_144:]  # só a cauda interessa (usage vem no fim)
                yield chunk
            completed = True
        except httpx.HTTPError:
            upstream_failed = True  # erro do upstream no meio do stream ≠ abort do cliente
            raise
        finally:
            await upstream.aclose()
            if completed:
                for line in buf.split(b"\n"):
                    line = line.strip()
                    if not line.startswith(b"data:"):
                        continue
                    payload = line[5:].strip()
                    if not payload or payload == b"[DONE]":
                        continue
                    try:
                        obj = json.loads(payload)
                    except Exception:
                        continue
                    if isinstance(obj, dict) and obj.get("usage"):
                        usage = obj["usage"]
                in_tok = int((usage or {}).get("prompt_tokens") or est_in)
                out_tok = int((usage or {}).get("completion_tokens") or est_out)
                _reconcile(entry, in_tok, out_tok)
                _record("ok", 200, entry, res, attempted)
            else:
                _release()
                _record("error" if upstream_failed else "client_abort", 200, entry, res, attempted)

    return StreamingResponse(
        metered_stream(payload),
        status_code=200,
        media_type="text/event-stream",
        headers={
            "cache-control": "no-store",
            REASONING_HEADER: res.effective,
            **_cost_headers(entry, res),
            **_meta(attempted),
        },
    )


def _candidates_json(ranking: list[Any]) -> str | None:
    """Audit do ranking: top-N com score/componentes + descartados com motivo,
    com tamanho limitado (corta componentes e depois descartados). Só
    metadados do catálogo — nada do conteúdo da conversa."""
    ranked = [
        {
            "model": sc.entry.name,
            "score": round(sc.score, 4),
            "components": {k: round(v, 4) for k, v in sc.components.items()},
        }
        for sc in survivors(ranking)[:_CAND_TOP]
    ]
    dropped = [
        {"model": sc.entry.name, "reason": sc.discarded}
        for sc in ranking
        if sc.discarded is not None
    ][:_CAND_DROPPED]
    text = json.dumps({"ranked": ranked, "discarded": dropped}, ensure_ascii=False)
    if len(text) > _CAND_MAX_CHARS:
        for item in ranked:
            item.pop("components", None)
        text = json.dumps({"ranked": ranked, "discarded": dropped}, ensure_ascii=False)
    while len(text) > _CAND_MAX_CHARS and dropped:
        dropped = dropped[: len(dropped) // 2]
        text = json.dumps({"ranked": ranked, "discarded": dropped}, ensure_ascii=False)
    return text


def _attempt_reasoning(
    platform: Any, body: dict[str, Any], entry: ModelEntry, requested: str | None
) -> Resolution:
    """Resolve o raciocínio para UM modelo (provedor local ⇒ enable_thinking)."""
    return resolve_reasoning(
        requested, entry, local=_model_is_local(platform, entry.name), body=body
    )


async def _post_once(
    client: httpx.AsyncClient,
    platform: Any,
    body: dict[str, Any],
    entry: ModelEntry,
    res: Resolution | None = None,
) -> tuple[str, Any]:
    """Uma tentativa não-streaming: ("ok", data) | ("http", Response) |
    ("transport", None). A auth é resolvida POR TENTATIVA — o fallback pode
    pertencer a outro provedor, com outra chave. `res` = raciocínio resolvido
    para ESTA tentativa (patch aplicado ao corpo)."""
    payload = {**body, **(res.payload_patch if res else {}), "model": entry.upstream_model}
    headers = _upstream_headers(entry, upstream_auth_token(platform, entry))
    try:
        resp = await client.post(
            f"{entry.base_url}/chat/completions", json=payload, headers=headers
        )
    except Exception:
        return "transport", None
    if resp.status_code != 200:
        return "http", resp
    return "ok", resp.json()


async def _open_once(
    client: httpx.AsyncClient,
    platform: Any,
    body: dict[str, Any],
    entry: ModelEntry,
    res: Resolution | None = None,
) -> tuple[str, Any]:
    """Abre o stream upstream: ("ok", Response aberto) | ("http", Response) |
    ("transport", None). Auth por tentativa, como em _post_once."""
    req = client.build_request(
        "POST",
        f"{entry.base_url}/chat/completions",
        json={
            **body,
            **(res.payload_patch if res else {}),
            "model": entry.upstream_model,
        },
        headers=_upstream_headers(entry, upstream_auth_token(platform, entry)),
        timeout=httpx.Timeout(connect=10.0, read=None, write=60.0, pool=60.0),
    )
    try:
        upstream = await client.send(req, stream=True)
    except Exception:
        return "transport", None
    if upstream.status_code != 200:
        return "http", upstream
    return "ok", upstream


async def _drain(resp: httpx.Response) -> None:
    """Consome e fecha uma resposta de erro antes de retentar — devolve a
    conexão ao pool em vez de vazar o stream aberto."""
    try:
        await resp.aread()
    except Exception:
        pass
    await resp.aclose()
