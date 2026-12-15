"""Proteção contra loop de chamadas idênticas de tool.

Modelos pequenos (ex.: ``glm-5.3-flash``) às vezes travam repetindo a mesma
chamada com o mesmo resultado dezenas de vezes (observado: 65x
``vault_read inbox/dummy.csv`` em 4 turnos). O único freio era
``DEFAULT_MAX_TOOL_ITERATIONS`` por turno, e cada novo turno recomeçava com o
histórico cheio de pares idênticos, o que reforça a repetição.

Duas camadas:

* :func:`install_repeat_guard` — em runtime, conta chamadas consecutivas com
  mesmo nome, mesmos argumentos **e** mesmo resultado. A partir de
  ``WARN_AT`` anexa um aviso ao resultado; a partir de ``STOP_AT`` devolve um
  erro mandando parar de chamar tools e responder ao usuário.
* :func:`fold_repeated_tool_pairs` — no histórico enviado ao modelo, dobra uma
  sequência de pares idênticos num só, com a contagem, para o contexto não
  alimentar o loop.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from loom.tools import ToolRegistry, ToolResult

from ..llm.types import ChatMessage, Role

WARN_AT = 3
STOP_AT = 6

_WARN = (
    "\n\n[aviso do sistema] Esta é a {n}ª chamada idêntica seguida a `{name}` "
    "com o mesmo resultado. Repetir não muda nada: faça a ação que você "
    "anunciou (outra tool ou outros argumentos) ou responda ao usuário."
)
_STOP = (
    "[loop de chamadas] `{name}` foi chamada {n} vezes seguidas com os mesmos "
    "argumentos e o mesmo resultado. Pare de chamar tools agora: explique ao "
    "usuário o que você pretendia fazer e o que está impedindo, e peça orientação."
)


def _canon(args: Any) -> str:
    try:
        return json.dumps(args, sort_keys=True, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return repr(args)


def _digest(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()


class RepeatGuard:
    """Estado de repetição consecutiva; uma instância por registry."""

    def __init__(self) -> None:
        self._last: tuple[str, str] | None = None
        self.streak = 0

    def observe(self, name: str, args: Any, result_text: str) -> int:
        """Registra uma chamada concluída e devolve o tamanho da sequência."""
        key = (name, _canon(args) + "|" + _digest(result_text))
        if key == self._last:
            self.streak += 1
        else:
            self._last = key
            self.streak = 1
        return self.streak


def install_repeat_guard(registry: ToolRegistry) -> RepeatGuard:
    """Embrulha ``registry.dispatch``; devolve o guard (útil em testes)."""
    guard = RepeatGuard()
    wrapped = registry.dispatch

    async def dispatch(name: str, args: dict) -> ToolResult:
        result = await wrapped(name, args)
        n = guard.observe(name, args, result.text or "")
        if n >= STOP_AT:
            return ToolResult(
                text=_STOP.format(name=name, n=n), is_error=True, metadata=result.metadata
            )
        if n >= WARN_AT:
            return ToolResult(
                text=(result.text or "") + _WARN.format(name=name, n=n),
                metadata=result.metadata,
                is_error=result.is_error,
                content_parts=result.content_parts,
            )
        return result

    registry.dispatch = dispatch  # type: ignore[method-assign]
    return guard


def _text(content: Any) -> str:
    return content if isinstance(content, str) else ""


def _unit_key(asst: ChatMessage, tool: ChatMessage) -> tuple[str, str, str] | None:
    """Chave de um par (assistant com 1 chamada, resultado) ou None."""
    if asst.role != Role.ASSISTANT or len(asst.tool_calls) != 1:
        return None
    if tool.role != Role.TOOL or tool.tool_call_id != asst.tool_calls[0].id:
        return None
    tc = asst.tool_calls[0]
    return (tc.name, _canon(tc.arguments), _text(tool.content))


def fold_repeated_tool_pairs(msgs: list[ChatMessage]) -> list[ChatMessage]:
    """Dobra 3+ pares idênticos consecutivos num só, anotando a contagem.

    Só dobra pares seguintes sem texto do assistente; o primeiro par fica
    intacto (com seu texto, se houver). Devolve a própria lista se nada mudou.
    """
    out: list[ChatMessage] = []
    i, n, changed = 0, len(msgs), False
    while i < n:
        key = _unit_key(msgs[i], msgs[i + 1]) if i + 1 < n else None
        if key is None:
            out.append(msgs[i])
            i += 1
            continue
        j = i + 2
        while (
            j + 1 < n
            and not _text(msgs[j].content).strip()
            and _unit_key(msgs[j], msgs[j + 1]) == key
        ):
            j += 2
        reps = (j - i) // 2
        if reps >= WARN_AT:
            note = (
                f"\n[chamada repetida {reps}x com o mesmo resultado; "
                f"{reps - 1} repetições omitidas do histórico]"
            )
            out.append(msgs[i])
            out.append(msgs[i + 1].model_copy(update={"content": key[2] + note}))
            changed = True
        else:
            out.extend(msgs[i:j])
        i = j
    return out if changed else msgs
