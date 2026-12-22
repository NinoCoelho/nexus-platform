# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Guard against loops of identical tool calls.

Small models (e.g. ``glm-5.3-flash``) sometimes get stuck repeating the same
call with the same result dozens of times (observed: 65x
``vault_read inbox/dummy.csv`` in 4 turns). The only brake was
``DEFAULT_MAX_TOOL_ITERATIONS`` per turn, and each new turn started over with a
history full of identical pairs, which reinforces the repetition.

Two layers:

* :func:`install_repeat_guard` — at runtime, counts consecutive calls with the
  same name, same arguments **and** same result. From
  ``WARN_AT`` it appends a warning to the result; at ``STOP_AT`` it returns an error and
  **removes the tools for the rest of the turn** (empty ``specs()``), which forces the
  model to answer in text — a warning alone was ignored 4x.
* :func:`fold_repeated_tool_pairs` — in the history sent to the model, folds a
  sequence of identical pairs into one, with the count, so the context doesn't
  feed the loop.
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

# ``notify_user`` in a row, with no other tool in between. The text changes on
# each call, so the identical-call check never catches it (observed:
# ~30 turns of 2 parallel ``notify_user`` in a Master chat, with no real action).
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

# ``tool_search`` repeated with different terms (observed: ``list_devices`` →
# ``list_devices`` → "devices satellites list computers"). The identical-call
# check never catches it, because the query changes. Counts searches that brought no new tool
# (only ``already_advertised`` / empty / error) within the turn.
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


# Fields that change on every execution without changing the result (``terminal`` returns a
# new ``call_id`` and a different ``duration_ms`` on each call): entering the hash,
# a ``ls`` repeated 32x never formed a sequence and the guard didn't fire.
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
    """Consecutive repetition per session; one instance per registry."""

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
        """Record a completed call and return the length of the sequence."""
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
        """Count consecutive ``notify_user`` calls; any other tool resets."""
        st = self._state(sid)
        st.status_streak = st.status_streak + 1 if name == STATUS_TOOL else 0
        if name != STATUS_TOOL:
            st.status_seen.clear()
        if st.status_streak >= STATUS_STOP_AT:
            st.tripped = True
        return st.status_streak

    def observe_search(self, sid: str, result_text: str) -> int:
        """Count ``tool_search`` calls with no new tool in the turn; return the total."""
        st = self._state(sid)
        try:
            data = json.loads(result_text)
        except (TypeError, ValueError):
            data = None
        fruitful = isinstance(data, dict) and bool(data.get("tools") or data.get("directory"))
        if not fruitful:
            st.search_misses += 1
        # Without ``tripped``: emptying ``specs()`` would also remove the real tools that
        # the search already delivered; here only the search itself starts to fail.
        return st.search_misses

    def status_is_duplicate(self, sid: str, args: Any) -> bool:
        """True if this ``notify_user`` text was already sent in the current sequence.

        Looping models send dozens of nearly identical "Checking…"; the
        user doesn't need to receive them (observed: batch of 20 in parallel).
        The sequence resets when another tool runs (``observe_status``).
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
        """New turn: gives the tools back. The sequence is kept; if the next
        call repeats the same result again, it locks up again."""
        st = self._by_sid.get(sid)
        if st:
            st.tripped = False
            st.search_misses = 0


def reset_turn(sid: str) -> None:
    """Called at the start of each turn (all live instances)."""
    for g in list(_GUARDS):
        g.reset_turn(sid or "")
    # Prompt-injection taint/confirmation never carries over to the next turn.
    from platform_core.agent.injection_guard import reset_turn as _reset_taint

    _reset_taint(sid)


def _sid() -> str:
    try:
        return CURRENT_SESSION_ID.get() or ""
    except LookupError:
        return ""


def install_repeat_guard(registry: ToolRegistry) -> RepeatGuard:
    """Wrap ``registry.dispatch`` and ``registry.specs``; return the guard.

    At the ``STOP_AT``-th repetition the session is left **without tools until the end of the
    turn** (empty ``specs()``): the model can only answer in text, which
    ends the turn. A warning alone wasn't enough (the model ignored it 4x).
    """
    guard = RepeatGuard()
    wrapped = registry.dispatch
    wrapped_specs = registry.specs

    async def dispatch(name: str, args: dict) -> ToolResult:
        # Already locked in this turn: emptying ``specs()`` is not enough, the model
        # re-emits the call from the history and it would be executed
        # (observed: ``notify_user`` kept running after the hard-stop).
        if guard.tripped(_sid()):
            stop = _STATUS_STOP if name == STATUS_TOOL else _STOP
            n = STATUS_STOP_AT if name == STATUS_TOOL else STOP_AT
            return ToolResult(text=stop.format(name=name, n=n), is_error=True)
        if name == STATUS_TOOL and guard.status_is_duplicate(_sid(), args):
            # Do not re-execute (no repeated notification to the user), but
            # count it in the sequence so the guard keeps reaching STOP.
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
    """Key of a pair (assistant with 1 call, result) or None."""
    if asst.role != Role.ASSISTANT or len(asst.tool_calls) != 1:
        return None
    if tool.role != Role.TOOL or tool.tool_call_id != asst.tool_calls[0].id:
        return None
    tc = asst.tool_calls[0]
    return (tc.name, _canon(tc.arguments), _text(tool.content))


def fold_repeated_tool_pairs(msgs: list[ChatMessage]) -> list[ChatMessage]:
    """Fold 3+ consecutive identical pairs into one, annotating the count.

    Only folds following pairs without assistant text; the first pair stays
    intact (with its text, if any). Returns the same list if nothing changed.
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
