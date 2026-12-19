# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""host_policy: permissões de grupo + voz global lidas do estado vivo do gateway."""

from __future__ import annotations

import json

import pytest

from platform_core import host_policy
from platform_core.config_file import NexusConfig, apply_host_voice, default_config


@pytest.fixture
def state_file(tmp_path, monkeypatch):
    path = tmp_path / "capability-state.json"
    monkeypatch.setenv(host_policy.CAPABILITY_STATE_ENV, str(path))
    host_policy._cache = None

    def write(data: dict) -> None:
        path.write_text(json.dumps(data), encoding="utf-8")

    return write


def test_standalone_allows_everything(monkeypatch) -> None:
    monkeypatch.delenv(host_policy.CAPABILITY_STATE_ENV, raising=False)
    host_policy._cache = None
    assert host_policy.feature_allowed("can_voice")
    assert host_policy.feature_allowed("can_yolo_session")
    assert host_policy.global_section("voice") is None


def test_feature_flags_from_state(state_file) -> None:
    state_file({"features": {"can_voice": False, "can_yolo_session": True}})
    assert not host_policy.feature_allowed("can_voice")
    assert host_policy.feature_allowed("can_yolo_session")
    assert host_policy.feature_allowed("can_unknown")  # sem opinião → permitido


def test_global_voice_overrides_user_config(state_file) -> None:
    state_file({"global": {"voice": {
        "transcription": {"mode": "remote", "remote": {"base_url": "http://stt"}},
        "tts": {"ack_model": "fast"},
    }}})
    cfg: NexusConfig = default_config()
    eff = apply_host_voice(cfg)
    assert eff.transcription.mode == "remote"
    assert eff.transcription.remote.base_url == "http://stt"
    assert eff.transcription.remote.model == cfg.transcription.remote.model  # não sobreposto
    assert eff.tts.ack_model == "fast"
    assert cfg.transcription.mode == "local"  # original intacto


def test_group_without_voice_disables_tts(state_file) -> None:
    state_file({"features": {"can_voice": False}})
    assert apply_host_voice(default_config()).tts.enabled is False


def test_global_agent_limits_and_search_override(state_file) -> None:
    state_file({"global": {
        "agent": {"max_iterations": 7, "temperature": 2.0, "prompt_cache": False},
        "search": {"enabled": False, "providers": [{"type": "tavily", "key_env": "K", "timeout": 5}]},
    }})
    cfg = default_config()
    eff = apply_host_voice(cfg)
    assert eff.agent.max_iterations == 7
    assert eff.agent.prompt_cache is False
    assert eff.agent.temperature == cfg.agent.temperature  # fora da lista: segue o usuário
    assert eff.search.enabled is False
    assert [p.type for p in eff.search.providers] == ["tavily"]
    assert cfg.agent.max_iterations != 7  # original intacto


def test_managed_and_admin_branches(state_file, monkeypatch) -> None:
    state_file({"features": {}})
    assert host_policy.managed()
    assert "providers" in host_policy.ADMIN_ONLY_CONFIG_BRANCHES
    monkeypatch.delenv(host_policy.CAPABILITY_STATE_ENV)
    host_policy._cache = None
    assert not host_policy.managed()


def test_voice_is_admin_only_when_managed(state_file) -> None:
    """Com gateway, o usuário não controla voz: vale o padrão do sistema + o que o admin definiu."""
    state_file({"features": {}, "global": {"voice": {"tts": {"ack_enabled": False}}}})
    cfg = default_config()
    cfg.transcription.language = "xx"  # tentativa do usuário
    cfg.tts.enabled = False
    eff = apply_host_voice(cfg)
    assert eff.transcription.language is None  # padrão do sistema, não o do usuário
    assert eff.tts.enabled is True
    assert eff.tts.ack_enabled is False  # definido pelo admin


def test_voice_user_free_when_standalone(monkeypatch) -> None:
    monkeypatch.delenv(host_policy.CAPABILITY_STATE_ENV, raising=False)
    host_policy._cache = None
    cfg = default_config()
    cfg.transcription.language = "pt"
    assert apply_host_voice(cfg).transcription.language == "pt"
