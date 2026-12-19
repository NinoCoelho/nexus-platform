# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""NAIE phase 5 (gateway): pluggable complexity classifier.

Hermetic: no real model. ONNX is exercised with (a) a tiny model
assembled byte by byte in the test itself (ONNX protobuf written by hand — the `onnx`
package is not a dependency) running on the real onnxruntime and (b) a
fake session injected via the documented seam `OnnxClassifier(session_factory=...)`."""

from __future__ import annotations

import importlib.util
import json
import struct
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from nexus_platform_server import classifier as clf_mod
from nexus_platform_server import routes_routing
from nexus_platform_server.classifier import (
    CIRCUIT_OPEN_SECS,
    FAILURE_THRESHOLD,
    HEURISTIC_VERSION,
    ClassifierContext,
    ClassifierRuntime,
    ContextAnalyzer,
    HeuristicClassifier,
    OnnxClassifier,
    TurnClassifier,
    get_runtime,
    score_to_tier,
    select_text,
)
from nexus_platform_server.config import ClassifierConfig, PlatformConfig
from nexus_platform_server.db import PlatformStore
from nexus_platform_server.policies import classify_turn
from test_naie_observability import _areq, _rows
from test_naie_reliability import COMPLEX, SIMPLE, TOOL_LOOP, _call, _tiered, _Up

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "tests" / "data" / "classifier_sample.jsonl"


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PLATFORM_TEST_UPSTREAM_KEY", "up-stream-key")
    clf_mod.reset_registry()
    yield
    clf_mod.reset_registry()


# ── tiny hand-written ONNX ─────────────────────────────────────────────


def _varint(n: int) -> bytes:
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        out.append(b | (0x80 if n else 0))
        if not n:
            return bytes(out)


def _ld(num: int, payload: bytes) -> bytes:  # length-delimited field
    return _varint(num << 3 | 2) + _varint(len(payload)) + payload


def _vi(num: int, value: int) -> bytes:  # varint field
    return _varint(num << 3) + _varint(value)


def _node(op: str, ins: list[str], outs: list[str], attrs: list[bytes] = ()) -> bytes:
    body = b"".join(_ld(1, i.encode()) for i in ins) + b"".join(_ld(2, o.encode()) for o in outs)
    body += _ld(4, op.encode()) + b"".join(_ld(5, a) for a in attrs)
    return body


def _int_attr(name: str, value: int) -> bytes:
    return _ld(1, name.encode()) + _vi(3, value) + _vi(20, 2)


def _value_info(name: str, elem: int, dims: list[bytes] | None) -> bytes:
    shape = b"".join(_ld(1, d) for d in dims) if dims is not None else b""
    tensor = _vi(1, elem) + _ld(2, shape)
    return _ld(1, name.encode()) + _ld(2, _ld(1, tensor))


def tiny_onnx_bytes() -> bytes:
    """input_ids (int64 [1, L]) → score = mean(ids) / 256 (float escalar).
    Com ids = bytes UTF-8: "!!!!"≈0.13 (simple), "0000"≈0.19 (medium),
    "aaaa"≈0.38 (complex), "ÿÿ"≈0.75 (advanced)."""
    const = _ld(8, b"c256") + _ld(4, struct.pack("<f", 256.0)) + _vi(2, 1)
    graph = (
        _ld(1, _node("Cast", ["input_ids"], ["f"], [_int_attr("to", 1)]))
        + _ld(1, _node("ReduceMean", ["f"], ["m"], [_int_attr("keepdims", 0)]))
        + _ld(1, _node("Div", ["m", "c256"], ["score"]))
        + _ld(2, b"tiny")
        + _ld(5, const)
        + _ld(11, _value_info("input_ids", 7, [_ld(2, b"batch"), _ld(2, b"len")]))
        + _ld(12, _value_info("score", 1, []))
    )
    return _vi(1, 8) + _ld(8, _vi(2, 13)) + _ld(7, graph)


@pytest.fixture
def tiny_model(tmp_path: Path) -> Path:
    path = tmp_path / "tiny.onnx"
    path.write_bytes(tiny_onnx_bytes())
    return path


def _ctx(text: str) -> ClassifierContext:
    return ClassifierContext([{"role": "user", "content": text}])


class FakeSession:
    """Fake session (`session_factory` seam): returns `outputs` or runs `fn`."""

    def __init__(self, outputs: Any = None, fn: Any = None) -> None:
        self.outputs, self.fn, self.calls, self.feeds = outputs, fn, 0, []

    def run(self, _names: Any, feeds: dict[str, Any]) -> list[Any]:
        self.calls += 1
        self.feeds.append(feeds)
        if self.fn is not None:
            return self.fn()
        return [np.asarray(self.outputs, dtype=np.float32)]


def _fake_clf(session: FakeSession, tmp_path: Path, **kw: Any) -> OnnxClassifier:
    model = tmp_path / "fake.onnx"
    model.write_bytes(b"x")  # only needs to exist: the session is injected
    kw.setdefault("cache_ttl", 0)
    return OnnxClassifier(
        str(model), input_names=kw.pop("input_names", ("input_ids",)),
        session_factory=lambda _p: session, **kw,
    )


# ── heuristic: parity with classify_turn ───────────────────────────────────

_PARITY = [
    SIMPLE,
    COMPLEX,
    TOOL_LOOP,
    [{"role": "user", "content": "x" * 3000}],
    [{"role": "system", "content": "s"}, {"role": "user", "content": "Traceback (most recent call last):"}],
    [{"role": "user", "content": "escreva um e-mail curto"}],
    [{"role": "user", "content": [{"type": "text", "text": "prove o teorema"}]}],
    [],
    [{"role": "user", "content": ""}],
]


@pytest.mark.parametrize("messages", _PARITY)
def test_heuristic_judges_the_select_text_window(messages: list[dict[str, Any]]) -> None:
    """The heuristic judges the SAME window as ONNX (select_text), without the
    2000-char cut, and not the whole conversation."""
    h = HeuristicClassifier()
    assert isinstance(h, TurnClassifier)
    res = h.classify(select_text(messages), context=ClassifierContext(messages))
    wide = select_text(messages, 20_000)
    ref = classify_turn([{"role": "user", "content": wide}] if wide else messages)
    assert (res.tier, res.domain) == (ref.tier, ref.domain)
    assert HEURISTIC_VERSION == "heuristic-3"
    assert (res.score, res.source, res.version) == (None, "heuristic", "heuristic-3")
    assert res.latency_ms >= 0 and res.signal == ref


def test_heuristic_without_messages_context_classifies_the_text() -> None:
    res = HeuristicClassifier().classify("analise ```x```", context=ClassifierContext())
    assert res.tier == classify_turn(COMPLEX).tier


# ── ContextAnalyzer.select_text ──────────────────────────────────────────────

_LONG = "Explique detalhadamente o funcionamento de um sistema de filas distribuído. " * 4  # > 200


def test_select_text_long_standalone_is_last_user_only() -> None:
    msgs = [{"role": "user", "content": "antes"}, {"role": "assistant", "content": "resp"},
            {"role": "user", "content": _LONG}]
    assert len(_LONG) >= 200
    assert select_text(msgs) == _LONG.strip()


def test_select_text_short_prepends_previous_user_and_assistant_trace() -> None:
    msgs = [
        {"role": "user", "content": "Como funciona um B-tree?"},
        {"role": "assistant", "content": "Um B-tree mantém\nchaves ordenadas " + "z" * 500},
        {"role": "user", "content": "e se for enorme?"},
    ]
    out = select_text(msgs)
    lines = out.split("\n")
    assert lines[0] == "Como funciona um B-tree?"
    assert lines[1].startswith("[assistant: Um B-tree mantém chaves ordenadas")
    assert len(lines[1]) < 200 and lines[2] == "e se for enorme?"


@pytest.mark.parametrize(
    "follow",
    ["e se for enorme?", "e também o custo", "continue", "ok", "Sim", "isso mesmo", "and also this", "Also check it"],
)
def test_select_text_follow_up_starters(follow: str) -> None:
    assert ContextAnalyzer.looks_like_follow_up(follow)
    msgs = [{"role": "user", "content": "pergunta original"}, {"role": "assistant", "content": "r"},
            {"role": "user", "content": follow}]
    assert select_text(msgs).startswith("pergunta original")


def test_select_text_long_follow_up_starter_still_prepends() -> None:
    last = "e se " + "a tabela for realmente grande e distribuída " * 6
    assert len(last) > 200
    msgs = [{"role": "user", "content": "q1"}, {"role": "user", "content": last}]
    assert select_text(msgs).startswith("q1\n")


def test_select_text_never_includes_tools_or_system() -> None:
    msgs = [
        {"role": "system", "content": "SEGREDO-SYSTEM"},
        {"role": "user", "content": "rode isso"},
        {"role": "assistant", "content": None, "tool_calls": [{"id": "c"}]},
        {"role": "tool", "tool_call_id": "c", "content": "SAIDA-FERRAMENTA"},
        {"role": "user", "content": [{"type": "tool_result", "content": "SAIDA-BLOCO"},
                                     {"type": "text", "text": "e agora?"}]},
    ]
    out = select_text(msgs)
    assert "SEGREDO-SYSTEM" not in out and "SAIDA-FERRAMENTA" not in out and "SAIDA-BLOCO" not in out
    assert out == "rode isso\ne agora?"  # an assistant without text produces no trace


def test_select_text_edge_cases() -> None:
    assert select_text([]) == "" and select_text(None) == ""
    assert select_text([{"role": "assistant", "content": "oi"}]) == ""
    assert select_text([{"role": "user", "content": "x" * 5000}], max_chars=100) == "x" * 100
    msgs = [{"role": "user", "content": "p" * 900}, {"role": "assistant", "content": "r"},
            {"role": "user", "content": "ok"}]
    out = select_text(msgs, max_chars=300)
    assert len(out) <= 300 and out.endswith("ok")


# ── ONNX: modelo real (onnxruntime) ──────────────────────────────────────────


def test_onnx_real_model_maps_score_to_tiers_and_keeps_heuristic_domain(tiny_model: Path) -> None:
    c = OnnxClassifier(str(tiny_model), input_names=("input_ids",), cache_ttl=0)
    assert not c.loaded
    got = {t: c.classify(t, context=_ctx(t)) for t in ("!!!!", "0000", "aaaa", "ÿÿ")}
    assert [r.tier for r in got.values()] == ["simple", "medium", "complex", "advanced"]
    assert c.loaded and all(r.source == "onnx" for r in got.values())
    assert got["aaaa"].score == pytest.approx(97 / 256, abs=1e-4)
    assert got["aaaa"].version == c.version and got["aaaa"].latency_ms > 0
    # the domain belongs to the heuristic, never to ONNX
    code = "refatore ```x```"
    assert c.classify(code, context=_ctx(code)).domain == "coding"
    assert c.status()["failures"] == 0 and c.status()["avg_latency_ms"] is not None


def test_onnx_missing_input_name_falls_back(tiny_model: Path) -> None:
    c = OnnxClassifier(str(tiny_model), input_names=("input_ids", "attention_mask"), cache_ttl=0)
    r = c.classify("aaaa", context=_ctx("aaaa"))  # the model has no attention_mask
    assert r.source == "heuristic_fallback" and c.failures == 1 and c.last_error


def test_onnx_with_tokenizer_json(tmp_path: Path) -> None:
    from tokenizers import Tokenizer
    from tokenizers.models import WordLevel
    from tokenizers.pre_tokenizers import Whitespace

    tok = Tokenizer(WordLevel({"[UNK]": 0, "ola": 1, "mundo": 2}, unk_token="[UNK]"))
    tok.pre_tokenizer = Whitespace()
    tok_path = tmp_path / "tokenizer.json"
    tok.save(str(tok_path))
    sess = FakeSession([0.5])
    c = _fake_clf(sess, tmp_path, tokenizer_path=str(tok_path),
                  input_names=("input_ids", "attention_mask", "token_type_ids"), max_tokens=3)
    r = c.classify("ola mundo ola ola", context=_ctx("x"))
    assert r.source == "onnx" and r.tier == "complex"
    feeds = sess.feeds[0]
    assert feeds["input_ids"].tolist() == [[1, 2, 1]]  # truncated at max_tokens
    assert feeds["attention_mask"].tolist() == [[1, 1, 1]]
    assert feeds["token_type_ids"].tolist() == [[0, 0, 0]]
    assert feeds["input_ids"].dtype == np.int64


def test_onnx_byte_fallback_tokenization_honours_max_tokens(tmp_path: Path) -> None:
    sess = FakeSession([0.1])
    c = _fake_clf(sess, tmp_path, max_tokens=4)
    c.classify("abcdefgh", context=_ctx("x"))
    assert sess.feeds[0]["input_ids"].tolist() == [[97, 98, 99, 100]]


@pytest.mark.parametrize(
    ("raw", "tier", "score"),
    [(0.05, "simple", 0.05), (0.2, "medium", 0.2), (0.5, "complex", 0.5),
     (0.9, "advanced", 0.9), (7.0, "advanced", 1.0), (-3.0, "simple", 0.0)],
)
def test_onnx_score_output_clamped_and_thresholded(tmp_path: Path, raw: float, tier: str, score: float) -> None:
    r = _fake_clf(FakeSession([[raw]]), tmp_path).classify("t", context=_ctx("t"))
    assert (r.tier, r.score) == (tier, pytest.approx(score))


def test_onnx_nan_score_is_clamped(tmp_path: Path) -> None:
    r = _fake_clf(FakeSession([float("nan")]), tmp_path).classify("t", context=_ctx("t"))
    assert r.score == 0.0 and r.tier == "simple"


def test_onnx_logits_softmax_expected_tier(tmp_path: Path) -> None:
    mk = lambda logits: _fake_clf(FakeSession([logits]), tmp_path, output="logits")  # noqa: E731
    r = mk([20.0, 0, 0, 0]).classify("t", context=_ctx("t"))
    assert (r.tier, r.score) == ("simple", pytest.approx(0.0, abs=1e-6))
    r = mk([0, 0, 0, 20.0]).classify("t", context=_ctx("t"))
    assert (r.tier, r.score) == ("advanced", pytest.approx(1.0, abs=1e-6))
    r = mk([0, 0, 0, 0]).classify("t", context=_ctx("t"))  # uniforme: (0+1+2+3)/4/3 = 0.5
    assert (r.tier, r.score) == ("complex", pytest.approx(0.5))
    # reordered labels: class 0 is "advanced"
    c = _fake_clf(FakeSession([[9.0, 0, 0, 0]]), tmp_path, output="logits",
                  labels=("advanced", "complex", "medium", "simple"))
    assert c.classify("t", context=_ctx("t")).tier == "advanced"
    # labels incompatible with the number of logits → failure → heuristic
    bad = _fake_clf(FakeSession([[1.0, 2.0]]), tmp_path, output="logits")
    assert bad.classify("t", context=_ctx("t")).source == "heuristic_fallback"


def test_score_to_tier_boundaries() -> None:
    thr = (0.15, 0.35, 0.60)
    assert [score_to_tier(s, thr) for s in (0.0, 0.1499, 0.15, 0.3499, 0.35, 0.5999, 0.60, 1.0)] == [
        "simple", "simple", "medium", "medium", "complex", "complex", "advanced", "advanced"]


# ── ONNX: falhas, timeout e circuito ─────────────────────────────────────────


def test_timeout_falls_back_to_heuristic_and_abandons_the_result(tmp_path: Path) -> None:
    release = threading.Event()

    def slow() -> list[Any]:
        release.wait(5)
        return [np.asarray([0.9])]

    c = _fake_clf(FakeSession(fn=slow), tmp_path, timeout_ms=50)
    msgs = COMPLEX
    t0 = time.perf_counter()
    r = c.classify("analise ```x```", context=ClassifierContext(msgs))
    assert time.perf_counter() - t0 < 2
    release.set()
    ref = classify_turn(msgs)
    assert (r.source, r.tier, r.domain, r.version) == ("heuristic_fallback", ref.tier, ref.domain, HEURISTIC_VERSION)
    assert (c.failures, c.timeouts) == (1, 1) and "TimeoutError" in (c.last_error or "")


def test_exception_falls_back_and_never_raises(tmp_path: Path) -> None:
    def boom() -> list[Any]:
        raise RuntimeError("kaboom")

    c = _fake_clf(FakeSession(fn=boom), tmp_path)
    r = c.classify("oi", context=ClassifierContext(SIMPLE))
    assert r.source == "heuristic_fallback" and r.tier == classify_turn(SIMPLE).tier
    assert c.failures == 1 and "kaboom" in (c.last_error or "")


def test_missing_model_file_falls_back(tmp_path: Path) -> None:
    c = OnnxClassifier(str(tmp_path / "nope.onnx"), cache_ttl=0)
    r = c.classify("oi", context=ClassifierContext(SIMPLE))
    assert r.source == "heuristic_fallback" and not c.loaded and "not found" in (c.last_error or "")


def test_corrupt_model_file_falls_back(tmp_path: Path) -> None:
    bad = tmp_path / "bad.onnx"
    bad.write_bytes(b"not an onnx model")
    c = OnnxClassifier(str(bad), cache_ttl=0)
    assert c.classify("oi", context=ClassifierContext(SIMPLE)).source == "heuristic_fallback"


def test_missing_tokenizer_file_falls_back(tmp_path: Path) -> None:
    c = _fake_clf(FakeSession([0.5]), tmp_path, tokenizer_path=str(tmp_path / "no-tok.json"))
    assert c.classify("oi", context=ClassifierContext(SIMPLE)).source == "heuristic_fallback"


def test_empty_text_is_not_a_failure(tmp_path: Path) -> None:
    sess = FakeSession([0.5])
    c = _fake_clf(sess, tmp_path)
    r = c.classify("  ", context=ClassifierContext([]))
    assert r.tier == "simple" and sess.calls == 0 and c.failures == 0


def test_circuit_opens_after_five_failures_and_recovers(tmp_path: Path) -> None:
    now = [1000.0]
    state = {"fail": True}

    def maybe() -> list[Any]:
        if state["fail"]:
            raise RuntimeError("down")
        return [np.asarray([0.5])]

    sess = FakeSession(fn=maybe)
    c = _fake_clf(sess, tmp_path, clock=lambda: now[0])
    for i in range(FAILURE_THRESHOLD):
        assert not c.circuit_open
        assert c.classify(f"t{i}", context=ClassifierContext(SIMPLE)).source == "heuristic_fallback"
    assert c.circuit_open and c.failures == FAILURE_THRESHOLD
    calls = sess.calls
    r = c.classify("novo", context=ClassifierContext(SIMPLE))  # aberto: nem tenta
    assert r.source == "heuristic_fallback" and sess.calls == calls and c.failures == FAILURE_THRESHOLD
    now[0] += CIRCUIT_OPEN_SECS - 1
    assert c.circuit_open
    now[0] += 2  # half-open: one attempt; failed → reopens right on the 1st
    c.classify("y1", context=ClassifierContext(SIMPLE))
    assert sess.calls == calls + 1 and c.circuit_open
    now[0] += CIRCUIT_OPEN_SECS + 1
    state["fail"] = False  # o modelo voltou
    r = c.classify("y2", context=ClassifierContext(SIMPLE))
    assert r.source == "onnx" and not c.circuit_open and c.status()["consecutive_failures"] == 0


def test_success_resets_consecutive_failures(tmp_path: Path) -> None:
    seq = iter([True, True, False, True, True, True, True, True])

    def fn() -> list[Any]:
        if next(seq):
            raise RuntimeError("x")
        return [np.asarray([0.5])]

    c = _fake_clf(FakeSession(fn=fn), tmp_path)
    for i in range(7):
        c.classify(f"t{i}", context=ClassifierContext(SIMPLE))
    assert not c.circuit_open  # never 5 IN A ROW


def test_repeated_text_is_served_from_cache(tmp_path: Path) -> None:
    sess = FakeSession([0.5])
    c = _fake_clf(sess, tmp_path, cache_ttl=30)
    a = c.classify("mesmo", context=_ctx("mesmo"))
    b = c.classify("mesmo", context=_ctx("mesmo"))
    assert a == b and sess.calls == 1


def test_invalid_output_kind_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        OnnxClassifier(str(tmp_path / "m.onnx"), output="softmax")


# ── version (RT-026) ──────────────────────────────────────────────────────


def test_version_changes_with_thresholds_labels_and_artifact(tiny_model: Path) -> None:
    base = OnnxClassifier(str(tiny_model)).version
    assert base == OnnxClassifier(str(tiny_model)).version and base.startswith("onnx-")
    assert OnnxClassifier(str(tiny_model), thresholds=(0.2, 0.4, 0.7)).version != base
    assert OnnxClassifier(str(tiny_model), labels=("a", "b", "c", "d")).version != base
    assert OnnxClassifier(str(tiny_model), output="logits").version != base
    tiny_model.write_bytes(tiny_onnx_bytes() + b"\x00")  # artefato novo (tamanho/mtime)
    assert OnnxClassifier(str(tiny_model)).version != base


# ── config ───────────────────────────────────────────────────────────────────


def test_classifier_config_defaults_and_parsing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    d = ClassifierConfig()
    assert (d.implementation, d.thresholds, d.timeout_ms, d.shadow_compare) == ("heuristic", (0.15, 0.35, 0.60), 500, False)
    assert ClassifierConfig.from_raw("lixo") == d and ClassifierConfig.from_raw({"implementation": "gpt"}) == d
    monkeypatch.setenv("NEXUS_PLATFORM_HOME", str(tmp_path))
    assert PlatformConfig.load().classifier == d
    (tmp_path / "platform.toml").write_text(
        '[routing.classifier]\nimplementation = "onnx"\nmodel_path = "/m/x.onnx"\n'
        'tokenizer_path = "/m/tokenizer.json"\ninput_names = ["ids", "mask"]\noutput = "logits"\n'
        'labels = ["simple","medium","complex","advanced"]\ntimeout_ms = 120\nshadow_compare = true\n'
        "[routing.classifier.thresholds]\nsimple = 0.1\nmedium = 0.3\ncomplex = 0.5\n",
        encoding="utf-8",
    )
    c = PlatformConfig.load().classifier
    assert (c.implementation, c.model_path, c.tokenizer_path, c.input_names) == ("onnx", "/m/x.onnx", "/m/tokenizer.json", ("ids", "mask"))
    assert (c.output, c.thresholds, c.timeout_ms, c.shadow_compare) == ("logits", (0.1, 0.3, 0.5), 120, True)
    # thresholds out of order and a false-positive boolean are rejected
    bad = ClassifierConfig.from_raw({"thresholds": {"simple": 0.9, "medium": 0.2}, "shadow_compare": "yes"})
    assert bad.thresholds == d.thresholds and bad.shadow_compare is False


def test_registry_is_keyed_by_config_and_defaults_to_heuristic() -> None:
    assert get_runtime(None) is get_runtime(ClassifierConfig())
    rt = get_runtime(ClassifierConfig(implementation="onnx", model_path="/nope.onnx", timeout_ms=50))
    assert rt is not get_runtime(None) and rt.version.startswith("onnx-")
    assert get_runtime(None).version == HEURISTIC_VERSION


def test_onnx_implementation_without_model_path_serves_heuristic() -> None:
    rt = ClassifierRuntime(ClassifierConfig(implementation="onnx"))
    assert rt.version == HEURISTIC_VERSION and rt.classify(SIMPLE).source == "heuristic"
    assert "not usable" in rt.status()["last_error"]


def test_runtime_never_raises_even_if_served_classifier_crashes() -> None:
    class Boom:
        name, version = "onnx", "onnx-x"

        def classify(self, *_a: Any, **_k: Any) -> Any:
            raise RuntimeError("bug")

    rt = ClassifierRuntime(ClassifierConfig())
    rt.served = Boom()  # type: ignore[assignment]
    r = rt.classify(COMPLEX)
    assert r.tier == classify_turn(COMPLEX).tier and r.source == "heuristic"


# ── DB: colunas idempotentes ─────────────────────────────────────────────────


def test_columns_added_idempotently_to_an_old_database(tmp_path: Path) -> None:
    import sqlite3

    db = tmp_path / "platform.db"
    PlatformStore(db)
    conn = sqlite3.connect(db)
    conn.execute("ALTER TABLE session_routing_state DROP COLUMN classifier_version")
    for col in ("classifier", "classifier_score", "classifier_tier", "classifier_shadow_tier", "classifier_shadow_score"):
        conn.execute(f"ALTER TABLE routing_decisions DROP COLUMN {col}")
    conn.commit()
    conn.close()
    for _ in range(2):  # boot duas vezes: no-op na segunda
        store = PlatformStore(db)
    cols = lambda t: {r["name"] for r in store._conn.execute(f"PRAGMA table_info({t})")}  # noqa: E731
    assert "classifier_version" in cols("session_routing_state")
    assert {"classifier", "classifier_score", "classifier_tier", "classifier_shadow_tier", "classifier_shadow_score"} <= cols("routing_decisions")
    store.upsert_session_routing("u", "s", "auto", selected_model="m", classifier_version="v1")
    assert store.get_session_routing("u", "s", "auto")["classifier_version"] == "v1"
    store.upsert_session_routing("u", "s", "auto", selected_model="m")
    assert store.get_session_routing("u", "s", "auto")["classifier_version"] == ""


# ── integration in the proxy ──────────────────────────────────────────────


def _onnx_cfg(model: Path, **kw: Any) -> ClassifierConfig:
    kw.setdefault("input_names", ("input_ids",))
    return ClassifierConfig(implementation="onnx", model_path=str(model), **kw)


async def test_routing_decision_records_heuristic_classifier(tmp_path: Path) -> None:
    p = _tiered(tmp_path, _Up())
    await _call(p, COMPLEX, session=None)
    (row,) = _rows(p)
    assert row["classifier"] == f"heuristic:{HEURISTIC_VERSION}"
    assert row["classifier_score"] is None and row["classifier_tier"] == row["tier"] == "complex"
    assert row["classifier_shadow_tier"] is None and row["classifier_shadow_score"] is None


async def test_routing_decision_records_onnx_classifier_and_score(tmp_path: Path, tiny_model: Path) -> None:
    p = _tiered(tmp_path, _Up())
    p.config.classifier = _onnx_cfg(tiny_model)
    await _call(p, SIMPLE, session=None)  # "oi" → ids 111,105 → 0.42 → complex
    (row,) = _rows(p)
    assert row["classifier"] == f"onnx:{get_runtime(p.config.classifier).version}"
    assert row["classifier_score"] == pytest.approx(108 / 256, abs=1e-4)
    assert (row["tier"], row["policy"], row["model"]) == ("complex", "performance", "smart")


async def test_onnx_failure_serves_heuristic_decision_and_records_it(tmp_path: Path) -> None:
    p = _tiered(tmp_path, _Up())
    p.config.classifier = ClassifierConfig(implementation="onnx", model_path=str(tmp_path / "gone.onnx"))
    r = await _call(p, SIMPLE, session=None)
    assert r.status_code == 200
    (row,) = _rows(p)
    assert (row["tier"], row["model"]) == ("simple", "cheap")  # heuristic decision
    assert row["classifier"] == f"heuristic:{HEURISTIC_VERSION}" and row["classifier_score"] is None
    assert get_runtime(p.config.classifier).status()["failures"] >= 1


async def test_affinity_row_stores_classifier_version(tmp_path: Path) -> None:
    p = _tiered(tmp_path, _Up())
    await _call(p, SIMPLE)
    assert p.store.get_session_routing("u1", "s1", "auto")["classifier_version"] == HEURISTIC_VERSION


async def test_changed_classifier_version_invalidates_affinity_row(tmp_path: Path, tiny_model: Path) -> None:
    up = _Up()
    p = _tiered(tmp_path, up)
    await _call(p, SIMPLE)
    await _call(p, SIMPLE)  # control: same version → affinity
    assert [r["route_source"] for r in _rows(p)] == ["classified", "affinity"]
    assert up.models == ["cheap", "cheap"]
    # classifier swap: the stored row (heuristic-1) is no longer valid, even
    # with the "ratchet" tier not having risen
    p.config.classifier = _onnx_cfg(tiny_model)
    await _call(p, SIMPLE)
    last = _rows(p)[-1]
    assert last["route_source"] == "classified" and last["model"] == "smart"
    version = get_runtime(p.config.classifier).version
    assert p.store.get_session_routing("u1", "s1", "auto")["classifier_version"] == version
    await _call(p, SIMPLE)  # stable version again → affinity
    assert _rows(p)[-1]["route_source"] == "affinity"
    # changing thresholds changes the version and invalidates again
    p.config.classifier = _onnx_cfg(tiny_model, thresholds=(0.5, 0.6, 0.9))
    await _call(p, SIMPLE)
    assert _rows(p)[-1]["route_source"] == "classified"


async def test_legacy_row_without_version_counts_as_heuristic(tmp_path: Path) -> None:
    p = _tiered(tmp_path, _Up())
    p.store.upsert_session_routing("u1", "s1", "auto", selected_model="smart", tier="complex", domain="general",
                                   effective_policy="performance")  # row from before phase 5
    await _call(p, COMPLEX)
    assert _rows(p)[-1]["route_source"] == "affinity"


async def test_onnx_fallback_turn_does_not_invalidate_affinity(tmp_path: Path, tiny_model: Path) -> None:
    p = _tiered(tmp_path, _Up())
    cfg = _onnx_cfg(tiny_model)
    p.config.classifier = cfg
    await _call(p, SIMPLE)
    rt = get_runtime(cfg)
    assert rt.served.loaded
    rt.served._session = SimpleNamespace(run=lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("x")))
    await _call(p, [{"role": "user", "content": "outra coisa qualquer"}])  # ONNX falha neste turno
    assert _rows(p)[-1]["route_source"] == "affinity"  # the CONFIGURED version did not change


# ── modo sombra ──────────────────────────────────────────────────────────────


def _wait(cond: Any, secs: float = 5.0) -> bool:
    end = time.time() + secs
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


async def test_shadow_compare_records_onnx_tier_without_changing_served_decision(tmp_path: Path, tiny_model: Path) -> None:
    plain_up, shadow_up = _Up(), _Up()
    plain = _tiered(tmp_path / "plain", plain_up)
    sh = _tiered(tmp_path / "sh", shadow_up)
    cfg = ClassifierConfig(model_path=str(tiny_model), input_names=("input_ids",), shadow_compare=True)
    sh.config.classifier = cfg
    rt = get_runtime(cfg)
    assert rt.shadow is not None and rt.version == HEURISTIC_VERSION

    for msgs in (SIMPLE, COMPLEX):
        await _call(plain, msgs, session=None)
        await _call(sh, msgs, session=None)  # 1ª rodada dispara a sombra
        assert _wait(lambda m=msgs: rt.shadow_result(m) is not None)
        await _call(sh, msgs, session=None)  # the 2nd already finds the result ready
        await _call(plain, msgs, session=None)

    assert shadow_up.models == plain_up.models  # served model identical
    ps, ss = _rows(plain), _rows(sh)
    assert [(r["tier"], r["model"], r["policy"]) for r in ss[0::2]] == [(r["tier"], r["model"], r["policy"]) for r in ps[0::2]]
    assert all(r["classifier_shadow_tier"] is None for r in ps)
    done = [r for r in ss if r["classifier_shadow_tier"] is not None]
    assert len(done) >= 2 and all(r["classifier"] == f"heuristic:{HEURISTIC_VERSION}" for r in ss)
    simple_row = next(r for r in ss if r["tier"] == "simple" and r["classifier_shadow_tier"])
    assert simple_row["classifier_shadow_tier"] == "complex"  # "oi" → 0.42 in the toy model
    assert simple_row["classifier_shadow_score"] == pytest.approx(108 / 256, abs=1e-4)


def test_shadow_queue_is_bounded_and_never_blocks(tmp_path: Path) -> None:
    gate = threading.Event()
    cfg = ClassifierConfig(model_path=str(tmp_path / "x.onnx"), shadow_compare=True)
    rt = ClassifierRuntime(cfg)
    rt.shadow = _fake_clf(FakeSession(fn=lambda: (gate.wait(5), [np.asarray([0.5])])[1]), tmp_path, timeout_ms=10_000)
    t0 = time.perf_counter()
    for i in range(clf_mod._SHADOW_QUEUE_MAX + 40):
        rt.classify([{"role": "user", "content": f"pergunta número {i} " * 20}])
    assert time.perf_counter() - t0 < 2  # nothing blocked the request path
    assert rt.shadow_dropped > 0
    gate.set()


def test_shadow_failure_records_nothing(tmp_path: Path) -> None:
    cfg = ClassifierConfig(model_path=str(tmp_path / "missing.onnx"), shadow_compare=True)
    rt = get_runtime(cfg)
    rt.classify(SIMPLE)
    assert _wait(lambda: rt.shadow.failures >= 1)  # type: ignore[union-attr]
    assert rt.shadow_result(SIMPLE) is None


def test_no_shadow_without_flag_or_model_path(tmp_path: Path) -> None:
    assert ClassifierRuntime(ClassifierConfig(model_path="/x.onnx")).shadow is None
    assert ClassifierRuntime(ClassifierConfig(shadow_compare=True)).shadow is None


# ── admin ────────────────────────────────────────────────────────────────────


def test_admin_status_reports_heuristic_classifier(tmp_path: Path) -> None:
    p = _tiered(tmp_path, _Up())
    out = routes_routing.routing_status(_areq(p))
    assert {"shadow", "max_total_attempts", "retention_days"} <= set(out)
    assert out["classifier"] == {
        "implementation": "heuristic", "name": "heuristic", "version": HEURISTIC_VERSION,
        "loaded": True, "circuit_open": False, "failures": 0, "avg_latency_ms": None, "last_error": None,
        "configured_implementation": "heuristic", "fallback_active": False, "fallback_reason": None,
        "source": "toml", "override": None,
    }


def test_admin_status_reports_onnx_lifecycle(tmp_path: Path, tiny_model: Path) -> None:
    p = _tiered(tmp_path, _Up())
    p.config.classifier = _onnx_cfg(tiny_model, timeout_ms=2000)
    st = routes_routing.routing_status(_areq(p))["classifier"]
    assert (st["implementation"], st["name"], st["loaded"], st["failures"]) == ("onnx", "onnx", False, 0)
    assert st["version"].startswith("onnx-") and st["circuit_open"] is False and st["last_error"] is None
    rt = get_runtime(p.config.classifier)
    rt.classify(SIMPLE)
    st = routes_routing.routing_status(_areq(p))["classifier"]
    assert st["loaded"] is True and st["avg_latency_ms"] > 0
    rt.served._open_until = time.monotonic() + 30  # circuito aberto
    rt.served.last_error = "boom"
    st = routes_routing.routing_status(_areq(p))["classifier"]
    assert st["circuit_open"] is True and st["last_error"] == "boom"


def test_admin_summary_classifier_shadow_counts(tmp_path: Path) -> None:
    p = _tiered(tmp_path, _Up())
    s = p.store
    s.insert_routing_decision(user_id="u1", tier="simple", classifier_tier="simple", classifier_shadow_tier="simple")
    s.insert_routing_decision(user_id="u1", tier="simple", classifier_tier="simple", classifier_shadow_tier="complex")
    s.insert_routing_decision(user_id="u1", tier="complex", classifier_shadow_tier="complex")  # row without classifier_tier
    s.insert_routing_decision(user_id="u1", tier="simple")  # no shadow: out of the count
    out = routes_routing.routing_summary(_areq(p), days=7)
    assert out["classifier_shadow"] == {"compared": 3, "agree": 2, "disagree": 1}
    assert out["shadow"] == {"compared": 0, "agree": 0, "disagree": 0} and out["total"] == 4


# ── benchmark ────────────────────────────────────────────────────────────────


def _bench() -> Any:
    spec = importlib.util.spec_from_file_location("classifier_benchmark", ROOT / "scripts" / "classifier_benchmark.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod


def test_sample_dataset_is_well_formed() -> None:
    rows = _bench().load_dataset(SAMPLE)
    assert 25 <= len(rows) <= 60
    cats = {r["category"] for r in rows}
    assert {"general", "writing", "coding", "research", "planning", "tool_calling", "followup", "multilingual"} <= cats
    assert any(r["requires"].get("local_only") for r in rows) and any(r["requires"].get("vision") for r in rows)


def test_benchmark_runs_on_sample_and_reports_gates(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rc = _bench().main(["--dataset", str(SAMPLE), "--toml", str(tmp_path / "none.toml")])
    out = capsys.readouterr().out
    assert rc == 0
    for needle in ("== heuristic", "within-1", "confusion", "p50=", "p95=", "hard-constraint violations = 0",
                   "local-only privacy violations = 0", "smoke test", "REQUIRES the full dataset", "ONNX: not configured"):
        assert needle in out, needle
    assert "coding" in out and "multilingual" in out


def test_benchmark_runs_onnx_when_configured(tmp_path: Path, tiny_model: Path, capsys: pytest.CaptureFixture[str]) -> None:
    toml = tmp_path / "platform.toml"
    toml.write_text(f'[routing.classifier]\nimplementation = "onnx"\nmodel_path = "{tiny_model}"\ninput_names = ["input_ids"]\n',
                    encoding="utf-8")
    assert _bench().main(["--dataset", str(SAMPLE), "--toml", str(toml)]) == 0
    out = capsys.readouterr().out
    assert "== onnx (onnx-" in out and "onnx failures=0 timeouts=0" in out


def test_benchmark_counts_onnx_failures(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    toml = tmp_path / "platform.toml"
    toml.write_text(f'[routing.classifier]\nimplementation = "onnx"\nmodel_path = "{tmp_path}/absent.onnx"\n', encoding="utf-8")
    assert _bench().main(["--dataset", str(SAMPLE), "--toml", str(toml)]) == 0  # fallback keeps the hard gates
    out = capsys.readouterr().out
    assert "onnx failures=" in out and "onnx failures=0" not in out


def test_benchmark_gates_fire_on_a_wrong_choice(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    bench = _bench()
    catalog = bench._fake_catalog()
    cheap_cloud = next(c for c in catalog if c.entry.name == "cloud-cheap")
    row = {"id": "x", "category": "general", "messages": [{"role": "user", "content": "oi"}],
           "expected_tier": "simple", "requires": {"local_only": True, "vision": True, "reasoning": True}}
    # correct rank: nothing eligible (no local with vision) → fail-closed, no violation
    assert bench._violations(row, "simple", "general", catalog) == []
    # a ranking that picked cheap cloud would violate the three requirements
    monkeypatch.setattr(bench, "rank", lambda *_a, **_k: [SimpleNamespace(entry=cheap_cloud.entry, discarded=None)])
    assert bench._violations(row, "simple", "general", catalog) == ["vision", "reasoning", "local_only"]
    assert bench.main(["--dataset", str(SAMPLE), "--toml", "/nonexistent.toml"]) == 1
    assert "[FAIL] local-only privacy violations" in capsys.readouterr().out


@pytest.mark.parametrize(
    "standalone",
    [
        "olá",
        "Oi, tudo bem?",
        "hello there",
        "Hola, buenas tardes",
        "Me explique em duas frases o que é um índice de banco de dados.",
        "quais skills você tem?",
        "Summarize this paragraph in one sentence, please.",
    ],
)
def test_standalone_messages_do_not_inherit_context(standalone: str) -> None:
    """A complete request/greeting does NOT pull in the previous conversation: otherwise an "olá"
    after a heavy task would inherit its difficulty."""
    assert not ContextAnalyzer.looks_like_follow_up(standalone)
    msgs = [{"role": "user", "content": "compare ```x``` e analise"},
            {"role": "assistant", "content": "ok"}, {"role": "user", "content": standalone}]
    assert select_text(msgs) == standalone


@pytest.mark.parametrize("follow", ["y si es enorme?", "sí", "vale", "continúa", "dale", "pero el costo?"])
def test_spanish_follow_up_cues_inherit_context(follow: str) -> None:
    assert ContextAnalyzer.looks_like_follow_up(follow)


# ── selector via the Admin panel (override in global_settings) ──────────


def _db_file(p: Any) -> Path:
    return Path(p.store._conn.execute("PRAGMA database_list").fetchone()[2])


def _put(p: Any, body: dict[str, Any], role: str | None = "master") -> dict[str, Any]:
    return routes_routing.set_classifier(_areq(p, role), body)


def test_put_requires_master(tmp_path: Path) -> None:
    from nexus_platform_server.errors import ApiProblem

    p = _tiered(tmp_path, _Up())
    for role, status in (("user", 403), (None, 401)):
        with pytest.raises(ApiProblem) as e:
            _put(p, {"implementation": "heuristic"}, role)
        assert e.value.status_code == status
    with pytest.raises(ApiProblem) as e:
        routes_routing.reset_classifier(_areq(p, "user"))
    assert e.value.status_code == 403
    assert p.store.get_global_setting(clf_mod.OVERRIDE_KEY) is None


@pytest.mark.parametrize(
    "body",
    [
        {"implementation": "magic"},
        {},
        {"implementation": "onnx"},  # without model_path
        {"implementation": "onnx", "model_path": "relativo.onnx"},
        {"implementation": "onnx", "model_path": "/nao/existe.onnx"},
        {"implementation": "heuristic", "timeout_ms": 1},
        {"implementation": "spawn_router", "auto_download": "sim"},
    ],
)
def test_put_rejects_invalid(tmp_path: Path, body: dict[str, Any]) -> None:
    from nexus_platform_server.errors import ApiProblem

    p = _tiered(tmp_path, _Up())
    with pytest.raises(ApiProblem) as e:
        _put(p, body)
    assert e.value.status_code == 422
    assert p.store.get_global_setting(clf_mod.OVERRIDE_KEY) is None


def test_put_rejects_wrong_extension_and_bad_thresholds(tmp_path: Path, tiny_model: Path) -> None:
    from nexus_platform_server.errors import ApiProblem

    txt = tmp_path / "m.txt"
    txt.write_bytes(b"x")
    p = _tiered(tmp_path, _Up())
    for body in (
        {"implementation": "onnx", "model_path": str(txt)},
        {"implementation": "onnx", "model_path": str(tiny_model), "tokenizer_path": str(tmp_path / "x.json")},
        {"implementation": "onnx", "model_path": str(tiny_model), "output": "bad"},
        {"implementation": "onnx", "model_path": str(tiny_model),
         "thresholds": {"simple": 0.9, "medium": 0.5, "complex": 0.6}},
    ):
        with pytest.raises(ApiProblem) as e:
            _put(p, body)
        assert e.value.status_code == 422


def test_put_onnx_switches_classifier_and_delete_restores_toml(tmp_path: Path, tiny_model: Path) -> None:
    p = _tiered(tmp_path, _Up())
    assert routes_routing.routing_status(_areq(p))["classifier"]["source"] == "toml"
    st = _put(p, {"implementation": "onnx", "model_path": str(tiny_model),
                  "input_names": ["input_ids"], "timeout_ms": 2000})["classifier"]
    assert (st["implementation"], st["source"], st["fallback_active"]) == ("onnx", "panel", False)
    assert st["override"]["model_path"] == str(tiny_model)
    assert clf_mod.effective_classifier_cfg(p).implementation == "onnx"
    assert p.config.classifier == ClassifierConfig()  # the TOML was not mutated
    st = routes_routing.reset_classifier(_areq(p))["classifier"]
    assert (st["implementation"], st["source"], st["override"]) == ("heuristic", "toml", None)
    assert p.store.get_global_setting(clf_mod.OVERRIDE_KEY) is None


def test_put_heuristic_overrides_toml_onnx(tmp_path: Path, tiny_model: Path) -> None:
    p = _tiered(tmp_path, _Up())
    p.config.classifier = _onnx_cfg(tiny_model, shadow_compare=True)
    assert routes_routing.routing_status(_areq(p))["classifier"]["implementation"] == "onnx"
    st = _put(p, {"implementation": "heuristic"})["classifier"]
    assert st["implementation"] == "heuristic" and "shadow" not in st
    assert clf_mod.effective_classifier_cfg(p).shadow_compare is False


def test_override_propagates_to_other_process_after_ttl(tmp_path: Path, tiny_model: Path) -> None:
    """Two processes = two connections to the same DB: the other only sees the override
    after the TTL (or `fresh`); no restart."""
    p = _tiered(tmp_path, _Up())
    other = SimpleNamespace(store=PlatformStore(_db_file(p)), config=p.config)
    assert clf_mod.effective_classifier_cfg(other).implementation == "heuristic"
    _put(p, {"implementation": "onnx", "model_path": str(tiny_model)})
    assert clf_mod.effective_classifier_cfg(other).implementation == "heuristic"  # still in cache
    other.store._clf_override_cache = (time.monotonic() - 60, None)  # TTL vencido
    assert clf_mod.effective_classifier_cfg(other).implementation == "onnx"


def test_override_survives_new_store(tmp_path: Path, tiny_model: Path) -> None:
    p = _tiered(tmp_path, _Up())
    _put(p, {"implementation": "onnx", "model_path": str(tiny_model)})
    reopened = SimpleNamespace(store=PlatformStore(_db_file(p)), config=p.config)
    assert clf_mod.effective_classifier_cfg(reopened).model_path == str(tiny_model)


def test_status_reports_fallback_when_configured_model_is_unusable(tmp_path: Path, tiny_model: Path) -> None:
    p = _tiered(tmp_path, _Up())
    _put(p, {"implementation": "onnx", "model_path": str(tiny_model), "input_names": ["input_ids"]})
    rt = get_runtime(clf_mod.effective_classifier_cfg(p))
    rt.served._open_until = time.monotonic() + 30  # circuito aberto
    rt.served.last_error = "boom"
    st = routes_routing.routing_status(_areq(p))["classifier"]
    assert st["fallback_active"] is True and st["fallback_reason"] == "boom"
    assert rt.classify(SIMPLE).label.startswith("heuristic")  # serves the deterministic one


async def test_gateway_uses_panel_override_and_version_invalidates_affinity(
    tmp_path: Path, tiny_model: Path
) -> None:
    p = _tiered(tmp_path, _Up())
    await _call(p, SIMPLE)
    await _call(p, SIMPLE)
    assert [r["route_source"] for r in _rows(p)] == ["classified", "affinity"]
    _put(p, {"implementation": "onnx", "model_path": str(tiny_model), "input_names": ["input_ids"]})
    await _call(p, SIMPLE)
    last = _rows(p)[-1]
    assert last["route_source"] == "classified" and last["classifier"].startswith("onnx:")


# ── affinity_reason ──────────────────────────────────────────────────────────


async def test_affinity_reason_recorded_and_summarized(tmp_path: Path) -> None:
    p = _tiered(tmp_path, _Up())
    await _call(p, SIMPLE)  # classified
    await _call(p, SIMPLE)  # mensagem nova, mesmo tier
    await _call(p, TOOL_LOOP)  # tool loop
    rows = _rows(p)
    assert [r["route_source"] for r in rows] == ["classified", "affinity", "affinity"]
    assert [r["affinity_reason"] for r in rows] == [None, "same_or_lower_tier", "tool_loop"]
    s = routes_routing.routing_summary(_areq(p), days=7)
    assert s["by_affinity_reason"] == {"same_or_lower_tier": 1, "tool_loop": 1}
