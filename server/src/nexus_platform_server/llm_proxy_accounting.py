# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Usage/cost accounting and stream helpers for the LLM proxy.

Split out of ``llm_proxy.chat_completions``: everything here is independent of
routing — quota reconcile/release, cost headers, the audit ``candidates_json``,
the replayed-first-chunk stream wrapper and the SSE usage scanner."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx

from .config import ModelEntry
from .cost_estimator import (
    estimate_cost,
    estimate_output_tokens,
    reasoning_allowance,
)
from .db import USAGE_SESSION, USAGE_STRATEGY, USAGE_UPSTREAM
from .policies import survivors
from .reasoning import Resolution

COST_HEADER = "X-Nexus-Cost-Estimate"
MODEL_HEADER = "X-Nexus-Model"
UPSTREAM_MODEL_HEADER = "X-Nexus-Upstream-Model"

# Audit trail: caps on candidates_json (metadata only, bounded size)
_CAND_TOP = 5
_CAND_DROPPED = 10
_CAND_MAX_CHARS = 4000


def actual_cost(entry: ModelEntry, input_tokens: int, output_tokens: int) -> float:
    return (
        input_tokens / 1e6 * entry.input_price_per_mtok
        + output_tokens / 1e6 * entry.output_price_per_mtok
    )


class TurnAccounting:
    """Quota reservation of ONE request: reconcile with the real cost of
    whoever served, or release; plus the informational cost headers."""

    def __init__(
        self,
        platform: Any,
        user_id: str,
        *,
        est_in: int,
        est_out: int,
        est_usd: float,
        strategy: str | None,
        session_id: str,
        max_tokens: Any,
        tier: str,
    ) -> None:
        self.platform = platform
        self.user_id = user_id
        self.est_in = est_in
        self.est_out = est_out
        self.est_usd = est_usd
        self.strategy = strategy
        self.session_id = session_id
        self.max_tokens = max_tokens
        self.tier = tier
        # Real cost from settle (the SAME one the usage_event receives) — the audit reads it
        self.settled: dict[str, float] = {}

    def reconcile(
        self, used: ModelEntry, input_tokens: int, output_tokens: int, cached_tokens: int = 0
    ) -> None:
        # The reservation is the est of the ORIGINAL request (same reservation, no double-
        # booking); the real cost uses the prices of whoever served. The strategy
        # label is the request's (the fallback does not change the strategy) — it goes
        # via USAGE_STRATEGY because the QuotaEngine knows nothing about strategies.
        token = USAGE_STRATEGY.set(self.strategy)
        # Quem atendeu DE FATO (fallback incluso): upstream_model + provedor.
        # The `model` stays the logical name (stable tracking); this is the
        # "requested × effective" trail that seeds the NAIE audit (§0.1).
        up_token = USAGE_UPSTREAM.set((used.upstream_model, used.provider_id))
        sess_token = USAGE_SESSION.set(self.session_id)
        self.settled["cost"] = actual_cost(used, input_tokens, output_tokens)
        try:
            self.platform.quota.reconcile(
                self.user_id,
                self.est_usd,
                self.settled["cost"],
                model=used.name,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cached_input_tokens=cached_tokens,
            )
        finally:
            USAGE_SESSION.reset(sess_token)
            USAGE_UPSTREAM.reset(up_token)
            USAGE_STRATEGY.reset(token)

    def reconcile_with_usage(self, used: ModelEntry, usage: dict[str, Any] | None) -> None:
        """Bills the upstream-reported usage, falling back to the reservation's estimate."""
        usage = usage or {}
        in_tok = int(usage.get("prompt_tokens") or self.est_in)
        out_tok = int(usage.get("completion_tokens") or self.est_out)
        self.reconcile(used, in_tok, out_tok, min(in_tok, cached_input_tokens(usage)))

    def release(self) -> None:
        self.platform.quota.release(self.user_id, self.est_usd)

    def est_cost(self, used: ModelEntry, res: Resolution) -> float:
        # Informational estimate for the model that served (fallback included). No
        # enforcement here — see cost_estimator.
        return (
            estimate_cost(
                used,
                self.est_in,
                estimate_output_tokens(self.tier, self.max_tokens),
                reasoning_allowance(res.effective),
            )
            or 0.0
        )

    def cost_headers(self, used: ModelEntry, res: Resolution) -> dict[str, str]:
        return {
            COST_HEADER: f"{self.est_cost(used, res):.6f}",
            MODEL_HEADER: used.name,
            UPSTREAM_MODEL_HEADER: used.upstream_model,
        }


def candidates_json(ranking: list[Any]) -> str | None:
    """Ranking audit: top-N with score/components + discarded with reason,
    with bounded size (trims components, then discarded). Catalog
    metadata only — nothing from the conversation content."""
    ranked = [
        {
            "model": sc.entry.name,
            "score": round(sc.score, 4),
            "components": {k: round(v, 4) for k, v in sc.components.items()},
        }
        for sc in survivors(ranking)[:_CAND_TOP]
    ]
    dropped = [
        {"model": sc.entry.name, "reason": sc.discarded}
        for sc in ranking
        if sc.discarded is not None
    ][:_CAND_DROPPED]
    text = json.dumps({"ranked": ranked, "discarded": dropped}, ensure_ascii=False)
    if len(text) > _CAND_MAX_CHARS:
        for item in ranked:
            item.pop("components", None)
        text = json.dumps({"ranked": ranked, "discarded": dropped}, ensure_ascii=False)
    while len(text) > _CAND_MAX_CHARS and dropped:
        dropped = dropped[: len(dropped) // 2]
        text = json.dumps({"ranked": ranked, "discarded": dropped}, ensure_ascii=False)
    return text


def cached_input_tokens(usage: dict[str, Any]) -> int:
    """Input tokens served from the provider's prompt cache; 0 when it does not say.

    ``prompt_tokens_details.cached_tokens`` is the OpenAI field (Z.AI and Claude Code use it too);
    ``cache_read_input_tokens`` comes from proxies in front of Anthropic."""
    details = usage.get("prompt_tokens_details")
    raw = details.get("cached_tokens") if isinstance(details, dict) else None
    raw = raw or usage.get("cache_read_input_tokens")
    return max(0, int(raw)) if isinstance(raw, (int, float)) else 0


def last_stream_usage(buf: bytes) -> dict[str, Any] | None:
    """The last ``usage`` object found in the tail of an SSE body (it comes at the end)."""
    usage: dict[str, Any] | None = None
    for line in buf.split(b"\n"):
        line = line.strip()
        if not line.startswith(b"data:"):
            continue
        payload = line[5:].strip()
        if not payload or payload == b"[DONE]":
            continue
        try:
            obj = json.loads(payload)
        except Exception:
            continue
        if isinstance(obj, dict) and obj.get("usage"):
            usage = obj["usage"]
    return usage


class PrefetchedStream:
    """An open upstream stream whose first chunk was already read (TTFT probe):
    replays it, then continues the same iterator. Quacks like the parts of
    httpx.Response the metered stream uses."""

    def __init__(self, upstream: httpx.Response, it: Any, first: bytes | None) -> None:
        self._upstream = upstream
        self._it = it
        self._first = first
        self.status_code = upstream.status_code
        self.headers = upstream.headers

    async def aiter_bytes(self) -> AsyncIterator[bytes]:
        if self._first is not None:
            yield self._first
        async for chunk in self._it:
            yield chunk

    async def aclose(self) -> None:
        await self._upstream.aclose()


async def drain(resp: httpx.Response) -> None:
    """Consumes and closes an error response before retrying — returns the
    connection to the pool instead of leaking the open stream."""
    try:
        await resp.aread()
    except Exception:
        pass
    await resp.aclose()
