# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Text-to-speech — bundled Piper engine, no third-party providers.

Two default voices auto-download to ~/.nexus-platform/tts/piper on first daemon
start: ``en_GB-northern_english_male-medium`` and ``pt_BR-faber-medium``.
Language detection (via ``langdetect``) picks between them per-utterance.
"""

from __future__ import annotations

from .base import SynthResult, TTSError
from .dispatch import (
    DEFAULT_VOICES,
    is_available,
    list_voices,
    resolve_voice_for_text,
    synthesize,
)

__all__ = [
    "DEFAULT_VOICES",
    "SynthResult",
    "TTSError",
    "is_available",
    "list_voices",
    "resolve_voice_for_text",
    "synthesize",
]
