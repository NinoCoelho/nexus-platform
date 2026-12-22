# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""VoiceSession: policy layer between a transport and a ``VoiceBackend``.

- refuses to start when the group lacks ``can_voice``;
- routes backend ``tool_call`` events through the tool dispatcher (which carries the
  per-turn allowlist guard) and feeds the result back;
- forwards every other event to the transport via ``emit``.
"""

from __future__ import annotations

import logging
from typing import Awaitable, Callable

from .. import host_policy
from .base import VoiceBackend, VoiceConfig, VoiceEvent

log = logging.getLogger(__name__)

# (name, args) -> (text, is_error)
ToolDispatch = Callable[[str, dict], Awaitable[tuple[str, bool]]]
Emit = Callable[[VoiceEvent], Awaitable[None]]


class VoiceNotAllowed(PermissionError):
    pass


class VoiceSession:
    def __init__(
        self,
        backend: VoiceBackend,
        config: VoiceConfig,
        dispatch: ToolDispatch,
        emit: Emit,
    ) -> None:
        self._backend = backend
        self._config = config
        self._dispatch = dispatch
        self._emit = emit

    async def run(self, audio_in) -> None:
        """Pump ``audio_in`` (async iterator of PCM chunks) until either side ends."""
        if not host_policy.feature_allowed("can_voice"):
            raise VoiceNotAllowed("voice is not enabled for your group")
        await self._backend.start(self._config)
        try:
            import asyncio

            pump = asyncio.create_task(self._pump_audio(audio_in))
            try:
                async for ev in self._backend.events():
                    if ev.kind == "tool_call":
                        await self._handle_tool(ev)
                        continue
                    await self._emit(ev)
                    if ev.kind in ("end", "error"):
                        break
            finally:
                pump.cancel()
        finally:
            await self._backend.close()

    async def _pump_audio(self, audio_in) -> None:
        async for chunk in audio_in:
            await self._backend.push_audio(chunk)
        # The client stopped sending (stop frame or disconnect): end the call.
        await self._backend.close()

    async def _handle_tool(self, ev: VoiceEvent) -> None:
        try:
            text, is_error = await self._dispatch(ev.name, ev.args)
        except Exception as exc:  # noqa: BLE001 — a tool failure must not kill the call
            log.warning("[voice] tool %s failed: %s", ev.name, exc)
            text, is_error = f"Tool failed: {exc}", True
        await self._backend.submit_tool_result(ev.call_id, text, is_error)
