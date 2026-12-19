# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Proteção contra loop de chamadas idênticas de tool.

Modelos pequenos (ex.: ``glm-5.3-flash``) às vezes travam repetindo a mesma
chamada com o mesmo resultado dezenas de vezes (observado: 65x
``vault_read inbox/dummy.csv`` em 4 turnos). O único freio era
``DEFAULT_MAX_TOOL_ITERATIONS`` por turno, e cada novo turno recomeçava com o
histórico cheio de pares idênticos, o que reforça a repetição.

Duas camadas:

* :func:`install_repeat_guard` — em runtime, conta chamadas consecutivas com
  mesmo nome, mesmos argumentos **e** mesmo resultado. A partir de
  ``WARN_AT`` anexa um aviso ao resultado; em ``STOP_AT`` devolve um erro e
  **retira as tools do resto do turno** (``specs()`` vazio), o que força o
  modelo a responder em texto — aviso sozinho foi ignorado 4x.
* :func:`fold_repeated_tool_pairs` — no histórico enviado ao modelo, dobra uma
  sequência de pares idênticos num só, com a contagem, para o contexto não
  alimentar o loop.
"""

from __future__ import annotations

import hashlib
import json
import weakref
from typing import Any

from loom.tools import ToolRegistry, ToolResult

from ..context import CURRENT_SESSION_ID
from ..llm.types import ChatMessage, Role

WARN_AT = 3
STOP_AT = 6

# ``notify_user`` em sequência, sem nenhuma outra tool no meio. O texto muda a
# cada chamada, então a checagem de chamadas idênticas nunca pega (observado:
# ~30 turnos de 2 ``notify_user`` paralelos num chat Master, sem a ação real).
STATUS_TOOL = "notify_user"
STATUS_WARN_AT = 4
STATUS_STOP_AT = 6

_STATUS_WARN = (
    "\n\n[system notice] {n} status updates in a row with no other tool. "
    "`notify_user` makes no progress: call the task's real tool now or "
    "reply to the user."
)
_STATUS_STOP = (
    "[status loop] {n} consecutive `notify_user` calls with no real action. "
    "Stop calling tools now: do what you announced in text or explain "
    "to the user what is blocking you."
)

# ``tool_search`` repetido com termos diferentes (observado: ``list_devices`` →
# ``list_devices`` → "devices satellites list computers"). A checagem de chamadas
# idênticas nunca pega, porque a query muda. Conta buscas que não trouxeram tool
# nova (só ``already_advertised`` / vazio / erro) dentro do turno.
SEARCH_TOOL = "tool_search"
SEARCH_WARN_AT = 2
SEARCH_STOP_AT = 3

_SEARCH_WARN = (
    "\n\n[system notice] {n} `tool_search` calls this turn found nothing new. "
    "Tools you already found are callable now: call the tool by name with "
    "real arguments instead of searching again."
)
_SEARCH_STOP = (
    "[search loop] {n} `tool_search` calls in this turn found nothing new. "
    "Stop searching: call a tool you already have, or tell the user what is "
    "missing."
)

_WARN = (
    "\n\n[system notice] This is the {n}th identical call in a row to `{name}` "
    "with the same result. Repeating changes nothing: do the action you "
    "announced (another tool or different arguments) or reply to the user."
)
_STOP = (
    "[call loop] `{name}` was called {n} times in a row with the same "
    "arguments and the same result. Stop calling tools now: explain to the "
    "user what you meant to do and what is blocking you, and ask for guidance."
)


def _canon(args: Any) -> str:
    try:
        return json.dumps(args, sort_keys=True, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return repr(args)


# Campos que mudam a cada execução sem mudar o resultado (``terminal`` devolve
# ``call_id`` novo e ``duration_ms`` diferente a cada chamada): entrando no hash,
# um ``ls`` repetido 32x nunca formava sequência e o guard não disparava.
_VOLATILE_KEYS = frozenset(
    {"call_id", "duration_ms", "elapsed_ms", "elapsed", "request_id", "timestamp", "ts"}
)


def _strip_volatile(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: _strip_volatile(v) for k, v in obj.items() if k not in _VOLATILE_KEYS}
    if isinstance(obj, list):
        return [_strip_volatile(v) for v in obj]
    return obj


def _digest(text: str) -> str:
    try:
        parsed = json.loads(text)
    except (TypeError, ValueError):
        parsed = None
    if isinstance(parsed, (dict, list)):
        text = json.dumps(
            _strip_volatile(parsed), sort_keys=True, ensure_ascii=False, default=str
        )
    return hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()


class _State:
    __slots__ = ("last", "streak", "tripped", "status_streak", "status_seen", "search_misses")

    def __init__(self) -> None:
        self.last: tuple[str, str] | None = None
        self.streak = 0
        self.tripped = False
        self.status_streak = 0
        self.status_seen: set[str] = set()
        self.search_misses = 0


_GUARDS: "weakref.WeakSet[RepeatGuard]" = weakref.WeakSet()
_MAX_SESSIONS = 64


class RepeatGuard:
    """Repetição consecutiva por sessão; uma instância por registry."""

    def __init__(self) -> None:
        self._by_sid: dict[str, _State] = {}
        _GUARDS.add(self)

    def _state(self, sid: str) -> _State:
        st = self._by_sid.get(sid)
        if st is None:
            if len(self._by_sid) >= _MAX_SESSIONS:
                self._by_sid.pop(next(iter(self._by_sid)))
            st = self._by_sid[sid] = _State()
        return st

    def observe(self, sid: str, name: str, args: Any, result_text: str) -> int:
        """Registra uma chamada concluída e devolve o tamanho da sequência."""
        st = self._state(sid)
        key = (name, _canon(args) + "|" + _digest(result_text))
        if key == st.last:
            st.streak += 1
        else:
            st.last, st.streak = key, 1
        if st.streak >= STOP_AT:
            st.tripped = True
        return st.streak

    def observe_status(self, sid: str, name: str) -> int:
        """Conta ``notify_user`` consecutivos; qualquer outra tool zera."""
        st = self._state(sid)
        st.status_streak = st.status_streak + 1 if name == STATUS_TOOL else 0
        if name != STATUS_TOOL:
            st.status_seen.clear()
        if st.status_streak >= STATUS_STOP_AT:
            st.tripped = True
        return st.status_streak

    def observe_search(self, sid: str, result_text: str) -> int:
        """Conta ``tool_search`` sem tool nova no turno; devolve o total."""
        st = self._state(sid)
        try:
            data = json.loads(result_text)
        except (TypeError, ValueError):
            data = None
        fruitful = isinstance(data, dict) and bool(data.get("tools") or data.get("directory"))
        if not fruitful:
            st.search_misses += 1
        # Sem ``tripped``: esvaziar ``specs()`` tiraria também as tools reais que
        # a busca já entregou; aqui só a própria busca passa a falhar.
        return st.search_misses

    def status_is_duplicate(self, sid: str, args: Any) -> bool:
        """True se este texto de ``notify_user`` já saiu na sequência atual.

        Modelos em loop mandam dezenas de "Consultando…" quase iguais; o
        usuário não precisa recebê-los (observado: lote de 20 em paralelo).
        A sequência zera quando outra tool roda (``observe_status``).
        """
        msg = args.get("message") if isinstance(args, dict) else None
        if not isinstance(msg, str):
            return False
        key = msg.strip().lower()
        st = self._state(sid)
        if key in st.status_seen:
            return True
        st.status_seen.add(key)
        return False

    def tripped(self, sid: str) -> bool:
        st = self._by_sid.get(sid)
        return bool(st and st.tripped)

    def reset_turn(self, sid: str) -> None:
        """Novo turno: devolve as tools. A sequência é mantida; se a próxima
        chamada repetir de novo o mesmo resultado, trava outra vez."""
        st = self._by_sid.get(sid)
        if st:
            st.tripped = False
            st.search_misses = 0


def reset_turn(sid: str) -> None:
    """Chamada no início de cada turno (todas as instâncias vivas)."""
    for g in list(_GUARDS):
        g.reset_turn(sid or "")


def _sid() -> str:
    try:
        return CURRENT_SESSION_ID.get() or ""
    except LookupError:
        return ""


def install_repeat_guard(registry: ToolRegistry) -> RepeatGuard:
    """Embrulha ``registry.dispatch`` e ``registry.specs``; devolve o guard.

    Na ``STOP_AT``-ésima repetição a sessão fica **sem tools até o fim do
    turno** (``specs()`` vazio): o modelo só consegue responder em texto, o que
    encerra o turno. Aviso sozinho não bastou (o modelo o ignorou 4x).
    """
    guard = RepeatGuard()
    wrapped = registry.dispatch
    wrapped_specs = registry.specs

    async def dispatch(name: str, args: dict) -> ToolResult:
        # Já travado neste turno: esvaziar ``specs()`` não basta, o modelo
        # re-emite a chamada a partir do histórico e ela seria executada
        # (observado: ``notify_user`` seguiu rodando após o hard-stop).
        if guard.tripped(_sid()):
            stop = _STATUS_STOP if name == STATUS_TOOL else _STOP
            n = STATUS_STOP_AT if name == STATUS_TOOL else STOP_AT
            return ToolResult(text=stop.format(name=name, n=n), is_error=True)
        if name == STATUS_TOOL and guard.status_is_duplicate(_sid(), args):
            # Não reexecuta (nada de notificação repetida ao usuário), mas
            # conta na sequência para o guard continuar chegando ao STOP.
            result = ToolResult(text='{"ok": true, "note": "duplicate status suppressed"}')
        else:
            result = await wrapped(name, args)
        if name == SEARCH_TOOL:
            misses = guard.observe_search(_sid(), result.text or "")
            if misses >= SEARCH_STOP_AT:
                return ToolResult(
                    text=_SEARCH_STOP.format(n=misses), is_error=True, metadata=result.metadata
                )
            if misses >= SEARCH_WARN_AT:
                return ToolResult(
                    text=(result.text or "") + _SEARCH_WARN.format(n=misses),
                    metadata=result.metadata,
                    is_error=result.is_error,
                    content_parts=result.content_parts,
                )
        sn = guard.observe_status(_sid(), name)
        if sn >= STATUS_STOP_AT:
            return ToolResult(
                text=_STATUS_STOP.format(n=sn), is_error=True, metadata=result.metadata
            )
        if sn >= STATUS_WARN_AT:
            return ToolResult(
                text=(result.text or "") + _STATUS_WARN.format(n=sn),
                metadata=result.metadata,
                is_error=result.is_error,
                content_parts=result.content_parts,
            )
        n = guard.observe(_sid(), name, args, result.text or "")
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

    def specs() -> list[Any]:
        return [] if guard.tripped(_sid()) else wrapped_specs()

    registry.dispatch = dispatch  # type: ignore[method-assign]
    registry.specs = specs  # type: ignore[method-assign]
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
                f"\n[call repeated {reps}x with the same result; "
                f"{reps - 1} repetitions omitted from history]"
            )
            out.append(msgs[i])
            out.append(msgs[i + 1].model_copy(update={"content": key[2] + note}))
            changed = True
        else:
            out.extend(msgs[i:j])
        i = j
    return out if changed else msgs
