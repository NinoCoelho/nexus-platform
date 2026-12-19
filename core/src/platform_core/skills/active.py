# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Skill ativa da sessão — insumo do destino do ``terminal`` (``runs_on``).

``skill_view`` registra aqui o ``runs_on`` da skill que o agente acabou de
abrir; o proxy do bridge (worker) lê e manda ao gateway no CORPO do dispatch
(nunca em ``args``, que o modelo controla). "Ativa" = a última skill aberta na
sessão. Em memória, limitado: perder o estado só faz o gateway voltar a
perguntar (lado seguro).
"""

from __future__ import annotations

from collections import OrderedDict

_MAX_SESSIONS = 256
_active: OrderedDict[str, str] = OrderedDict()


def note(session_id: str, runs_on: str) -> None:
    if not session_id:
        return
    _active[session_id] = runs_on
    _active.move_to_end(session_id)
    while len(_active) > _MAX_SESSIONS:
        _active.popitem(last=False)


def runs_on(session_id: str) -> str | None:
    return _active.get(session_id) if session_id else None


def clear(session_id: str) -> None:
    _active.pop(session_id, None)
