# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""The per-call note: what changes between two model calls of the same conversation.

Every provider caches a prompt by its leading bytes (tools, system, messages), whether it does so
by itself (OpenAI, Z.AI, local MLX) or at explicit breakpoints (Anthropic, Bedrock). A clock or a
"tokens left" figure in the system prompt therefore throws away the whole conversation behind it.
Those lines go at the END of the last user or tool message instead, where nothing follows them,
and they are never stored: the next call sends that message without the note.

It is appended to an existing message rather than sent as one more message because chat templates
disagree about a late system message, strict ones refuse two user turns in a row, and reasoning
models drop the thinking of a tool loop once a new user turn shows up after it.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

_OPEN = "\n\n<nexus-context>\n"
_CLOSE = "\n</nexus-context>"
_INTRO = "Automatic runtime note from Nexus, not written by the user:\n"


def attach(messages: Sequence[Any], note: str) -> tuple[list[Any], bool]:
    """Copy of ``messages`` with ``note`` on the last user/tool one; False when there is none."""
    out = list(messages)
    note = note.strip()
    if not note:
        return out, True
    block = f"{_OPEN}{_INTRO}{note}{_CLOSE}"
    for i in range(len(out) - 1, -1, -1):
        message = out[i]
        if str(getattr(message.role, "value", message.role)) not in ("user", "tool"):
            continue
        if isinstance(message.content, list):
            from loom.types import TextPart

            content: Any = [*message.content, TextPart(text=block)]
        else:
            content = (message.content or "") + block
        out[i] = message.model_copy(update={"content": content})
        return out, True
    return out, False


def split(text: str) -> tuple[str, str]:
    """``(body, note)``. Only a note that ends the text counts, and only the last one."""
    if not text.endswith(_CLOSE):
        return text, ""
    at = text.rfind(_OPEN)
    if at < 0:
        return text, ""
    return text[:at], text[at:].strip()
