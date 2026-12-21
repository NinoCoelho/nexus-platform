# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Voice Runtime contract: one interface, interchangeable backends.

A backend turns a stream of microphone PCM into a stream of events (agent audio,
transcripts, interruptions, tool calls). ``VoiceSession`` owns policy (``can_voice``,
tool dispatch) so backends stay pure transports to a model.

Audio is PCM16 little-endian mono. Sample rate is negotiated per session.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Literal, Protocol, runtime_checkable

EventKind = Literal["audio_out", "transcript", "interrupt", "tool_call", "end", "error"]


@dataclass(frozen=True)
class VoiceConfig:
    backend: str = "realtime"  # "realtime" (speech-to-speech) | "cascaded"
    sample_rate: int = 24000
    language: str = ""
    tools: tuple[dict[str, Any], ...] = ()


@dataclass(frozen=True)
class VoiceEvent:
    kind: EventKind
    audio: bytes = b""  # audio_out: PCM16 chunk
    text: str = ""  # transcript: text; error: message
    role: str = ""  # transcript: "user" | "assistant"
    final: bool = False  # transcript: utterance complete
    call_id: str = ""  # tool_call
    name: str = ""  # tool_call
    args: dict[str, Any] = field(default_factory=dict)  # tool_call


@runtime_checkable
class VoiceBackend(Protocol):
    async def start(self, config: VoiceConfig) -> None: ...

    async def push_audio(self, pcm: bytes) -> None: ...

    async def submit_tool_result(self, call_id: str, text: str, is_error: bool = False) -> None: ...

    def events(self) -> AsyncIterator[VoiceEvent]: ...

    async def interrupt(self) -> None: ...

    async def close(self) -> None: ...
