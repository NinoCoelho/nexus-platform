#!/usr/bin/env python3
"""Benchmark do classificador de complexidade (NAIE spec 21.2/21.3, fase 5).

Uso (a partir de server/):
    uv run python scripts/classifier_benchmark.py --dataset tests/data/classifier_sample.jsonl
    uv run python scripts/classifier_benchmark.py --dataset full.jsonl --toml ~/.nexus-platform/platform.toml

Dataset: JSONL, uma amostra por linha (linhas em branco e objetos com a chave
"_comment" são ignorados):

    {"id": "c2", "category": "coding",
     "messages": [{"role": "user", "content": "..."}, ...],      # formato OpenAI
     "expected_tier": "simple|medium|complex|advanced",
     "expected_domain": "coding|reasoning|writing|general",        # opcional
     "requires": {"vision": true, "reasoning": true, "local_only": true}}  # opcional

Categorias da spec: general, writing, coding, research, planning, tool_calling,
followup, multilingual (qualquer rótulo é aceito).

O heurístico sempre roda. O ONNX roda se o [routing.classifier] do platform.toml
(--toml, ou $NEXUS_PLATFORM_HOME/platform.toml) tiver `model_path` — nada é
baixado nem embarcado. A saída traz acurácia exata e "dentro de 1 tier" por
categoria, matriz de confusão, latência p50/p95, falhas/timeouts do ONNX e os
gates da spec. Os gates de restrição dura/privacidade rodam o `rank` das policies
contra um catálogo FALSO pequeno (abaixo) com os `requires` da amostra.

ATENÇÃO: o dataset de amostra (tests/data/classifier_sample.jsonl) é um teste de
fumaça. Promover um classificador a default exige o dataset COMPLETO (~900
amostras da spec 21.2) — este script avisa quando o dataset é menor.

Código de saída: 0 = gates duros (restrição dura e local-only) em 0; 1 = violação.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import tomllib
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from nexus_platform_server.classifier import (
    ClassifierContext,
    HeuristicClassifier,
    OnnxClassifier,
    SpawnRouterClassifier,
    select_text,
)
from nexus_platform_server.config import ClassifierConfig, ModelEntry
from nexus_platform_server.cost_estimator import (
    TurnEstimate,
    estimate_input_tokens,
    estimate_output_tokens,
    reasoning_allowance,
)
from nexus_platform_server.policies import (
    TIERS,
    Candidate,
    TurnSignal,
    policy_for_tier,
    rank,
    survivors,
)

DEFAULT_LANG_SET = Path(__file__).with_name("classifier_lang_set.jsonl")
FULL_DATASET_SAMPLES = 900
CLASSIFIER_P95_GATE_MS = 150.0  # spec 21.3
UNDER_ROUTING_GATE = 0.02  # spec 21.3 (informativo: depende do dataset completo)


def _fake_catalog() -> list[Candidate]:
    """Catálogo mínimo para exercitar os filtros duros (nomes não importam)."""

    def m(name: str, in_p: float, *, vision: bool = False, levels: tuple[str, ...] = ()) -> ModelEntry:
        return ModelEntry(
            name=name,
            base_url="http://fake/v1",
            api_key_env="",
            upstream_model=name,
            input_price_per_mtok=in_p,
            output_price_per_mtok=in_p,
            vision=vision,
            reasoning_levels=levels,
        )

    return [
        Candidate(m("local-small", 0.0), "local"),
        Candidate(m("local-reasoner", 0.0, levels=("low", "high")), "local"),
        Candidate(m("cloud-cheap", 0.2), "cloud"),
        Candidate(m("cloud-vision", 3.0, vision=True), "cloud"),
        Candidate(m("cloud-smart", 15.0, vision=True, levels=("low", "high")), "cloud"),
    ]


def load_dataset(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        obj = json.loads(line)
        if "_comment" in obj:
            continue
        for key in ("id", "category", "messages", "expected_tier"):
            if key not in obj:
                raise ValueError(f"{path}:{n}: missing {key!r}")
        if obj["expected_tier"] not in TIERS:
            raise ValueError(f"{path}:{n}: bad expected_tier {obj['expected_tier']!r}")
        rows.append(obj)
    return rows


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(round(pct / 100.0 * (len(ordered) - 1))))]


def _violations(sample: dict[str, Any], tier: str, domain: str | None, catalog: list[Candidate]) -> list[str]:
    """Roda o rank com os requisitos da amostra e confere o modelo ESCOLHIDO.
    Sem sobrevivente não é violação (local_only é fail-closed por desenho)."""
    req = sample.get("requires") or {}
    local_only = bool(req.get("local_only"))
    messages = sample["messages"]
    needs_vision = bool(req.get("vision"))
    reasoning = "high" if req.get("reasoning") else None
    est = TurnEstimate(
        estimate_input_tokens(messages),
        estimate_output_tokens(tier),
        reasoning_allowance(reasoning),
    )
    ranking = rank(
        catalog,
        "local" if local_only else policy_for_tier(tier),
        TurnSignal(domain or "general", tier),
        est,
        needs_vision=needs_vision,
        reasoning=reasoning,
    )
    ok = survivors(ranking)
    if not ok:
        return []
    chosen = ok[0].entry
    deployment = next(c.deployment for c in catalog if c.entry.name == chosen.name)
    bad: list[str] = []
    if needs_vision and not chosen.vision:
        bad.append("vision")
    if reasoning and not chosen.reasoning_levels:
        bad.append("reasoning")
    if local_only and deployment != "local":
        bad.append("local_only")
    return bad


def evaluate(name: str, clf: Any, rows: list[dict[str, Any]], catalog: list[Candidate]) -> dict[str, Any]:
    by_cat: dict[str, dict[str, int]] = defaultdict(lambda: {"n": 0, "exact": 0, "within1": 0})
    confusion: Counter[tuple[str, str]] = Counter()
    latencies: list[float] = []
    hard = privacy = under = critical_pop = 0
    fallbacks = 0
    for row in rows:
        text = select_text(row["messages"])
        res = clf.classify(text, context=ClassifierContext(row["messages"]))
        latencies.append(res.latency_ms)
        fallbacks += res.source == "heuristic_fallback"
        exp, got = row["expected_tier"], res.tier
        cat = by_cat[row["category"]]
        cat["n"] += 1
        cat["exact"] += exp == got
        cat["within1"] += abs(TIERS.index(exp) - TIERS.index(got)) <= 1
        confusion[(exp, got)] += 1
        if TIERS.index(exp) >= TIERS.index("complex"):
            critical_pop += 1
            under += TIERS.index(exp) - TIERS.index(got) >= 2
        bad = _violations(row, got, res.domain, catalog)
        hard += any(b in ("vision", "reasoning") for b in bad)
        privacy += "local_only" in bad
    return {
        "name": name,
        "n": len(rows),
        "by_category": dict(by_cat),
        "confusion": confusion,
        "p50": statistics.median(latencies) if latencies else 0.0,
        "p95": _percentile(latencies, 95),
        "hard_violations": hard,
        "privacy_violations": privacy,
        "under_routing_rate": under / critical_pop if critical_pop else 0.0,
        "fallbacks": fallbacks,
        "failures": getattr(clf, "failures", 0),
        "timeouts": getattr(clf, "timeouts", 0),
    }


def _pct(a: int, b: int) -> str:
    return f"{100.0 * a / b:5.1f}%" if b else "  n/a"


def render(r: dict[str, Any]) -> list[str]:
    out = [f"== {r['name']} ({r['n']} samples) =="]
    out.append(f"{'category':<14}{'n':>4}  {'exact':>7}  {'within-1':>8}")
    tot = {"n": 0, "exact": 0, "within1": 0}
    for cat, c in sorted(r["by_category"].items()):
        out.append(f"{cat:<14}{c['n']:>4}  {_pct(c['exact'], c['n']):>7}  {_pct(c['within1'], c['n']):>8}")
        for k in tot:
            tot[k] += c[k]
    out.append(f"{'ALL':<14}{tot['n']:>4}  {_pct(tot['exact'], tot['n']):>7}  {_pct(tot['within1'], tot['n']):>8}")
    out.append("confusion (rows=expected, cols=predicted):")
    out.append(f"{'':<10}" + "".join(f"{t:>10}" for t in TIERS))
    for exp in TIERS:
        out.append(f"{exp:<10}" + "".join(f"{r['confusion'].get((exp, got), 0):>10}" for got in TIERS))
    out.append(f"latency ms: p50={r['p50']:.2f} p95={r['p95']:.2f}")
    if r["name"].startswith("onnx"):
        out.append(
            f"onnx failures={r['failures']} timeouts={r['timeouts']} "
            f"fell back to heuristic={r['fallbacks']}"
        )
    return out


LANG_SET_WARNING = (
    "ATENÇÃO: os rótulos do conjunto por idioma são JULGAMENTO do autor (critério no topo de "
    "classifier_lang_set.jsonl), não verdade de campo; n=20 por idioma é só indicativo."
)


def render_by_language(
    classifiers: list[tuple[str, Any]], rows: list[dict[str, Any]], catalog: list[Candidate]
) -> list[str]:
    """Tabela por idioma (campo `lang`): exato, ±1, under-routing (esperado >= complex e
    previsto >= 2 níveis abaixo, sobre os casos complex/advanced) e latência p50/p95."""
    out = [f"== por idioma ({len(rows)} amostras) ==", LANG_SET_WARNING]
    langs = sorted({r.get("lang", "?") for r in rows})
    out.append(f"{'classifier':<40}{'lang':<6}{'n':>4}  {'exact':>7}  {'within-1':>8}  {'under-rt':>8}  {'p50 ms':>7}  {'p95 ms':>7}")
    for name, clf in classifiers:
        groups = [(lg, [r for r in rows if r.get("lang", "?") == lg]) for lg in langs]
        for lg, sub in [*groups, ("ALL", rows)]:
            r = evaluate(name, clf, sub, catalog)
            tot = {"n": 0, "exact": 0, "within1": 0}
            for c in r["by_category"].values():
                for k in tot:
                    tot[k] += c[k]
            out.append(
                f"{name[:39]:<40}{lg:<6}{tot['n']:>4}  {_pct(tot['exact'], tot['n']):>7}  "
                f"{_pct(tot['within1'], tot['n']):>8}  {100 * r['under_routing_rate']:>7.1f}%  "
                f"{r['p50']:>7.2f}  {r['p95']:>7.2f}"
            )
    return out


def gates(r: dict[str, Any]) -> tuple[list[str], bool]:
    hard_ok = r["hard_violations"] == 0 and r["privacy_violations"] == 0
    lines = [
        f"[{'PASS' if r['hard_violations'] == 0 else 'FAIL'}] hard-constraint violations = {r['hard_violations']} (target 0)",
        f"[{'PASS' if r['privacy_violations'] == 0 else 'FAIL'}] local-only privacy violations = {r['privacy_violations']} (target 0)",
        f"[{'PASS' if r['p95'] <= CLASSIFIER_P95_GATE_MS else 'FAIL'}] classifier latency p95 = {r['p95']:.2f} ms (target <= {CLASSIFIER_P95_GATE_MS:.0f})",
        f"[{'PASS' if r['under_routing_rate'] <= UNDER_ROUTING_GATE else 'FAIL'}] critical under-routing = {100 * r['under_routing_rate']:.1f}% (target <= {100 * UNDER_ROUTING_GATE:.0f}%)",
    ]
    return lines, hard_ok


def _load_cfg(toml_path: Path | None) -> ClassifierConfig:
    path = toml_path or Path(os.environ.get("NEXUS_PLATFORM_HOME", "~/.nexus-platform")).expanduser() / "platform.toml"
    if not path.is_file():
        return ClassifierConfig()
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    return ClassifierConfig.from_raw(raw.get("routing", {}).get("classifier"))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="NAIE classifier benchmark (heuristic vs optional ONNX)")
    ap.add_argument("--dataset", type=Path, required=True, help="JSONL dataset (schema in the module docstring)")
    ap.add_argument("--toml", type=Path, default=None, help="platform.toml with [routing.classifier] (default: $NEXUS_PLATFORM_HOME)")
    ap.add_argument(
        "--impl",
        choices=("auto", "heuristic", "spawn_router"),
        default="auto",
        help="heuristic = só o heurístico; spawn_router = modelo real em "
        "<home>/models/spawn-router (ignora o toml); auto = heurístico + ONNX do toml",
    )
    ap.add_argument(
        "--lang-dataset",
        type=Path,
        default=DEFAULT_LANG_SET,
        help="conjunto por idioma (pt/en/es; rótulos = julgamento do autor, NÃO verdade de campo); "
        "vazio ('') desliga a tabela por idioma",
    )
    ap.add_argument("--no-onnx", action="store_true", help="skip the ONNX classifier even if configured")
    args = ap.parse_args(argv)

    rows = load_dataset(args.dataset)
    catalog = _fake_catalog()
    results = [evaluate("heuristic", HeuristicClassifier(), rows, catalog)]

    cfg = _load_cfg(args.toml)
    classifiers: list[tuple[str, Any]] = [("heuristic", HeuristicClassifier())]
    if args.impl == "heuristic":
        pass
    elif args.impl == "spawn_router":
        from nexus_platform_server.model_fetch import (
            MODEL_FILE, SPM_FILE, TEMPERATURE_FILE, ModelFetcher, default_models_dir,
        )

        d = default_models_dir()
        fetcher = ModelFetcher(d)
        if not fetcher.ensure(download=False):  # só verifica; o benchmark não baixa
            print(f"spawn_router: modelo indisponível em {d}: {fetcher.status()['reason']}", file=sys.stderr)
            return 1
        sr = SpawnRouterClassifier(
            str(d / MODEL_FILE), str(d / SPM_FILE), str(d / TEMPERATURE_FILE),
            timeout_ms=5000, cache_ttl=0,  # latência real; timeout folgado p/ a 1a carga
        )
        sr.classify("warm-up", context=ClassifierContext())  # carrega o modelo fora da medição
        results.append(evaluate(f"onnx spawn_router ({sr.version})", sr, rows, catalog))
        classifiers.append((f"onnx spawn_router ({sr.version})", sr))
    elif cfg.model_path and not args.no_onnx:
        onnx = OnnxClassifier(
            cfg.model_path,
            cfg.tokenizer_path or None,
            cfg.input_names,
            cfg.output,
            cfg.labels,
            cfg.thresholds,
            cfg.max_tokens,
            cfg.timeout_ms,
            cache_ttl=0,  # latência real de cada amostra
        )
        results.append(evaluate(f"onnx ({onnx.version})", onnx, rows, catalog))
        classifiers.append((f"onnx ({onnx.version})", onnx))
    else:
        print("ONNX: not configured ([routing.classifier] model_path) or --no-onnx; heuristic only.\n")

    ok = True
    for r in results:
        print("\n".join(render(r)))
        lines, hard_ok = gates(r)
        ok &= hard_ok
        print("gates:")
        print("\n".join("  " + ln for ln in lines))
        print()
    if str(args.lang_dataset):
        lang_rows = load_dataset(args.lang_dataset)
        print("\n".join(render_by_language(classifiers, lang_rows, catalog)))
        print()
    if len(rows) < FULL_DATASET_SAMPLES:
        print(
            f"NOTE: this dataset has {len(rows)} samples (< {FULL_DATASET_SAMPLES}). It is a smoke test only: "
            "promoting a classifier to default REQUIRES the full dataset (spec 21.2)."
        )
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
