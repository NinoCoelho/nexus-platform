# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Estimador de custo pré-execução (NAIE fase 2) — funções puras.

Entrada estimada por chars/4 (imagem = custo fixo, o base64 não entra na
medição), saída estimada pelo tier do turno limitado por max_tokens, e uma
folga de tokens de raciocínio por nível. O custo é em USD e usa os preços por
milhão de tokens do cadastro; preço 0 significa gratuito (modelo local), o
preço de input em cache é ignorado de propósito (o estimador é conservador:
trata todo input como não-cacheado).

Usos: ranking de policies (custo normalizado entre candidatos) e o header
informativo X-Nexus-Cost-Estimate da resposta.

Fora de escopo nesta fase: guard/orçamento por request. A aplicação de
limites (budget guard) depende da tabela de auditoria e entra nas fases 3/4;
aqui o valor é só informativo e para ranking — a reserva de quota do proxy
segue calculada como sempre (max_tokens ou 4096)."""

from __future__ import annotations

import json
import math
from typing import Any, NamedTuple

IMAGE_PART_TYPES = ("image_url", "input_image")
IMAGE_TOKENS = 1000  # custo fixo estimado por imagem (não mede o base64)

# Saída típica por tier (tokens); max_tokens do pedido limita por cima.
_OUTPUT_BY_TIER = {"simple": 256, "medium": 1024, "complex": 2048, "advanced": 4096}

# Folga de raciocínio por nível pedido/efetivo; off/auto/desconhecido = 0
# (auto deixa o padrão do modelo, que não conseguimos prever).
_REASONING_ALLOWANCE = {"low": 512, "medium": 2048, "high": 8192, "max": 16384}


class TurnEstimate(NamedTuple):
    """Tokens estimados do turno (reasoning é cobrado como saída)."""

    input_tokens: int
    output_tokens: int
    reasoning_tokens: int = 0


def is_image_part(piece: Any) -> bool:
    return isinstance(piece, dict) and piece.get("type") in IMAGE_PART_TYPES


def estimate_input_tokens(messages: Any) -> int:
    """chars/4 do JSON das mensagens (sem as imagens) + custo fixo por imagem.
    Mínimo 1."""
    images = 0
    if isinstance(messages, list):
        stripped = []
        for msg in messages:
            content = msg.get("content") if isinstance(msg, dict) else None
            if isinstance(content, list) and any(is_image_part(p) for p in content):
                kept = [p for p in content if not is_image_part(p)]
                images += len(content) - len(kept)
                msg = {**msg, "content": kept}
            stripped.append(msg)
        messages = stripped
    return max(1, math.ceil(len(json.dumps(messages, default=str)) / 4) + images * IMAGE_TOKENS)


def estimate_output_tokens(tier: str, max_tokens: Any = None) -> int:
    """Saída esperada do tier, limitada por max_tokens quando válido (>0)."""
    base = _OUTPUT_BY_TIER.get(tier, _OUTPUT_BY_TIER["medium"])
    if isinstance(max_tokens, int) and not isinstance(max_tokens, bool) and max_tokens > 0:
        return min(base, max_tokens)
    return base


def reasoning_allowance(level: str | None) -> int:
    """Tokens de raciocínio presumidos para o nível (off/auto/None/desconhecido = 0)."""
    return _REASONING_ALLOWANCE.get(level or "", 0)


def estimate_cost(
    entry: Any, in_tokens: int, out_tokens: int, reasoning_tokens: int = 0
) -> float | None:
    """USD estimado. Preço 0 = gratuito; None só se o cadastro não expõe preço
    (objeto sem os atributos) — nunca para modelo normal."""
    in_price = getattr(entry, "input_price_per_mtok", None)
    out_price = getattr(entry, "output_price_per_mtok", None)
    if in_price is None or out_price is None:
        return None
    return (
        in_tokens / 1e6 * float(in_price)
        + (out_tokens + reasoning_tokens) / 1e6 * float(out_price)
    )
