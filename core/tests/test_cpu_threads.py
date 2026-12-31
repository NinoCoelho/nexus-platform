# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Thread limits for fastembed (ONNX) and faster-whisper."""

import sys
import types

import pytest

from platform_core import config_file, cpu_budget
from platform_core.agent.builtin_embedder import BuiltinEmbedder
from platform_core.config_schema import TranscriptionConfig
from platform_core.server import transcribe


@pytest.mark.parametrize("cpus,auto", [(1, 1), (2, 1), (4, 2), (12, 6), (16, 8), (64, 8)])
def test_auto_is_half_the_cpus_capped(monkeypatch, cpus, auto):
    monkeypatch.setattr(cpu_budget, "cpu_count", lambda: cpus)
    assert cpu_budget.auto_threads() == auto
    for unset in (0, None, -3):
        assert cpu_budget.resolve_threads(unset) == auto


def test_explicit_value_is_honoured_but_never_above_available_cpus(monkeypatch):
    monkeypatch.setattr(cpu_budget, "cpu_count", lambda: 12)
    assert cpu_budget.resolve_threads(4) == 4
    assert cpu_budget.resolve_threads(12) == 12
    assert cpu_budget.resolve_threads(500) == 12


def test_cpu_count_is_positive():
    assert cpu_budget.cpu_count() >= 1


def test_config_round_trips_both_keys(tmp_path, monkeypatch):
    monkeypatch.setattr(config_file, "CONFIG_PATH", tmp_path / "config.toml")
    monkeypatch.setattr(config_file, "_cache", None, raising=False)
    cfg = config_file.load()
    assert cfg.transcription.cpu_threads == 0 and cfg.graphrag.embeddings.threads == 0
    cfg.transcription.cpu_threads = 3
    cfg.graphrag.embeddings.threads = 5
    config_file.save(cfg)
    again = config_file.load()
    assert again.transcription.cpu_threads == 3
    assert again.graphrag.embeddings.threads == 5
    config_file.save(again)  # a second save must not drop them either
    assert config_file.load().transcription.cpu_threads == 3


def _fake_module(monkeypatch, name, cls_name):
    seen = {}

    class Fake:
        def __init__(self, *a, **kw):
            seen["args"], seen["kwargs"] = a, kw

        def transcribe(self, path, language=None):
            return [], None

    mod = types.ModuleType(name)
    setattr(mod, cls_name, Fake)
    monkeypatch.setitem(sys.modules, name, mod)
    return seen


def test_whisper_gets_cpu_threads(monkeypatch):
    monkeypatch.setattr(cpu_budget, "cpu_count", lambda: 12)
    seen = _fake_module(monkeypatch, "faster_whisper", "WhisperModel")
    transcribe._get_local_model.cache_clear()
    transcribe._local_transcribe("x.wav", TranscriptionConfig(cpu_threads=3))
    assert seen["kwargs"]["cpu_threads"] == 3
    transcribe._get_local_model.cache_clear()
    transcribe._local_transcribe("x.wav", TranscriptionConfig())  # auto
    assert seen["kwargs"]["cpu_threads"] == 6
    transcribe._get_local_model.cache_clear()


def _embedder(monkeypatch, tmp_path, threads):
    monkeypatch.setenv("NEXUS_MODELS_DIR", str(tmp_path))
    monkeypatch.setattr(cpu_budget, "cpu_count", lambda: 12)
    seen = _fake_module(monkeypatch, "fastembed", "TextEmbedding")
    cfg = types.SimpleNamespace(
        graphrag=types.SimpleNamespace(embeddings=types.SimpleNamespace(threads=threads))
    )
    monkeypatch.setattr(config_file, "load_cached", lambda: cfg)
    BuiltinEmbedder()._load_sync()
    return seen["kwargs"]


def test_embedder_gets_configured_threads(monkeypatch, tmp_path):
    assert _embedder(monkeypatch, tmp_path, 4)["threads"] == 4


def test_embedder_auto_threads(monkeypatch, tmp_path):
    assert _embedder(monkeypatch, tmp_path, 0)["threads"] == 6


def test_embedder_survives_unreadable_config(monkeypatch, tmp_path):
    monkeypatch.setenv("NEXUS_MODELS_DIR", str(tmp_path))
    monkeypatch.setattr(cpu_budget, "cpu_count", lambda: 12)
    seen = _fake_module(monkeypatch, "fastembed", "TextEmbedding")

    def boom():
        raise RuntimeError("config broken")

    monkeypatch.setattr(config_file, "load_cached", boom)
    BuiltinEmbedder()._load_sync()
    assert seen["kwargs"]["threads"] == 6


def test_a_cgroup_quota_shrinks_the_thread_budget(tmp_path, monkeypatch):
    from platform_core import cpu_budget

    group = tmp_path / "unit/worker-u1"
    group.mkdir(parents=True)
    (group / "cpu.max").write_text("200000 100000\n")
    (tmp_path / "unit/cpu.max").write_text("max 100000\n")
    (tmp_path / "self").write_text("0::/unit/worker-u1\n")
    monkeypatch.setattr(cpu_budget, "_CGROUP_ROOT", tmp_path)
    monkeypatch.setattr(cpu_budget, "_PROC_SELF", tmp_path / "self")
    monkeypatch.setattr(cpu_budget.os, "sched_getaffinity", lambda _: set(range(12)), raising=False)
    assert cpu_budget.cpu_count() == 2
    assert cpu_budget.auto_threads() == 1
