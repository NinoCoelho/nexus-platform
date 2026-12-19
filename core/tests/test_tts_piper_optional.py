# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Piper (piper-tts, GPL-3.0) is an optional extra: without it TTS must degrade
cleanly — unavailable, no useless voice downloads, an actionable error."""

from __future__ import annotations

import pytest

from platform_core.config_file import TTSConfig
from platform_core.tts import dispatch, piper, voice_setup
from platform_core.tts.base import TTSError


@pytest.fixture
def no_piper(monkeypatch):
    monkeypatch.setattr(piper, "is_installed", lambda: False)
    monkeypatch.setattr(voice_setup, "is_installed", lambda: False)


def test_is_installed_follows_find_spec(monkeypatch):
    monkeypatch.setattr(piper.importlib.util, "find_spec", lambda name: None)
    assert piper.is_installed() is False
    monkeypatch.setattr(piper.importlib.util, "find_spec", lambda name: object())
    assert piper.is_installed() is True


def test_tts_unavailable_without_piper(no_piper):
    assert dispatch.is_available(TTSConfig(enabled=True)) is False


async def test_list_voices_empty_without_piper(no_piper):
    assert await dispatch.list_voices(cfg=TTSConfig(enabled=True)) == []


async def test_synthesize_fails_with_hint_and_does_not_download(no_piper, monkeypatch):
    called = []

    async def fake_ensure(*args, **kwargs):  # must not be reached
        called.append(args)

    monkeypatch.setattr(piper, "ensure_voice", fake_ensure)
    with pytest.raises(TTSError, match="uv sync --extra tts"):
        await piper.synthesize("hello", "en_GB-northern_english_male-medium", 1.0, TTSConfig())
    assert called == []


async def test_bootstrap_skips_voice_prefetch_without_piper(no_piper, monkeypatch):
    async def boom(*args, **kwargs):  # must not be reached
        raise AssertionError("voice download attempted without piper-tts")

    monkeypatch.setattr(voice_setup, "ensure_voice", boom)
    await voice_setup.bootstrap_default_voices()
