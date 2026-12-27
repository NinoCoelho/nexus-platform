# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Claude Code as a model provider: the host's own ``claude`` CLI behind the LLM proxy.

``transport`` answers the OpenAI-compatible calls the proxy already makes, ``openai_adapter``
translates both ways and ``runner`` drives the unmodified CLI with the sign-in of the OS user
running the gateway. Nexus never reads or stores that sign-in.
"""

from __future__ import annotations

from .transport import CLAUDE_CODE_BASE_URL, CLAUDE_CODE_HOST, KIND, ClaudeCodeTransport, is_reserved_url

__all__ = ["CLAUDE_CODE_BASE_URL", "CLAUDE_CODE_HOST", "KIND", "ClaudeCodeTransport", "is_reserved_url"]
