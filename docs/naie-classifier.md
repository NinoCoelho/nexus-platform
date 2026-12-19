# Complexity classifier (NAIE) — spawn-router

The gateway classifies the complexity of the turn (`simple`/`medium`/`complex`/`advanced`)
for the routing policy. The default is the **heuristic** (`policies.classify_turn`).
Optionally, `spawn_router` (a public ONNX model) decides the complexity; the
**domain still comes from the heuristic** and the `advanced` level only exists in the heuristic.

## Activation

```toml
# ~/.nexus-platform/platform.toml
[routing.classifier]
implementation = "spawn_router"
# auto_download = true      # default; false = only use/verify what is already on disk
# download_base = ""        # internal mirror (replaces Hugging Face)
# shadow_compare = false    # (generic "onnx" impl. only; see "Shadow mode")
# timeout_ms = 500
# spm_path / temperature_path / model_path  # optional: the operator's own artifacts
```

An unknown `implementation` falls back to the heuristic. Without the key, nothing changes.

## Choosing from the Admin panel

Admin → Routing → "Complexity classifier" chooses between `heuristic`,
`spawn_router` and `onnx` (own model: absolute path of an existing `.onnx`,
optional tokenizer, input names, `timeout_ms`). The API is
`PUT /admin/routing/classifier` (master) and `DELETE` to go back to the TOML.

- **Precedence:** panel (`global_settings["routing_classifier"]`) > `[routing.classifier]`
  in the TOML > heuristic. The TOML is never rewritten; `/admin/routing/status` reports
  `classifier.source` (`panel`|`toml`) and the active `override`.
- **No restart, multiple processes:** each process re-reads the override from the database every ~5 s
  (the one that received the PUT does so immediately). Changing the implementation changes the `classifier_version` and,
  as a result, discards the stored session affinity (expected).
- **Deterministic fallback:** the heuristic serves whenever the model fails, exceeds
  `timeout_ms`, has its circuit open, or is still downloading. The status shows
  `fallback_active` and `fallback_reason`. An unusable config is rejected with 422 and nothing is saved.
- **Affinity:** `/admin/routing/summary` returns `by_affinity_reason` (`tool_loop` = calls
  inside the tool loop, which always reuse the model; `same_or_lower_tier` = a new message
  that did not go up a tier). This explains why most decisions are `affinity`.

## Automatic download

On startup, the gateway launches a daemon thread that verifies/downloads the model into
`<NEXUS_PLATFORM_HOME>/models/spawn-router/` (default `~/.nexus-platform/models/spawn-router/`).
Until it is ready (downloading, offline, invalid hash, `sentencepiece` missing)
the classifier is the heuristic, without counting a failure or opening the circuit.

- Source: `https://huggingface.co/afterbuild/spawn-router/resolve/<REVISION>/<file>`,
  pinned revision `b9c1500ba44fef0218d01f56a5c23c6b0c04c7d2`.
- Only 7 files, each with a **SHA-256 and size pinned in the code**
  (`server/src/nexus_platform_server/model_fetch.py`, `PINNED_FILES`): the `.int8.onnx`,
  `spm.model`, `model_config.json`, `temperature_scaling.json`, `LICENSE`, `NOTICE`,
  `onnx_metadata.json`. Never `model.pt` (pickle) or the fp32. The files are treated as
  untrusted data: nothing is executed, no pickle/torch.
- Atomic write (`.part` -> rename), size cap = pinned size, timeout, retry with
  backoff, mismatched hash/size = discarded. Redirects only to
  `huggingface.co`/`hf.co` (and CDN subdomains) over HTTPS; with a mirror, only the mirror's host.
- No user data in the request (a GET of public files, with no credential headers).
- File already present: reused if size and hash match.
- State (`idle|downloading|ready|error` + reason) in `GET /admin/routing/status`
  (`classifier.download`) and in the Admin Routing tab.
- `auto_download = false`: the gateway only verifies what exists; missing = error + heuristic.

### Build / deploy preload

```
uv run python -m nexus_platform_server.model_fetch [--dir DIR] [--base MIRROR_URL]
```

Downloads/verifies the model using the same code as the automatic download; exits with 0 (verified)
or 1 (message on stderr). Use it in the image/package build so it ships with the model already
(`NEXUS_PLATFORM_HOME` sets the default destination). The model is not committed to the repository.

### Updating the revision

1. Pick the new commit on `huggingface.co/afterbuild/spawn-router` and download the files
   (into an isolated directory); review the `README.md`/license/provenance.
2. Update `REVISION` and, in `PINNED_FILES`, the SHA-256 (`shasum -a 256`) and size of each file.
3. Re-check the ONNX input/output contract (7 inputs, `complexity_logits`) and run
   `scripts/classifier_benchmark.py --impl spawn_router` and `pytest -m integration tests/test_spawn_router.py`.
4. The classifier `version` (`spawn-router-<first 8 hex of the .onnx SHA>`) changes on its own and invalidates session affinity.

## Inference

Text = `"Current: " + last selected text`; SentencePiece (`spm.model`), truncated to 254 pieces,
`[CLS]=1` + pieces + `[SEP]=2` (max. 256). Constant "no history" inputs:
`previous_action_id=0`, `previous_outcome_id=4`, `log_recency_seconds=0.0`, `has_interaction=0`,
`has_recency=0`. Output: `complexity_logits ÷ 0.891251` (temperature_scaling) -> softmax -> argmax;
`easy->simple`, `medium->medium`, `hard->complex`. The other heads and the sub-regressions
(`reasoning_depth` etc.) are ignored. 500 ms timeout, cache, a circuit breaker of 5 failures/60 s,
and fallback to the heuristic on any failure, as in the generic ONNX classifier.

## License and provenance

Weights under **Apache-2.0** (`LICENSE`/`NOTICE` downloaded alongside). The model's README flags the
provenance of the training data: synthetic prompts (Claude), paraphrases of SWE-bench
statements (the issue text belongs to the authors; the dataset has no license tag), initial
prompts from public agent-trace datasets (`license: other` or no license; text not
redistributed), and the author's local traces. The model is a non-generative classifier (logits only).
Do your own compliance due diligence before adopting it in production.

## Caveats and limitations

- **Trained on coding-agent tasks, in English.** General conversation prompts, PT-BR,
  factual questions, and tool requests fall outside the distribution.
- **Calibration:** ECE ≈ 0.37 at confidence 0.8 (the model's README indicates a ceiling of ~75–80% per
  head, and `medium` is the weakest band). Treat the output as a signal, not as a probability.
- It only decides complexity in 3 levels; `advanced` and the domain come from the heuristic.
- No history: the interaction/recency inputs are constants.
- On the 33-case smoke benchmark (not the full ~900 dataset), the model came out **below**
  the heuristic — see "Measurement" below.
- **Recommended: shadow mode before adopting** — compare the real decisions against the heuristic
  (`routing_decisions`) and only then switch the service.

## Measurement (33 cases, `tests/data/classifier_sample.jsonl`, local CPU)

| classifier | exact | ±1 level | p50 | p95 |
|---|---|---|---|---|
| heuristic | 69.7% | 100% | 0.01 ms | 0.03 ms |
| spawn_router | 39.4% | 78.8% | 6.97 ms | 10.49 ms |

spawn_router almost never predicts `complex` (0 of 11 `complex` cases correct; 7 of the 13
`complex`/`advanced` cases came out as `simple`), failing the under-routing gate (53.8% vs. a 2% target). Reproduce with
`uv run python scripts/classifier_benchmark.py --dataset tests/data/classifier_sample.jsonl --impl spawn_router`.

## Evaluation window, `auto` decision, and comparison (update)

**One window only.** Every classifier (heuristic and model) judges the same excerpt,
defined in `ContextAnalyzer.select_text` (`classifier.py`):

- the user's **current utterance** is always included;
- the **context** (the user's previous utterance + a one-line summary of the previous reply)
  is only included when the utterance is a **continuation**: it starts with a trigger ("sim" (yes), "continue",
  "e se…" (what if…), "y si…" (what if…), "and also…", PT/EN/ES) or is **very short** (< 12 characters). A
  complete request, or a greeting ("olá" (hello)), is judged on its own: heavy history does not contaminate it;
- the system prompt and tool results never enter, and the current request has
  priority over the context (up to 2000 characters for the model; the heuristic sees up to 20,000
  because the request length is a signal).

Since the heuristic no longer sees the whole conversation, the "8 or more messages" and
"tool results" signals no longer fire (version **`heuristic-2`**; the version invalidates
session affinity). Affinity (never dropping a tier within the conversation) covers continuity.

**Who decides `auto`.** With the admin router active (default model × complex model), the
question "is this turn complex?" is now answered by the **configured classifier**
(tier `complex` or `advanced`), no longer by fixed keyword rules. With the heuristic the
result only widens relative to the old rules; with `implementation = "spawn_router"`, the
model really does the deciding. The two models are still the admin's.

**Visible comparison.** When the classifier in use is not the heuristic, the gateway also
computes, in the same turn, what the heuristic would say and records it in `routing_decisions`
(`classifier_shadow_tier`). In Admin → Routing you see the "Classifier ×
heuristic" panel (agreement) and, in each decision's detail, the "Classifier" row with the
divergence marked.

## Multilingual test result (60 sentences: 20 PT, 20 EN, 20 ES)

The author's judgment labels (criterion in `server/scripts/classifier_lang_set.jsonl`), not
ground truth; n=20 per language is only an indication. Measured before the window change, with the
real model and no network:

| classifier | language | exact | ±1 | under-routing |
|---|---|---|---|---|
| heuristic | pt / en / es | 55% / 45% / 35% | 95% / 90% / 70% | 12.5% / 25% / 75% |
| spawn-router | pt / en / es | 25% / 30% / 25% | 85% / 90% / 75% | 37.5% / 25% / 62.5% |

The model gets simple sentences right, but almost never predicts "complex" and never "advanced"; the
heuristic fails more in Spanish (the trigger words are PT/EN). Reproduce with
`uv run python scripts/classifier_benchmark.py --dataset tests/data/classifier_sample.jsonl --impl spawn_router`.
