# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Pre-execution cost estimator (NAIE phase 2) — pure functions.

Input is estimated as chars/4 (image = fixed cost, base64 is not part of the
measurement), output is estimated by the turn's tier capped by max_tokens, and a
reasoning-token headroom per level. Cost is in USD and uses the registered
prices per million tokens; price 0 means free (local model), the
cached-input price is ignored on purpose (the estimator is conservative:
it treats all input as uncached).

Uses: policy ranking (cost normalized across candidates) and the
informational X-Nexus-Cost-Estimate response header.

Out of scope in this phase: per-request guard/budget. Enforcement of
limits (budget guard) depends on the audit table and lands in phases 3/4;
here the value is informational and for ranking only — the proxy's quota reservation
is still computed as always (max_tokens or 4096)."""

from __future__ import annotations

import json
import math
from typing import Any, NamedTuple

IMAGE_PART_TYPES = ("image_url", "input_image")
IMAGE_TOKENS = 1000  # estimated fixed cost per image (does not measure the base64)

# Typical output per tier (tokens); the request's max_tokens caps it from above.
_OUTPUT_BY_TIER = {"simple": 256, "medium": 1024, "complex": 2048, "advanced": 4096}

# Reasoning headroom per requested/effective level; off/auto/unknown = 0
# (auto leaves the model default, which we cannot predict).
_REASONING_ALLOWANCE = {"low": 512, "medium": 2048, "high": 8192, "max": 16384}


class TurnEstimate(NamedTuple):
    """Estimated tokens for the turn (reasoning is billed as output)."""

    input_tokens: int
    output_tokens: int
    reasoning_tokens: int = 0


def is_image_part(piece: Any) -> bool:
    return isinstance(piece, dict) and piece.get("type") in IMAGE_PART_TYPES


def estimate_input_tokens(messages: Any) -> int:
    """chars/4 of the messages JSON (without the images) + fixed cost per image.
    Minimum 1."""
    images = 0
    if isinstance(messages, list):
        stripped = []
        for msg in messages:
            content = msg.get("content") if isinstance(msg, dict) else None
            if isinstance(content, list) and any(is_image_part(p) for p in content):
                kept = [p for p in content if not is_image_part(p)]
                images += len(content) - len(kept)
                msg = {**msg, "content": kept}
            stripped.append(msg)
        messages = stripped
    return max(1, math.ceil(len(json.dumps(messages, default=str)) / 4) + images * IMAGE_TOKENS)


def estimate_output_tokens(tier: str, max_tokens: Any = None) -> int:
    """Expected output for the tier, capped by max_tokens when valid (>0)."""
    base = _OUTPUT_BY_TIER.get(tier, _OUTPUT_BY_TIER["medium"])
    if isinstance(max_tokens, int) and not isinstance(max_tokens, bool) and max_tokens > 0:
        return min(base, max_tokens)
    return base


def reasoning_allowance(level: str | None) -> int:
    """Presumed reasoning tokens for the level (off/auto/None/unknown = 0)."""
    return _REASONING_ALLOWANCE.get(level or "", 0)


def estimate_cost(
    entry: Any, in_tokens: int, out_tokens: int, reasoning_tokens: int = 0
) -> float | None:
    """Estimated USD. Price 0 = free; None only if the registry does not expose a price
    (object without the attributes) — never for a normal model."""
    in_price = getattr(entry, "input_price_per_mtok", None)
    out_price = getattr(entry, "output_price_per_mtok", None)
    if in_price is None or out_price is None:
        return None
    return (
        in_tokens / 1e6 * float(in_price)
        + (out_tokens + reasoning_tokens) / 1e6 * float(out_price)
    )
