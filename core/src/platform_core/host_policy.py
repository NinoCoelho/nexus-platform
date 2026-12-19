# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Política do host (gateway) lida pelo worker: permissões do grupo e config global.

O gateway grava, no mesmo arquivo de estado vivo das capabilities
(``NEXUS_PLATFORM_CAPABILITY_STATE``), duas seções extras:

* ``features`` — permissões do grupo do usuário (``can_voice``,
  ``can_yolo_session``, ``can_yolo_jobs``…). Chave ausente = o host não opinou.
* ``global`` — config de infraestrutura definida pelo admin (``voice``), que
  sobrepõe o que o usuário tenha no próprio ``config.toml``.

Sem o arquivo (core standalone / testes) nada é restrito nem sobreposto.
O arquivo é re-lido quando mtime/tamanho mudam, então mudar o grupo vale no
próximo turno, sem respawn.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

CAPABILITY_STATE_ENV = "NEXUS_PLATFORM_CAPABILITY_STATE"

_cache: tuple[str, int, int, dict[str, Any]] | None = None


def _state() -> dict[str, Any]:
    global _cache
    raw = os.environ.get(CAPABILITY_STATE_ENV)
    if not raw:
        return {}
    path = Path(raw)
    try:
        st = path.stat()
    except OSError:
        _cache = None
        return {}
    key = (str(path), st.st_mtime_ns, st.st_size)
    if _cache is not None and _cache[:3] == key:
        return _cache[3]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    _cache = (*key, data)
    return data


def feature_allowed(key: str) -> bool:
    """O grupo permite ``key``? Sem opinião do host → permitido (standalone)."""
    features = _state().get("features")
    if not isinstance(features, dict) or key not in features:
        return True
    return bool(features[key])


def features() -> dict[str, bool]:
    """Snapshot das permissões que o host declarou (para a UI)."""
    raw = _state().get("features")
    if not isinstance(raw, dict):
        return {}
    return {str(k): bool(v) for k, v in raw.items()}


def global_section(name: str) -> dict[str, Any] | None:
    """Config global do admin para ``name`` (ex.: ``voice``), ou ``None``."""
    section = _state().get("global")
    if not isinstance(section, dict):
        return None
    value = section.get(name)
    return value if isinstance(value, dict) and value else None


def managed() -> bool:
    """Há um gateway governando este worker (estado vivo presente)?"""
    return bool(os.environ.get(CAPABILITY_STATE_ENV)) and bool(_state())


# Ramos de /api/config que são infraestrutura da organização: com gateway, o
# usuário não os grava (provedores/modelos vêm do catálogo do admin).
ADMIN_ONLY_CONFIG_BRANCHES = ("providers", "models", "delegate", "browser")

# Limites do agente que o admin pode fixar (temperature segue pessoal).
AGENT_LIMIT_KEYS = (
    "max_iterations",
    "max_iterations_scheduled",
    "card_max_iterations",
    "card_max_retries",
    "auto_compact_threshold_pct",
    "auto_continue_max",
    "length_retry_max",
    "empty_retry_max",
    "prompt_cache",
    "history_recall",
)


# Voz é só do admin quando há gateway: estas chaves nunca vêm do config.toml do
# usuário; sem valor do admin vale o padrão do sistema (config_schema).
VOICE_ADMIN_KEYS: dict[str, tuple[str, ...]] = {
    "transcription": ("mode", "model", "language", "device", "compute_type"),
    "tts": ("enabled", "ack_enabled"),
}


def voice_overrides(section: str, defaults: dict[str, Any]) -> dict[str, Any]:
    """Valores de voz impostos ao usuário: padrão do sistema + o que o admin definiu.

    ``defaults`` são os valores de fábrica do ramo (``Model().model_dump()``).
    Fora de um gateway (standalone) devolve ``{}`` — o usuário segue livre.
    """
    if not managed():
        return {}
    admin = (global_section("voice") or {}).get(section)
    admin = admin if isinstance(admin, dict) else {}
    keys = VOICE_ADMIN_KEYS.get(section, ())
    out = {k: defaults[k] for k in keys if k in defaults}
    out.update({k: v for k, v in admin.items() if k != "remote"})
    return out
