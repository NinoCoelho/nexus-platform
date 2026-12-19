# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""SpawnRouterClassifier: unit tests (fake session + tiny spm trained on the fly)
and real integration (skipped without the model in <home>/models/spawn-router)."""

from __future__ import annotations

import time
from pathlib import Path

import numpy as np
import pytest

from nexus_platform_server import classifier as clf_mod
from nexus_platform_server.classifier import (
    ClassifierContext,
    ClassifierRuntime,
    SpawnRouterClassifier,
)
from nexus_platform_server.config import ClassifierConfig
from nexus_platform_server.model_fetch import (
    MODEL_FILE,
    SPM_FILE,
    TEMPERATURE_FILE,
    default_models_dir,
)

spm = pytest.importorskip("sentencepiece")
CTX = ClassifierContext()


@pytest.fixture(scope="module")
def spm_file(tmp_path_factory) -> str:
    d = tmp_path_factory.mktemp("spm")
    corpus = d / "c.txt"
    corpus.write_text("\n".join(f"current ola resuma refatore modulo {i} testes" for i in range(200)))
    spm.SentencePieceTrainer.train(
        input=str(corpus), model_prefix=str(d / "t"), vocab_size=40, bos_id=-1, eos_id=-1,
        pad_id=0, unk_id=3, user_defined_symbols=["[CLS]", "[SEP]"], hard_vocab_limit=False,
    )
    return str(d / "t.model")


class FakeSession:
    def __init__(self, logits=(0.0, 0.0, 0.0)):
        self.logits = logits
        self.feeds: dict | None = None
        self.outputs = None

    def run(self, outputs, feeds):
        self.feeds, self.outputs = feeds, outputs
        return [np.asarray([self.logits], dtype=np.float32)]


def _make(spm_file, tmp_path, session, **kw):
    model = tmp_path / "m.onnx"
    model.write_bytes(b"x")
    temp = tmp_path / "t.json"
    temp.write_text('{"per_head": {"complexity": 0.5}}')
    return SpawnRouterClassifier(
        str(model), spm_file, str(temp), 2000, session_factory=lambda p: session, cache_ttl=0, **kw
    )


@pytest.mark.parametrize(
    "logits,tier", [((5, 0, 0), "simple"), ((0, 5, 0), "medium"), ((0, 0, 5), "complex")]
)
def test_label_mapping_never_advanced(spm_file, tmp_path, logits, tier):
    c = _make(spm_file, tmp_path, FakeSession(logits))
    res = c.classify("resuma este modulo", context=CTX)
    assert (res.tier, res.source) == (tier, "onnx")
    assert res.tier != "advanced"


def test_feeds_match_the_verified_contract(spm_file, tmp_path):
    s = FakeSession()
    c = _make(spm_file, tmp_path, s)
    c.classify("ola", context=CTX)
    f = s.feeds
    assert s.outputs == ["complexity_logits"]
    ids = f["input_ids"][0].tolist()
    assert ids[0] == 1 and ids[-1] == 2 and f["input_ids"].dtype == np.int64
    assert f["attention_mask"].tolist() == [[1] * len(ids)]
    assert f["previous_action_id"].tolist() == [0] and f["previous_action_id"].dtype == np.int64
    assert f["previous_outcome_id"].tolist() == [4]
    assert f["log_recency_seconds"].tolist() == [0.0] and f["log_recency_seconds"].dtype == np.float32
    assert f["has_interaction"].tolist() == [0] and f["has_recency"].tolist() == [0]


def test_truncates_to_256_with_cls_sep(spm_file, tmp_path):
    s = FakeSession()
    c = _make(spm_file, tmp_path, s)
    c.classify("ola resuma " * 2000, context=CTX)
    ids = s.feeds["input_ids"][0].tolist()
    assert len(ids) == 256 and ids[0] == 1 and ids[-1] == 2


def test_temperature_divides_logits(spm_file, tmp_path):
    # T=0.5 doubles the logits: the expected score gets more extreme than with T=1
    a = _make(spm_file, tmp_path, FakeSession((0, 1, 0)))
    assert a._infer("x")[0] == 1
    assert a._temperature == 0.5
    p = np.exp(np.array([0, 2, 0.0]))
    p /= p.sum()
    assert a._infer("x")[1] == pytest.approx(float(p[1] * 1 + p[2] * 2) / 2)


def test_not_ready_serves_heuristic_without_failure(spm_file, tmp_path):
    class F:
        ready = False

        def status(self):
            return {"state": "downloading", "reason": None, "dir": ""}

    c = _make(spm_file, tmp_path, FakeSession((0, 0, 9)), fetcher=F())
    res = c.classify("refatore o modulo", context=CTX)
    assert res.source == "heuristic_fallback"
    assert c.failures == 0 and not c.circuit_open
    assert c.status()["download"]["state"] == "downloading"


def test_failure_falls_back_and_opens_circuit(spm_file, tmp_path):
    class Boom:
        def run(self, *a):
            raise RuntimeError("boom")

    c = _make(spm_file, tmp_path, Boom())
    for _ in range(5):
        assert c.classify("ola", context=CTX).source == "heuristic_fallback"
    assert c.circuit_open


def test_missing_files_fall_back(tmp_path):
    c = SpawnRouterClassifier(str(tmp_path / "no.onnx"), str(tmp_path / "no.model"), cache_ttl=0)
    assert c.classify("ola", context=CTX).source == "heuristic_fallback"


def test_domain_comes_from_heuristic(spm_file, tmp_path):
    c = _make(spm_file, tmp_path, FakeSession((0, 0, 5)))
    res = c.classify("refatore o modulo e adicione testes", context=CTX)
    assert res.domain == clf_mod.HeuristicClassifier().classify(
        "refatore o modulo e adicione testes", context=CTX
    ).domain


def test_runtime_selection_and_config(tmp_path):
    assert ClassifierConfig().implementation == "heuristic"
    assert ClassifierConfig.from_raw({"implementation": "nope"}).implementation == "heuristic"
    cfg = ClassifierConfig.from_raw(
        {"implementation": "spawn_router", "auto_download": False, "download_base": " http://m/x "},
        tmp_path,
    )
    assert cfg.implementation == "spawn_router" and cfg.auto_download is False
    assert cfg.download_base == "http://m/x"
    assert cfg.models_dir == str(tmp_path / "models" / "spawn-router")
    assert ClassifierConfig.from_raw({"implementation": "spawn_router"}).auto_download is True
    rt = ClassifierRuntime(cfg)
    st = rt.status()
    assert st["implementation"] == "spawn_router"
    assert st["download"]["state"] == "idle"
    res = rt.classify([{"role": "user", "content": "ola"}])  # model missing/not ready
    assert res.source != "onnx"


@pytest.mark.integration
def test_real_model_end_to_end():
    d = default_models_dir()
    if not all((d / n).is_file() for n in (MODEL_FILE, SPM_FILE, TEMPERATURE_FILE)):
        pytest.skip(f"real model missing in {d}")
    c = SpawnRouterClassifier(
        str(d / MODEL_FILE), str(d / SPM_FILE), str(d / TEMPERATURE_FILE), 5000, cache_ttl=0
    )
    phrases = [
        "olá",
        "resuma este parágrafo em uma frase",
        "refatore o módulo de pagamentos e adicione testes unitários",
        "Desenhe a arquitetura de migração do monólito para microsserviços com plano de rollback",
        "hello there",
        "Refactor the auth module, add tests and write a migration plan with rollback",
    ]
    c.classify("warm-up", context=CTX)  # 1st load outside the measurement
    tiers = []
    for p in phrases:
        t0 = time.perf_counter()
        res = c.classify(p, context=CTX)
        assert (time.perf_counter() - t0) * 1000 < 500, p
        assert res.source == "onnx", (p, res)
        assert res.tier in ("simple", "medium", "complex")
        assert res.score is not None and 0.0 <= res.score <= 1.0
        tiers.append(res.tier)
    assert c.failures == 0
    # sanity check of the real model: the heaviest request is not classified below "olá"
    order = ["simple", "medium", "complex"]
    assert order.index(tiers[3]) >= order.index(tiers[0])
