# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Pluggable complexity classifier (NAIE phase 5, spec §5 and RT-026).

- `TurnClassifier` (Protocol): texto selecionado + contexto → `ClassifierResult`.
- `HeuristicClassifier`: wraps `policies.classify_turn`, judging the SAME
  window the ONNX sees (`select_text`), version "heuristic-3". It is the DEFAULT and the
  fallback for every failure.
- `OnnxClassifier`: OPTIONAL, generic and configured upgrade — no model is
  downloaded or shipped; artifact, tokenizer, I/O names, labels and thresholds
  belong to the operator. The ONNX only decides COMPLEXITY (tier); the domain always
  comes from the heuristic. Any exception/timeout/missing file returns the
  heuristic result for that request; 5 consecutive failures open a
  60 s circuit (heuristic only). Never raises on the request path.
- `ContextAnalyzer.select_text`: the only text that reaches the classifier
  (never tool output or system prompt).
- `ClassifierRuntime`/`get_runtime`: module-level registry, built from the
  config and reused; runs shadow mode (ONNX off the request path).

ONNX input: with `tokenizer_path` (tokenizer.json, `tokenizers` lib) the ids
come from the tokenizer; without it, they come from the UTF-8 bytes of the text (generic and
deterministic). `input_names[0]` receives the ids, `[1]` the attention mask and
`[2]` the type ids (zeros); int64 tensors [1, L].

Test seam: `OnnxClassifier(session_factory=...)` — callable(model_path) →
object with `.run(None, feeds) -> list[array]` (default: onnxruntime CPU)."""

from __future__ import annotations

import hashlib
import logging
import queue
import re
import threading
import time
from collections import OrderedDict, deque
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable, NamedTuple, Protocol, runtime_checkable

from platform_core.turn_note import split as split_note

from .config import ClassifierConfig
from .policies import TIERS, TurnSignal, classify_turn, message_texts

_log = logging.getLogger(__name__)

HEURISTIC_VERSION = "heuristic-3"  # 3: programming terms (script/python/sql…) beat "escreva/write"; 2: judges the select_text window
FAILURE_THRESHOLD = 5  # consecutive failures that open the circuit
CIRCUIT_OPEN_SECS = 60.0
_CACHE_TTL_SECS = 30.0
_CACHE_MAX = 64
_MAX_INFLIGHT = 4  # inferences abandoned by timeout don't pile up without a cap
_SHADOW_QUEUE_MAX = 32
_SHADOW_RESULTS_MAX = 256

SOURCE_HEURISTIC = "heuristic"
SOURCE_ONNX = "onnx"
SOURCE_FALLBACK = "heuristic_fallback"  # the ONNX failed/was in an open circuit/not ready


@dataclass(frozen=True)
class ClassifierContext:
    """What the classifier may use besides the selected text. `messages`
    is the conversation (without system) and serves as a fallback when there is no user turn."""

    messages: Any = None


class ClassifierResult(NamedTuple):
    tier: str
    domain: str | None
    score: float | None
    source: str
    version: str
    latency_ms: float

    @property
    def name(self) -> str:
        return "onnx" if self.source == SOURCE_ONNX else "heuristic"

    @property
    def label(self) -> str:
        """`name:version` — what the audit trail records."""
        return f"{self.name}:{self.version}"

    @property
    def signal(self) -> TurnSignal:
        return TurnSignal(self.domain or "general", self.tier)


@runtime_checkable
class TurnClassifier(Protocol):
    name: str
    version: str

    def classify(self, text: str, *, context: ClassifierContext) -> ClassifierResult: ...


# --- ContextAnalyzer ----------------------------------------------------------

_SHORT_CHARS = 12  # only VERY short messages inherit context without a continuation trigger
_PREV_USER_MAX = 600
_TRACE_MAX = 160
_FOLLOW_UP_RE = re.compile(
    r"^\W*(?:e\s+se\b|e\s+tamb[eé]m\b|e\s+ent[aã]o\b|e\s+quanto\b|"
    r"continue\b|continua\b|prossiga\b|siga\b|ok\b|okay\b|certo\b|beleza\b|"
    r"sim\b|isso\b|isto\b|disso\b|nisso\b|esse\b|essa\b|esses\b|essas\b|"
    r"aquele\b|aquela\b|ele\b|ela\b|eles\b|elas\b|mas\b|ent[aã]o\b|agora\b|"
    r"tamb[eé]m\b|"
    r"and\b|also\b|but\b|then\b|now\b|yes\b|yeah\b|continue\b|go on\b|"
    r"it\b|that\b|this\b|those\b|these\b|they\b|them\b|he\b|she\b|"
    r"what about\b|how about\b|same\b|"
    r"y\s+si\b|y\s+tambi[eé]n\b|s[ií]\b|vale\b|dale\b|contin[uú]a\b|sigue\b|"
    r"entonces\b|tambi[eé]n\b|eso\b|esto\b|ese\b|esa\b|pero\b|ahora\b)",
    re.IGNORECASE,
)
# Greetings are complete requests, not continuations: "olá" after a
# heavy conversation does not inherit its difficulty.
_GREETING_RE = re.compile(
    r"^\W*(?:ol[aá]|oi|opa|hello|hi|hey|hola|buenas|bom dia|boa tarde|boa noite|"
    r"good (?:morning|afternoon|evening)|buenos d[ií]as)\b",
    re.IGNORECASE,
)


def _text_of(msg: Any) -> str:
    """Text of a user/assistant message; tool and system messages never get in."""
    if not isinstance(msg, dict) or msg.get("role") not in ("user", "assistant"):
        return ""
    return split_note(message_texts([msg]).rstrip())[0].strip()


class ContextAnalyzer:
    """Decides WHICH part of the conversation the classifier sees."""

    @staticmethod
    def looks_like_follow_up(text: str) -> bool:
        if _GREETING_RE.match(text):
            return False
        return len(text) < _SHORT_CHARS or bool(_FOLLOW_UP_RE.match(text))

    @staticmethod
    def select_text(messages: Any, max_chars: int = 2000) -> str:
        """Last user turn; if short (< 200 chars) or a continuation
        ("and if…", "continue", "that"…), preceded by the previous user turn
        and a summary line of the previous assistant reply. No
        tool messages or system prompt. Size ≤ max_chars (the
        current request takes priority over context)."""
        if not isinstance(messages, list):
            return ""
        last_idx = next(
            (
                i
                for i in range(len(messages) - 1, -1, -1)
                if isinstance(messages[i], dict) and messages[i].get("role") == "user"
            ),
            None,
        )
        if last_idx is None:
            return ""
        last = _text_of(messages[last_idx])
        if not ContextAnalyzer.looks_like_follow_up(last):
            return last[:max_chars]

        prev_user = ""
        trace = ""
        for msg in reversed(messages[:last_idx]):
            if not isinstance(msg, dict):
                continue
            role = msg.get("role")
            if role == "assistant" and not trace and not prev_user:
                trace = " ".join(_text_of(msg).split())[:_TRACE_MAX]
            elif role == "user":
                prev_user = _text_of(msg)[:_PREV_USER_MAX]
                break
        parts = [p for p in (prev_user, f"[assistant: {trace}]" if trace else "") if p]
        prefix = "\n".join(parts)
        prefix = prefix[: max(0, max_chars // 3)]  # context never swallows the request
        text = f"{prefix}\n{last}" if prefix else last
        return text[:max_chars]


CONTEXT = ContextAnalyzer()


def select_text(messages: Any, max_chars: int = 2000) -> str:
    return ContextAnalyzer.select_text(messages, max_chars)


# --- heuristic ----------------------------------------------------------------


_HEURISTIC_MAX_CHARS = 20_000  # request size is a signal (> 2000 chars): don't cut at 2000


def _window(text: str, context: ClassifierContext) -> Any:
    """What the heuristic judges: the SAME window the ONNX sees (`select_text`: the
    current turn + short context only on continuations), never the whole
    conversation, but without the ONNX's 2000-char cut (request length is one
    of the signals). With no user turn, falls back to text/messages."""
    if isinstance(context.messages, list):
        wide = select_text(context.messages, _HEURISTIC_MAX_CHARS)
        if wide:
            return [{"role": "user", "content": wide}]
    if text:
        return [{"role": "user", "content": text}]
    return context.messages if isinstance(context.messages, list) else []


class HeuristicClassifier:
    """`policies.classify_turn` behind the pluggable interface. Judges the
    `select_text` window (the same one the ONNX sees), not the whole conversation."""

    name = "heuristic"
    version = HEURISTIC_VERSION

    def classify(self, text: str, *, context: ClassifierContext) -> ClassifierResult:
        t0 = time.perf_counter()
        sig = classify_turn(_window(text, context))
        return ClassifierResult(
            sig.tier,
            sig.domain,
            None,
            SOURCE_HEURISTIC,
            self.version,
            (time.perf_counter() - t0) * 1000.0,
        )


# --- ONNX ---------------------------------------------------------------------


def score_to_tier(score: float, thresholds: tuple[float, float, float]) -> str:
    s, m, c = thresholds
    if score < s:
        return "simple"
    if score < m:
        return "medium"
    if score < c:
        return "complex"
    return "advanced"


def _clamp01(x: float) -> float:
    return 0.0 if x != x else max(0.0, min(1.0, x))  # NaN → 0


def _default_session_factory(model_path: str) -> Any:
    try:
        import onnxruntime as ort
    except ImportError as exc:  # clear error: optional dependency missing
        raise RuntimeError("onnxruntime is not installed (required by the ONNX classifier)") from exc
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 1  # lightweight classifier: doesn't compete for CPU with the gateway
    return ort.InferenceSession(model_path, opts, providers=["CPUExecutionProvider"])


class OnnxClassifier:
    """Generic ONNX adapter (see module docstring). Thread-safe."""

    name = "onnx"

    def __init__(
        self,
        model_path: str,
        tokenizer_path: str | None = None,
        input_names: tuple[str, ...] = ("input_ids", "attention_mask"),
        output: str = "score",
        labels: tuple[str, ...] = TIERS,
        thresholds: tuple[float, float, float] = (0.15, 0.35, 0.60),
        max_tokens: int = 512,
        timeout_ms: int = 500,
        *,
        session_factory: Callable[[str], Any] | None = None,
        clock: Callable[[], float] = time.monotonic,
        cache_ttl: float = _CACHE_TTL_SECS,
    ) -> None:
        if output not in ("score", "logits"):
            raise ValueError(f"output must be 'score' or 'logits', got {output!r}")
        self.model_path = model_path
        self.tokenizer_path = tokenizer_path or None
        self.input_names = tuple(input_names)
        self.output = output
        self.labels = tuple(labels)
        self.thresholds = tuple(thresholds)
        self.max_tokens = max(1, int(max_tokens))
        self.timeout_ms = max(1, int(timeout_ms))
        self._factory = session_factory or _default_session_factory
        self._clock = clock
        self._cache_ttl = cache_ttl
        self._heuristic = HeuristicClassifier()

        self._session: Any = None
        self._tokenizer: Any = None
        self._load_lock = threading.Lock()
        self._inflight = threading.BoundedSemaphore(_MAX_INFLIGHT)
        self._state = threading.Lock()  # contadores/circuito
        self._consecutive = 0
        self.failures = 0
        self.timeouts = 0
        self._open_until = 0.0
        self.last_error: str | None = None
        self._latencies: deque[float] = deque(maxlen=100)
        self._cache: OrderedDict[str, tuple[float, ClassifierResult]] = OrderedDict()
        self._version = self._compute_version()

    # -- version (RT-026) -------------------------------------------------------

    def _compute_version(self) -> str:
        try:
            st = Path(self.model_path).stat()
            artifact = f"{st.st_size}:{st.st_mtime_ns}"
        except OSError:
            artifact = "missing"
        raw = f"{artifact}|{self.thresholds}|{self.labels}|{self.output}"
        return "onnx-" + hashlib.sha256(raw.encode()).hexdigest()[:12]

    @property
    def version(self) -> str:
        return self._version

    # -- estado -----------------------------------------------------------------

    @property
    def loaded(self) -> bool:
        return self._session is not None

    @property
    def circuit_open(self) -> bool:
        with self._state:
            return self._clock() < self._open_until

    @property
    def avg_latency_ms(self) -> float | None:
        with self._state:
            return sum(self._latencies) / len(self._latencies) if self._latencies else None

    def status(self) -> dict[str, Any]:
        with self._state:
            consecutive = self._consecutive
            failures = self.failures
            last_error = self.last_error
        return {
            "name": self.name,
            "version": self.version,
            "loaded": self.loaded,
            "circuit_open": self.circuit_open,
            "failures": failures,
            "timeouts": self.timeouts,
            "consecutive_failures": consecutive,
            "avg_latency_ms": self.avg_latency_ms,
            "last_error": last_error,
        }

    def _record_failure(self, exc: BaseException | str) -> None:
        msg = exc if isinstance(exc, str) else f"{type(exc).__name__}: {exc}"
        with self._state:
            self.failures += 1
            if isinstance(exc, TimeoutError):
                self.timeouts += 1
            self._consecutive += 1
            self.last_error = msg[:300]
            if self._consecutive >= FAILURE_THRESHOLD:
                self._open_until = self._clock() + CIRCUIT_OPEN_SECS
        _log.warning("onnx classifier failed, using heuristic: %s", msg[:300])

    def _record_success(self, latency_ms: float) -> None:
        with self._state:
            self._consecutive = 0
            self._open_until = 0.0
            self._latencies.append(latency_ms)

    # -- inference --------------------------------------------------------------

    def _load(self) -> None:
        with self._load_lock:
            if self._session is not None:
                return
            if not Path(self.model_path).is_file():
                raise FileNotFoundError(f"model not found: {self.model_path}")
            tokenizer = None
            if self.tokenizer_path:
                try:
                    from tokenizers import Tokenizer
                except ImportError as exc:
                    raise RuntimeError(
                        "the 'tokenizers' package is required when tokenizer_path is set"
                    ) from exc
                tokenizer = Tokenizer.from_file(self.tokenizer_path)
                tokenizer.enable_truncation(max_length=self.max_tokens)
            self._session = self._factory(self.model_path)
            self._tokenizer = tokenizer
            self._version = self._compute_version()  # loaded artifact = real version

    def _encode(self, text: str) -> tuple[list[int], list[int], list[int]]:
        if self._tokenizer is not None:
            enc = self._tokenizer.encode(text)
            return list(enc.ids), list(enc.attention_mask), list(enc.type_ids)
        ids = list(text.encode("utf-8", errors="replace")[: self.max_tokens])
        return ids, [1] * len(ids), [0] * len(ids)

    def _infer(self, text: str) -> float:
        """Text → score 0..1. Raises on any problem."""
        import numpy as np

        self._load()
        ids, mask, types = self._encode(text)
        if not ids:
            raise ValueError("empty token sequence")
        columns = (ids, mask, types)
        feeds = {
            name: np.asarray([columns[i]], dtype=np.int64)
            for i, name in enumerate(self.input_names[:3])
        }
        outputs = self._session.run(None, feeds)
        flat = np.asarray(outputs[0], dtype=np.float64).reshape(-1)
        if flat.size == 0:
            raise ValueError("model returned an empty output")
        if self.output == "score":
            return _clamp01(float(flat[0]))
        e = np.exp(flat - flat.max())
        probs = e / e.sum()
        idx = [TIERS.index(lb) if lb in TIERS else i for i, lb in enumerate(self.labels)]
        if len(idx) != probs.size:
            raise ValueError(f"labels ({len(idx)}) do not match logits ({probs.size})")
        expected = float(sum(p * i for p, i in zip(probs, idx)))
        return _clamp01(expected / (len(TIERS) - 1))

    def _infer_with_timeout(self, text: str) -> float:
        """Runs `_infer` in a daemon thread and abandons the result on timeout."""
        if not self._inflight.acquire(blocking=False):
            raise RuntimeError("too many inferences in flight (previous ones timed out)")
        box: dict[str, Any] = {}
        done = threading.Event()

        def _work() -> None:
            try:
                box["score"] = self._infer(text)
            except BaseException as exc:  # noqa: BLE001 — returned to the caller
                box["error"] = exc
            finally:
                self._inflight.release()
                done.set()

        threading.Thread(target=_work, name="onnx-classifier", daemon=True).start()
        if not done.wait(self.timeout_ms / 1000.0):
            raise TimeoutError(f"inference exceeded {self.timeout_ms} ms")
        if "error" in box:
            raise box["error"]
        return box["score"]

    def _ready(self) -> bool:
        """Hook: False = the artifact cannot serve yet (not a failure)."""
        return True

    def _decode(self, raw: Any) -> tuple[str, float]:
        """Output of `_infer` -> (tier, score)."""
        return score_to_tier(float(raw), self.thresholds), float(raw)  # type: ignore[arg-type]

    def _fallback(self, text: str, context: ClassifierContext, t0: float) -> ClassifierResult:
        base = self._heuristic.classify(text, context=context)
        return base._replace(
            source=SOURCE_FALLBACK, latency_ms=(time.perf_counter() - t0) * 1000.0
        )

    def _cache_get(self, text: str) -> ClassifierResult | None:
        if self._cache_ttl <= 0:
            return None
        with self._state:
            hit = self._cache.get(text)
            if hit is None:
                return None
            if self._clock() - hit[0] > self._cache_ttl:
                del self._cache[text]
                return None
            return hit[1]

    def _cache_put(self, text: str, res: ClassifierResult) -> None:
        if self._cache_ttl <= 0:
            return
        with self._state:
            self._cache[text] = (self._clock(), res)
            while len(self._cache) > _CACHE_MAX:
                self._cache.popitem(last=False)

    def classify(self, text: str, *, context: ClassifierContext) -> ClassifierResult:
        """Never raises. The same text repeated within the TTL reuses the
        result (the proxy classifies the same turn in several stages)."""
        t0 = time.perf_counter()
        try:
            if not text.strip():
                return self._fallback(text, context, t0)  # nothing to classify (not a failure)
            if not self._ready():
                return self._fallback(text, context, t0)  # downloading/missing: no failure, no cache
            cached = self._cache_get(text)
            if cached is not None:
                return cached
            if self.circuit_open:
                return self._fallback(text, context, t0)
            try:
                raw = self._infer_with_timeout(text)
                tier, score = self._decode(raw)
            except Exception as exc:  # any failure falls back to the heuristic
                self._record_failure(exc)
                res = self._fallback(text, context, t0)
            else:
                latency = (time.perf_counter() - t0) * 1000.0
                self._record_success(latency)
                domain = self._heuristic.classify(text, context=context).domain
                res = ClassifierResult(
                    tier,
                    domain,
                    score,
                    SOURCE_ONNX,
                    self.version,
                    latency,
                )
            self._cache_put(text, res)
            return res
        except Exception:  # last line of defense: the request path never breaks
            _log.warning("classifier crashed, using heuristic", exc_info=True)
            return self._fallback(text, context, t0)


# --- spawn-router ----------------------------------------------------------------

_SR_COMPLEXITY_TIER = {"easy": "simple", "medium": "medium", "hard": "complex"}
_SR_MAX_LEN = 256  # inclui [CLS] e [SEP]
_SR_CLS, _SR_SEP = 1, 2
_SR_PREFIX = "Current: "
_SR_DEFAULT_TEMPERATURE = 1.0


class SpawnRouterClassifier(OnnxClassifier):
    """Adapter for the spawn-router model (DeBERTa-v3-small int8, Apache-2.0).

    Only COMPLEXITY comes from the model (easy/medium/hard -> simple/medium/complex;
    `advanced` only via the heuristic) and the domain still comes from the heuristic. The
    sub-regressions (reasoning_depth etc.) and the other heads are ignored.
    History-less input: `"Current: " + text`, SentencePiece, [CLS]/[SEP],
    constant action/result/recency/interaction. While the `fetcher` is not
    `ready` (downloading/error), serves the heuristic without counting a failure."""

    def __init__(
        self,
        model_path: str,
        spm_path: str,
        temperature_path: str = "",
        timeout_ms: int = 500,
        *,
        fetcher: Any = None,
        session_factory: Callable[[str], Any] | None = None,
        clock: Callable[[], float] = time.monotonic,
        cache_ttl: float = _CACHE_TTL_SECS,
    ) -> None:
        self.spm_path = spm_path
        self.temperature_path = temperature_path
        self.fetcher = fetcher
        self._sp: Any = None
        self._temperature = _SR_DEFAULT_TEMPERATURE
        self._labels_cfg: tuple[str, ...] = ("easy", "medium", "hard")
        super().__init__(
            model_path,
            None,
            ("input_ids", "attention_mask"),
            "logits",
            ("simple", "medium", "complex"),
            max_tokens=_SR_MAX_LEN,
            timeout_ms=timeout_ms,
            session_factory=session_factory,
            clock=clock,
            cache_ttl=cache_ttl,
        )

    def _compute_version(self) -> str:
        from .model_fetch import MODEL_FILE, PINNED_FILES

        pin = PINNED_FILES[MODEL_FILE]
        if self.fetcher is not None:  # arquivo verificado contra o pin
            return "spawn-router-" + pin.sha256[:8]
        try:
            st = Path(self.model_path).stat()
            artifact = f"{st.st_size}:{st.st_mtime_ns}"
        except OSError:
            artifact = "missing"
        return "spawn-router-" + hashlib.sha256(artifact.encode()).hexdigest()[:8]

    def _ready(self) -> bool:
        return self.fetcher is None or self.fetcher.ready

    def status(self) -> dict[str, Any]:
        out = super().status()
        out["name"] = "spawn_router"
        if self.fetcher is not None:
            out["download"] = self.fetcher.status()
        return out

    def _load(self) -> None:
        with self._load_lock:
            if self._session is not None:
                return
            try:
                import sentencepiece as spm
            except ImportError as exc:
                raise RuntimeError("sentencepiece is not installed (required by spawn_router)") from exc
            for label, path in (("model", self.model_path), ("spm", self.spm_path)):
                if not Path(path).is_file():
                    raise FileNotFoundError(f"{label} not found: {path}")
            self._sp = spm.SentencePieceProcessor(model_file=self.spm_path)
            self._temperature = self._read_temperature()
            self._session = self._factory(self.model_path)
            self._version = self._compute_version()

    def _read_temperature(self) -> float:
        import json

        if not self.temperature_path or not Path(self.temperature_path).is_file():
            return _SR_DEFAULT_TEMPERATURE
        raw = json.loads(Path(self.temperature_path).read_text(encoding="utf-8"))
        t = float(raw["per_head"]["complexity"])
        if not (t > 0.0 and t < 100.0):
            raise ValueError(f"invalid complexity temperature: {t}")
        return t

    def _encode_ids(self, text: str) -> list[int]:
        pieces = self._sp.encode(_SR_PREFIX + text, out_type=int)[: _SR_MAX_LEN - 2]
        return [_SR_CLS, *pieces, _SR_SEP]

    def _infer(self, text: str) -> Any:
        """Text -> (class index, expected score 0..1). Raises on any problem."""
        import numpy as np

        self._load()
        ids = self._encode_ids(text)
        feeds = {
            "input_ids": np.asarray([ids], dtype=np.int64),
            "attention_mask": np.ones((1, len(ids)), dtype=np.int64),
            "previous_action_id": np.zeros((1,), dtype=np.int64),
            "previous_outcome_id": np.full((1,), 4, dtype=np.int64),
            "log_recency_seconds": np.zeros((1,), dtype=np.float32),
            "has_interaction": np.zeros((1,), dtype=np.int64),
            "has_recency": np.zeros((1,), dtype=np.int64),
        }
        out = self._session.run(["complexity_logits"], feeds)
        logits = np.asarray(out[0], dtype=np.float64).reshape(-1) / self._temperature
        if logits.size != len(self._labels_cfg) or not np.all(np.isfinite(logits)):
            raise ValueError(f"unexpected complexity_logits: {logits.tolist()}")
        e = np.exp(logits - logits.max())
        probs = e / e.sum()
        return int(probs.argmax()), float(sum(p * i for i, p in enumerate(probs)) / (logits.size - 1))

    def _decode(self, raw: Any) -> tuple[str, float]:
        idx, score = raw
        return _SR_COMPLEXITY_TIER[self._labels_cfg[idx]], score


# --- registry/runtime ----------------------------------------------------------


def _build_onnx(cfg: ClassifierConfig) -> OnnxClassifier:
    return OnnxClassifier(
        cfg.model_path,
        cfg.tokenizer_path or None,
        cfg.input_names,
        cfg.output,
        cfg.labels,
        cfg.thresholds,
        cfg.max_tokens,
        cfg.timeout_ms,
    )


def _build_spawn_router(cfg: ClassifierConfig) -> SpawnRouterClassifier:
    from .model_fetch import MODEL_FILE, SPM_FILE, TEMPERATURE_FILE, default_models_dir, get_fetcher

    d = Path(cfg.models_dir) if cfg.models_dir else default_models_dir()
    # explicit model_path = operator's artifact (no download/pinned hash)
    fetcher = None if cfg.model_path else get_fetcher(d, cfg.download_base)
    return SpawnRouterClassifier(
        cfg.model_path or str(d / MODEL_FILE),
        cfg.spm_path or str(d / SPM_FILE),
        cfg.temperature_path or str(d / TEMPERATURE_FILE),
        cfg.timeout_ms,
        fetcher=fetcher,
    )


class ClassifierRuntime:
    """The served classifier + (optional) the ONNX in shadow mode.

    `version` is the CONFIGURED classifier's (stable even if the ONNX falls back to the
    heuristic on a turn): it is what invalidates session affinity."""

    def __init__(self, cfg: ClassifierConfig) -> None:
        self.cfg = cfg
        self._heuristic = HeuristicClassifier()
        self.served: TurnClassifier = self._heuristic
        self.shadow: OnnxClassifier | None = None
        if cfg.implementation == "onnx" and cfg.model_path:
            try:
                self.served = _build_onnx(cfg)
            except Exception:
                _log.warning("invalid onnx classifier config, using heuristic", exc_info=True)
        elif cfg.implementation == "spawn_router":
            try:
                self.served = _build_spawn_router(cfg)
            except Exception:
                _log.warning("invalid spawn_router config, using heuristic", exc_info=True)
        elif cfg.model_path and cfg.shadow_compare:
            try:
                self.shadow = _build_onnx(cfg)
            except Exception:
                _log.warning("invalid onnx shadow config, shadow disabled", exc_info=True)
        self._shadow_q: queue.Queue[tuple[str, Any]] = queue.Queue(maxsize=_SHADOW_QUEUE_MAX)
        self._shadow_pending: set[str] = set()
        self._shadow_results: OrderedDict[str, tuple[str, float | None]] = OrderedDict()
        self._shadow_lock = threading.Lock()
        self._shadow_thread: threading.Thread | None = None
        self.shadow_dropped = 0

    @property
    def version(self) -> str:
        return self.served.version

    def prepare(self) -> None:
        """Gateway: checks/downloads the model in the background (spawn_router)."""
        f = getattr(self.served, "fetcher", None)
        if f is not None:
            f.start(download=self.cfg.auto_download)

    # -- classification ---------------------------------------------------------

    def classify(self, messages: Any) -> ClassifierResult:
        """Classifies the turn. Never raises; in shadow mode it also enqueues the
        ONNX off the request path (the served decision does not change)."""
        text = ""
        try:
            text = select_text(messages)
            ctx = ClassifierContext(messages)
            result = self.served.classify(text, context=ctx)
        except Exception:
            _log.warning("classifier failed, using heuristic", exc_info=True)
            result = self._heuristic.classify(text, context=ClassifierContext(messages))
        if self.shadow is not None and text:
            self._submit_shadow(text, messages)
        elif text and self.served is not self._heuristic:
            self._record_baseline(text, messages)
        return result

    def _record_baseline(self, text: str, messages: Any) -> None:
        """Served ≠ heuristic: stores the heuristic's opinion (instant,
        without a thread) so the audit can compare both on the same turn."""
        try:
            res = self._heuristic.classify(text, context=ClassifierContext(messages))
        except Exception:
            _log.warning("baseline heuristic failed", exc_info=True)
            return
        with self._shadow_lock:
            self._shadow_results[self._key(text)] = (res.tier, None)
            while len(self._shadow_results) > _SHADOW_RESULTS_MAX:
                self._shadow_results.popitem(last=False)

    # -- sombra -----------------------------------------------------------------

    @staticmethod
    def _key(text: str) -> str:
        return hashlib.sha1(text.encode("utf-8", errors="replace")).hexdigest()

    def _submit_shadow(self, text: str, messages: Any) -> None:
        key = self._key(text)
        with self._shadow_lock:
            if key in self._shadow_pending or key in self._shadow_results:
                return
            try:
                self._shadow_q.put_nowait((text, messages))
            except queue.Full:
                self.shadow_dropped += 1
                return
            self._shadow_pending.add(key)
            if self._shadow_thread is None or not self._shadow_thread.is_alive():
                self._shadow_thread = threading.Thread(
                    target=self._shadow_loop, name="onnx-shadow", daemon=True
                )
                self._shadow_thread.start()

    def _shadow_loop(self) -> None:
        assert self.shadow is not None
        while True:
            try:
                text, messages = self._shadow_q.get(timeout=30)
            except queue.Empty:
                return  # the thread is recreated on demand
            key = self._key(text)
            try:
                res = self.shadow.classify(text, context=ClassifierContext(messages))
                with self._shadow_lock:
                    if res.source == SOURCE_ONNX:  # a fallback is not the ONNX's opinion
                        self._shadow_results[key] = (res.tier, res.score)
                        while len(self._shadow_results) > _SHADOW_RESULTS_MAX:
                            self._shadow_results.popitem(last=False)
            except Exception:
                _log.warning("shadow classification failed", exc_info=True)
            finally:
                with self._shadow_lock:
                    self._shadow_pending.discard(key)

    def shadow_result(self, messages: Any) -> tuple[str, float | None] | None:
        """(tier, score) of the OTHER opinion already computed for this turn: the ONNX in
        shadow mode, or the heuristic when the served one is the model. None if there is no
        comparison (still queued, dropped or the ONNX failed)."""
        try:
            key = self._key(select_text(messages))
        except Exception:
            return None
        with self._shadow_lock:
            return self._shadow_results.get(key)

    # -- admin ------------------------------------------------------------------

    def status(self) -> dict[str, Any]:
        served = self.served
        onnx = served if isinstance(served, OnnxClassifier) else None
        sr = isinstance(served, SpawnRouterClassifier)
        info = onnx.status() if onnx else {}
        out: dict[str, Any] = {
            "implementation": "spawn_router" if sr else "onnx" if onnx else "heuristic",
            "name": served.name,
            "version": served.version,
            "loaded": onnx.loaded if onnx else True,
            "circuit_open": bool(info.get("circuit_open", False)),
            "failures": int(info.get("failures", 0)),
            "avg_latency_ms": info.get("avg_latency_ms"),
            "last_error": info.get("last_error"),
        }
        if sr:
            out["download"] = info.get("download")
            if info.get("download") and info["download"]["state"] == "error":
                out["last_error"] = out["last_error"] or info["download"]["reason"]
        if onnx is None and self.cfg.implementation == "onnx":
            out["last_error"] = "onnx classifier not usable (missing model_path or invalid config)"
        if self.shadow is not None:
            out["shadow"] = {**self.shadow.status(), "dropped": self.shadow_dropped}
        # The heuristic is always the deterministic fallback: here we only report
        # when it is serving in place of the configured classifier.
        want = self.cfg.implementation
        dl = out.get("download") or {}
        fallback = want != "heuristic" and (
            served is self._heuristic
            or out["circuit_open"]
            or (sr and dl.get("state") != "ready")
        )
        out["configured_implementation"] = want
        out["fallback_active"] = bool(fallback)
        out["fallback_reason"] = (
            (out.get("last_error") or (dl.get("state") if sr else None) or "unavailable")
            if fallback
            else None
        )
        return out


_RUNTIMES: dict[ClassifierConfig, ClassifierRuntime] = {}
_RUNTIMES_LOCK = threading.Lock()


def get_runtime(cfg: ClassifierConfig | None = None) -> ClassifierRuntime:
    """Module registry: one runtime per config (built on demand;
    the ONNX only loads the model on the first inference). Tests can plant a
    runtime com `monkeypatch.setitem(classifier._RUNTIMES, cfg, runtime)`."""
    cfg = cfg if isinstance(cfg, ClassifierConfig) else ClassifierConfig()
    with _RUNTIMES_LOCK:
        rt = _RUNTIMES.get(cfg)
        if rt is None:
            rt = _RUNTIMES[cfg] = ClassifierRuntime(cfg)
        return rt


def reset_registry() -> None:
    with _RUNTIMES_LOCK:
        _RUNTIMES.clear()


# --- override from the Admin panel -----------------------------------------------
# Precedence: panel (global_settings) > TOML [routing.classifier] > heuristic.
# The override lives in the DB (not in platform.config) so it applies to ALL gateway
# processes without a restart: each one re-reads it with a short TTL.

OVERRIDE_KEY = "routing_classifier"
OVERRIDE_IMPLS = ("heuristic", "spawn_router", "onnx")
_OVERRIDE_FIELDS = (
    "implementation", "auto_download", "model_path", "tokenizer_path",
    "output", "labels", "thresholds", "timeout_ms", "input_names",
)  # fmt: skip
_OVERRIDE_TTL_SECS = 5.0


def sanitize_override(raw: object) -> dict[str, Any]:
    """Validates the panel request and returns only the accepted keys, normalized.
    Raises ValueError with a message for the operator. Reuses
    `ClassifierConfig.from_raw` (tolerant) only after checking what it
    would silently swallow (unknown implementation, nonexistent path)."""
    if not isinstance(raw, dict):
        raise ValueError("body must be an object")
    impl = str(raw.get("implementation", "")).strip().lower()
    if impl not in OVERRIDE_IMPLS:
        raise ValueError(f"implementation must be one of {', '.join(OVERRIDE_IMPLS)}")
    out: dict[str, Any] = {"implementation": impl}
    if "timeout_ms" in raw:
        t = raw["timeout_ms"]
        if isinstance(t, bool) or not isinstance(t, int) or not 50 <= t <= 30_000:
            raise ValueError("timeout_ms must be an integer between 50 and 30000")
        out["timeout_ms"] = t
    if impl == "spawn_router":
        if "auto_download" in raw:
            if not isinstance(raw["auto_download"], bool):
                raise ValueError("auto_download must be a boolean")
            out["auto_download"] = raw["auto_download"]
    elif impl == "onnx":
        model = str(raw.get("model_path") or "").strip()
        if not model:
            raise ValueError("model_path is required for onnx")
        mp = Path(model)
        if not mp.is_absolute() or mp.suffix.lower() != ".onnx" or not mp.is_file():
            raise ValueError("model_path must be an absolute path to an existing .onnx file")
        out["model_path"] = str(mp)
        tok = str(raw.get("tokenizer_path") or "").strip()
        if tok:
            tp = Path(tok)
            if not tp.is_absolute() or not tp.is_file():
                raise ValueError("tokenizer_path must be an absolute path to an existing file")
            out["tokenizer_path"] = str(tp)
        if "input_names" in raw:
            names = raw["input_names"]
            if not (isinstance(names, list) and names and all(isinstance(v, str) and v for v in names)):
                raise ValueError("input_names must be a non-empty list of strings")
            out["input_names"] = names
        if "output" in raw:
            o = str(raw["output"]).strip().lower()
            if o not in ("score", "logits"):
                raise ValueError("output must be 'score' or 'logits'")
            out["output"] = o
        if "labels" in raw:
            lb = raw["labels"]
            if not (isinstance(lb, list) and lb and all(isinstance(v, str) and v for v in lb)):
                raise ValueError("labels must be a non-empty list of strings")
            out["labels"] = lb
        if "thresholds" in raw:
            th = raw["thresholds"]
            try:
                vals = [float(th[k]) for k in ("simple", "medium", "complex")]
            except (TypeError, KeyError, ValueError):
                raise ValueError("thresholds needs numeric simple/medium/complex") from None
            if not vals[0] <= vals[1] <= vals[2]:
                raise ValueError("thresholds must be increasing (simple <= medium <= complex)")
            out["thresholds"] = {"simple": vals[0], "medium": vals[1], "complex": vals[2]}
    return out


def apply_override(base: ClassifierConfig, override: dict[str, Any] | None) -> ClassifierConfig:
    """`base` (TOML) with the override keys on top. No override = base."""
    if not override:
        return base
    parsed = ClassifierConfig.from_raw(override)
    fields = {k: getattr(parsed, k) for k in _OVERRIDE_FIELDS if k in override}
    if override.get("implementation") == "heuristic":
        fields["shadow_compare"] = False
    return replace(base, **fields)


def read_override(platform: Any, *, fresh: bool = False) -> dict[str, Any] | None:
    """Saved override (~5 s cache per store; `fresh` or PUT/DELETE invalidate)."""
    store = getattr(platform, "store", None)
    if store is None or not hasattr(store, "get_global_setting"):
        return None
    cached = getattr(store, "_clf_override_cache", None)
    now = time.monotonic()
    if not fresh and cached is not None and now - cached[0] < _OVERRIDE_TTL_SECS:
        return cached[1]
    try:
        value = store.get_global_setting(OVERRIDE_KEY)
    except Exception:
        _log.warning("classifier override read failed", exc_info=True)
        return cached[1] if cached is not None else None
    try:
        store._clf_override_cache = (now, value)
    except AttributeError:
        pass
    return value


def invalidate_override_cache(platform: Any) -> None:
    store = getattr(platform, "store", None)
    if store is not None and hasattr(store, "_clf_override_cache"):
        store._clf_override_cache = None


def effective_classifier_cfg(platform: Any) -> ClassifierConfig:
    """Config served: the panel override on top of the TOML (see precedence above)."""
    base = getattr(getattr(platform, "config", None), "classifier", None)
    base = base if isinstance(base, ClassifierConfig) else ClassifierConfig()
    return apply_override(base, read_override(platform))
