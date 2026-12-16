"""POST /vault/visualize/propose — LLM-suggested charts for a markdown table.

The client sends the table header plus a few sample rows; the model proposes
chart specs; we validate every proposal against the real columns so the UI
never offers a chart that cannot render. Accepted proposals are written by the
client as ```chart fences (``from: table``) right after the table.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any

from fastapi import APIRouter, HTTPException, Request, status

log = logging.getLogger(__name__)

router = APIRouter()

CHART_TYPES = ("bar", "stacked-bar", "line", "area", "pie", "scatter")
MAX_PROPOSALS = 5
_AGG = re.compile(r"^(count|sum|avg)(?::(.+))?$", re.IGNORECASE)

_PROMPT = (
    "You are a data-visualization assistant. Given a table (header and sample rows), "
    "propose up to {n} useful charts a person would want to see.\n\n"
    "Columns: {headers}\n"
    "Total rows: {total}\n"
    "Sample rows (JSON):\n{sample}\n\n"
    "Chart types: bar, stacked-bar, line, area, pie, scatter.\n"
    "Rules:\n"
    "- `x` must be exactly one column name.\n"
    "- `y` is a list of column names holding numbers, OR a single aggregation: "
    "[\"count\"], [\"sum:<column>\"], [\"avg:<column>\"] (groups rows by x).\n"
    "- line/area suit time or ordered x; pie suits few categories (<=8) of one measure; "
    "scatter needs numeric x and y.\n"
    "- Reply in the same language as the column names for `title` and `why` (short).\n"
    "Respond with ONLY a JSON array, no prose, no fences:\n"
    '[{{"type":"bar","x":"<col>","y":["<col>"],"title":"...","why":"..."}}]\n'
)


def validate_proposals(raw: Any, headers: list[str]) -> list[dict[str, Any]]:
    """Keep only proposals whose type and columns exist; dedupe; cap the count."""
    if not isinstance(raw, list):
        return []
    lookup = {h.strip().lower(): h for h in headers}
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        ctype = str(item.get("type", "")).strip().lower()
        x = lookup.get(str(item.get("x", "")).strip().lower())
        ys_raw = item.get("y")
        if isinstance(ys_raw, str):
            ys_raw = [ys_raw]
        if ctype not in CHART_TYPES or x is None or not isinstance(ys_raw, list) or not ys_raw:
            continue
        ys: list[str] = []
        for y in ys_raw:
            y = str(y).strip()
            m = _AGG.match(y)
            if m:
                kind, col = m.group(1).lower(), (m.group(2) or "").strip()
                if kind == "count":
                    ys = ["count"]
                    break
                col_real = lookup.get(col.lower())
                if col_real is None:
                    ys = []
                    break
                ys = [f"{kind}:{col_real}"]
                break
            col_real = lookup.get(y.lower())
            if col_real is None:
                ys = []
                break
            ys.append(col_real)
        if not ys:
            continue
        if ctype == "pie" or ctype == "scatter":
            ys = ys[:1]
        key = f"{ctype}|{x}|{','.join(ys)}"
        if key in seen:
            continue
        seen.add(key)
        out.append({
            "type": ctype,
            "x": x,
            "y": ys,
            "title": str(item.get("title", "")).strip()[:120],
            "why": str(item.get("why", "")).strip()[:240],
        })
        if len(out) >= MAX_PROPOSALS:
            break
    return out


def parse_llm_json(raw: str) -> Any:
    raw = (raw or "").strip()
    m = re.match(r"```(?:json)?\s*\n?(.*?)```", raw, re.DOTALL)
    if m:
        raw = m.group(1).strip()
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        start, end = raw.find("["), raw.rfind("]")
        if start >= 0 and end > start:
            try:
                return json.loads(raw[start : end + 1])
            except json.JSONDecodeError:
                return []
        return []


async def _ask_llm(request: Request, prompt: str) -> str:
    from ...agent.llm import ChatMessage, Role

    agent = request.app.state.agent
    cfg = request.app.state.mutable_state.get("cfg")
    provider, upstream = agent._resolve_provider(cfg.agent.default_model or "")
    if provider is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "no LLM provider configured")
    resp = await provider.chat(
        [ChatMessage(role=Role.USER, content=prompt)], model=upstream, max_tokens=1500,
    )
    return (resp.content or "").strip()


@router.post("/vault/visualize/propose")
async def propose_visualizations(request: Request) -> dict[str, Any]:
    body = await request.json()
    headers = body.get("headers")
    rows = body.get("rows") or []
    if not isinstance(headers, list) or not headers or not all(isinstance(h, str) for h in headers):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "`headers` must be a non-empty list of strings")
    if not isinstance(rows, list):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "`rows` must be a list")
    sample = [dict(zip(headers, [str(c) for c in r])) for r in rows[:20] if isinstance(r, list)]
    total = body.get("total_rows")
    prompt = _PROMPT.format(
        n=MAX_PROPOSALS,
        headers=json.dumps(headers, ensure_ascii=False),
        total=total if isinstance(total, int) else len(rows),
        sample=json.dumps(sample, ensure_ascii=False),
    )
    raw = await _ask_llm(request, prompt)
    return {"proposals": validate_proposals(parse_llm_json(raw), headers)}
