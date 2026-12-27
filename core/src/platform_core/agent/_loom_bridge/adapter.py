# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""LoomProviderAdapter — wraps a Nexus LLMProvider for loom compatibility."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Callable
from typing import Any

import loom.types as lt
from loom.llm.base import LLMProvider as LoomLLMProvider

from platform_core import turn_note
from platform_core.agent.context import TURN_NOTE
from platform_core.agent.llm import LLMProvider as NexusLLMProvider
from platform_core.agent.llm.types import LLMTransportError, Role

from .message import _loom_to_nexus_message, _nexus_stop_to_loom

log = logging.getLogger(__name__)

# Watchdog for wedged upstream streams: once a stream has yielded at least
# one event, this much total silence (no delta, no thinking, no usage —
# nothing) means the connection is hung, not slow. The CFO incident
# (2026-11-21) sat silent for ~40 minutes on a local server that had
# accepted the request and stopped talking; the pre-first-event window is
# deliberately NOT bounded here — cold model loads and servers that buffer
# reasoning before the first token stay covered by the provider's httpx
# read timeout (600s default).
STREAM_IDLE_TIMEOUT_SECONDS = 180.0


def _watch_idle(
    gen: AsyncIterator[dict[str, Any]], idle_timeout: float
) -> AsyncIterator[dict[str, Any]]:
    """Abort a stream that goes silent mid-flight (see
    ``STREAM_IDLE_TIMEOUT_SECONDS``). Before the first event the provider's
    own read timeout governs; after it, any gap longer than the idle timeout
    raises ``LLMTransportError`` — the same type as the httpx timeout path,
    so the retry machinery treats it identically."""

    async def _inner() -> AsyncIterator[dict[str, Any]]:
        seen = False
        try:
            while True:
                try:
                    if seen:
                        async with asyncio.timeout(idle_timeout):
                            ev = await gen.__anext__()
                    else:
                        ev = await gen.__anext__()
                except TimeoutError as exc:
                    if not seen:
                        raise
                    raise LLMTransportError(
                        f"stream idle for {idle_timeout:.0f}s "
                        "after last event — upstream hung",
                    ) from exc
                except StopAsyncIteration:
                    return
                seen = True
                yield ev
        finally:
            await gen.aclose()

    return _inner()


def with_turn_note(messages: list[lt.ChatMessage]) -> list[lt.ChatMessage]:
    """The messages to send: a copy with the per-call note at the end of the conversation."""
    note = TURN_NOTE.get("")
    out, attached = turn_note.attach(messages, note)
    if not attached and out and out[0].role == lt.Role.SYSTEM:
        out[0] = out[0].model_copy(update={"content": f"{out[0].content}\n\n{note.strip()}"})
    return out


class _ToolStreamState:
    """Per-stream tool-call bookkeeping: raw deltas in, validated loom events out."""

    def __init__(self) -> None:
        self.parts: dict[int, dict[str, Any]] = {}
        self.idx_to_id: dict[int, str] = {}

    def _index_of(self, tc_id: str) -> int | None:
        for i, tid in self.idx_to_id.items():
            if tid == tc_id:
                return i
        return None

    def start(self, ev: dict[str, Any]) -> lt.ToolCallDeltaEvent:
        tc_id = ev.get("id", "")
        tc_name = ev.get("name", "")
        idx = len(self.parts)
        self.idx_to_id[idx] = tc_id
        self.parts[idx] = {"name": tc_name, "args": ""}
        return lt.ToolCallDeltaEvent(index=idx, id=tc_id, name=tc_name, arguments_delta=None)

    def delta(self, ev: dict[str, Any]) -> None:
        args_delta = ev.get("args_delta", "")
        # Providers that include the id on every delta match directly,
        # otherwise fall back to the last-open tool part.
        idx = self._index_of(ev.get("id", ""))
        if idx is None and self.parts:
            idx = max(self.parts.keys())
        if idx is not None and args_delta:
            self.parts[idx]["args"] += args_delta

    def finish_events(self, ev: dict[str, Any]) -> list[lt.StreamEvent]:
        """Events for a provider ``finish``: validated tool calls, usage, stop.

        By NOT forwarding raw streaming deltas, loom's accumulation buffer is
        empty — so the complete validated args are emitted here without
        duplication.
        """
        out: list[lt.StreamEvent] = []
        finish_ids: set[str] = set()
        for tc_dict in ev.get("tool_calls") or []:
            tc_id = tc_dict.get("id", f"tc_{len(self.parts)}")
            finish_ids.add(tc_id)
            tc_name = tc_dict.get("name", "")
            tc_args = tc_dict.get("arguments", {})
            args_str = json.dumps(tc_args) if isinstance(tc_args, dict) else str(tc_args)
            idx = self._index_of(tc_id)
            if idx is None:
                idx = len(self.parts)
                self.idx_to_id[idx] = tc_id
                out.append(
                    lt.ToolCallDeltaEvent(index=idx, id=tc_id, name=tc_name, arguments_delta=None)
                )
                self.parts[idx] = {"name": tc_name, "args": args_str}
            out.append(
                lt.ToolCallDeltaEvent(index=idx, id=tc_id, name=None, arguments_delta=args_str)
            )
        # Tool calls streamed as deltas but absent from the finish event —
        # validate raw accumulated args.
        for idx, parts in self.parts.items():
            tc_id = self.idx_to_id.get(idx, f"tc_{idx}")
            if tc_id not in finish_ids:
                raw = parts["args"]
                try:
                    json.loads(raw)
                    validated = raw
                except json.JSONDecodeError:
                    validated = "{}"
                out.append(
                    lt.ToolCallDeltaEvent(index=idx, id=tc_id, name=None, arguments_delta=validated)
                )

        usage_dict = ev.get("usage") or {}
        out.append(
            lt.UsageEvent(
                usage=lt.Usage(
                    input_tokens=int(usage_dict.get("input_tokens") or 0),
                    output_tokens=int(usage_dict.get("output_tokens") or 0),
                    cache_read_tokens=int(usage_dict.get("cache_read_tokens") or 0),
                    cache_write_tokens=int(usage_dict.get("cache_write_tokens") or 0),
                )
            )
        )
        try:
            loom_stop = lt.StopReason(ev.get("finish_reason", "stop"))
        except ValueError:
            loom_stop = lt.StopReason.UNKNOWN
        out.append(lt.StopEvent(stop_reason=loom_stop))
        return out


class LoomProviderAdapter(LoomLLMProvider):
    """Wraps a Nexus LLMProvider to satisfy loom.llm.base.LLMProvider.

    Translates:
    - inbound loom ChatMessages → Nexus ChatMessages (str args → dict args)
    - outbound Nexus ChatResponse (flat, dict args) → loom ChatResponse (wrapped, str args)
    - streaming: loom expects Pydantic StreamEvent objects; Nexus streams dicts.
      We translate the Nexus dict stream into loom Pydantic events.
    """

    def __init__(
        self,
        provider: NexusLLMProvider,
        *,
        provider_registry: Any | None = None,
        default_model: str | None = None,
        max_tokens_for: Callable[[str | None], int] | None = None,
        stream_idle_timeout: float = STREAM_IDLE_TIMEOUT_SECONDS,
    ) -> None:
        self._nexus = provider
        self._registry = provider_registry
        self._default_model = default_model
        self._max_tokens_for = max_tokens_for
        self._stream_idle_timeout = float(stream_idle_timeout)
        self._thinking_sink: Callable[[str], None] | None = None
        self._last_reasoning_content: str | None = None
        # Ordered list of reasoning_content strings, one per assistant message
        # in conversation order. Positional lookup replaces the old
        # fingerprint-based dict to eliminate fragile content matching that
        # caused DeepSeek 400 errors when reasoning_content was lost.
        self._reasoning_content_list: list[str] = []

    def _resolve(self, model_id: str | None) -> tuple[NexusLLMProvider, str | None]:
        """Map a Nexus model id like ``zai/glm-4.6`` to (provider, upstream_name).

        Falls back to ``self._nexus`` (the agent's default provider) when
        the registry doesn't know the id — so a typo in the model picker
        doesn't immediately crash the turn. We log loudly when that
        happens because routing a slash-prefixed Nexus id to a raw
        upstream provider almost always returns nothing useful (the
        upstream rejects the unknown model name, and depending on the
        provider may answer 200-with-empty-content rather than 404).
        """
        resolved = model_id or self._default_model
        if self._registry and resolved:
            try:
                return self._registry.get_for_model(resolved)
            except KeyError as exc:
                # Catalog-style id with no [[models]] mapping: if the
                # prefix names a registered provider, the suffix is the
                # upstream model name — route there instead of sending
                # the qualified id upstream (which the API rejects).
                provider_name, sep, bare = resolved.partition("/")
                if sep and bare:
                    try:
                        return self._registry.get_for_provider_model(provider_name, bare)
                    except KeyError:
                        pass
                known = []
                try:
                    known = list(self._registry.available_model_ids())[:10]
                except Exception:  # noqa: BLE001
                    pass
                log.warning(
                    "LoomAdapter: model %r not in registry (%s) — falling back "
                    "to default provider with the same id, which usually means "
                    "the upstream returns nothing. Known ids (first 10): %s",
                    resolved, exc, known,
                )
        if not resolved:
            resolved = getattr(self._nexus, "_model", None) or None
        return self._nexus, resolved

    def _restore_reasoning(self, loom_msgs: list[lt.ChatMessage]) -> list:
        from platform_core.agent.llm import ChatMessage as NexusChatMessage
        nexus_messages = [_loom_to_nexus_message(m) for m in loom_msgs]
        rc_list = self._reasoning_content_list
        if not rc_list:
            has_attr = any(getattr(m, '_reasoning_content', None) for m in loom_msgs)
            if not has_attr:
                return nexus_messages
        out: list[NexusChatMessage] = []
        _asst_idx = 0
        for loom_m, nexus_m in zip(loom_msgs, nexus_messages):
            rc = getattr(loom_m, '_reasoning_content', None)
            if rc:
                out.append(nexus_m.model_copy(
                    update={"reasoning_content": rc}
                ))
            elif nexus_m.role == Role.ASSISTANT and _asst_idx < len(rc_list):
                out.append(nexus_m.model_copy(
                    update={"reasoning_content": rc_list[_asst_idx]}
                ))
            else:
                out.append(nexus_m)
            if nexus_m.role == Role.ASSISTANT:
                _asst_idx += 1
        return out

    async def chat(
        self,
        messages: list[lt.ChatMessage],
        *,
        tools: list[lt.ToolSpec] | None = None,
        model: str | None = None,
    ) -> lt.ChatResponse:
        nexus_messages = self._restore_reasoning(with_turn_note(messages))
        provider, upstream = self._resolve(model)
        max_toks = self._max_tokens_for(model) if self._max_tokens_for else 0
        log.warning(
            "LoomAdapter.chat → provider=%s upstream=%s msgs=%d tools=%d max_toks=%s",
            type(provider).__name__, upstream, len(nexus_messages),
            len(tools or []), max_toks or None,
        )
        nexus_resp = await provider.chat(
            nexus_messages, tools=tools, model=upstream,
            max_tokens=max_toks or None,
        )

        # Build a loom ChatMessage from the flat Nexus response
        loom_tcs: list[lt.ToolCall] | None = None
        if nexus_resp.tool_calls:
            loom_tcs = [
                lt.ToolCall(id=tc.id, name=tc.name, arguments=json.dumps(tc.arguments))
                for tc in nexus_resp.tool_calls
            ]
        loom_msg = lt.ChatMessage(
            role=lt.Role.ASSISTANT,
            content=nexus_resp.content,
            tool_calls=loom_tcs,
        )
        return lt.ChatResponse(
            message=loom_msg,
            usage=nexus_resp.usage,
            stop_reason=_nexus_stop_to_loom(nexus_resp.stop_reason),
            model=model or "",
        )

    async def chat_stream(
        self,
        messages: list[lt.ChatMessage],
        *,
        tools: list[lt.ToolSpec] | None = None,
        model: str | None = None,
    ) -> AsyncIterator[lt.StreamEvent]:
        nexus_messages = self._restore_reasoning(with_turn_note(messages))
        tr = _ToolStreamState()
        self._last_reasoning_content = None
        accumulated_reasoning: list[str] = []

        provider, upstream = self._resolve(model)
        max_toks = self._max_tokens_for(model) if self._max_tokens_for else 0
        log.warning(
            "LoomAdapter.chat_stream → provider=%s upstream=%s msgs=%d tools=%d",
            type(provider).__name__, upstream, len(nexus_messages), len(tools or []),
        )
        provider_event_count = 0

        async for ev in _watch_idle(
            provider.chat_stream(
                nexus_messages, tools=tools, model=upstream,
                max_tokens=max_toks or None,
            ),
            self._stream_idle_timeout,
        ):
            provider_event_count += 1
            etype = ev.get("type")
            # First handful of events get logged so we can prove the
            # upstream stream actually yields. Beyond that we'd flood
            # the log with delta events; the count is preserved for the
            # post-loop trace below.
            if provider_event_count <= 3:
                log.warning(
                    "LoomAdapter: provider event #%d type=%s",
                    provider_event_count, etype,
                )

            if etype == "thinking_delta":
                self._on_thinking_delta(ev, accumulated_reasoning)
            elif etype == "delta":
                yield lt.ContentDeltaEvent(delta=ev.get("text", ""))
            elif etype == "tool_call_start":
                yield tr.start(ev)
            elif etype == "tool_call_delta":
                tr.delta(ev)
            elif etype == "tool_call_end":
                pass  # loom assembles from deltas; no explicit end event in loom
            elif etype == "finish":
                for out in tr.finish_events(ev):
                    yield out
                self._capture_reasoning(ev, accumulated_reasoning)

        # Post-iteration summary — fires whether the provider yielded
        # one event or zero. A zero-event stream means the upstream
        # provider returned 200 with no SSE frames at all, which for
        # Anthropic OAuth tokens usually means the token shape was
        # accepted at TLS but rejected at handshake time silently.
        log.warning(
            "LoomAdapter.chat_stream: provider yielded %d events total",
            provider_event_count,
        )

    def _on_thinking_delta(self, ev: dict[str, Any], accumulated: list[str]) -> None:
        piece = ev.get("text", "")
        if piece:
            accumulated.append(piece)
        sink = self._thinking_sink
        if sink is not None:
            try:
                sink(piece)
            except Exception:
                pass

    def _capture_reasoning(self, ev: dict[str, Any], accumulated: list[str]) -> None:
        """Self-register reasoning_content for this iteration.

        Prefer the finish event's value (accumulated by the provider); fall
        back to our own accumulation from thinking_delta events. Positional
        lookup means we just append — no fragile fingerprint matching.
        """
        rc = ev.get("reasoning_content")
        if rc:
            self._last_reasoning_content = rc
        elif accumulated:
            self._last_reasoning_content = "".join(accumulated)
        accumulated.clear()
        if self._last_reasoning_content:
            self._reasoning_content_list.append(self._last_reasoning_content)

    async def aclose(self) -> None:
        await self._nexus.aclose()
